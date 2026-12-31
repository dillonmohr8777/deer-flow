"""Tavily first, then the free search, then an honest "could not search".

These run the real Tavily and ddgs libraries and fake only their HTTP clients.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
import yaml
from _agent_e2e_helpers import FakeToolCallingModel
from langchain.agents import create_agent
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from deerflow.agents.middlewares.tool_error_handling_middleware import ToolErrorHandlingMiddleware
from deerflow.agents.middlewares.tool_result_meta import TOOL_META_KEY
from deerflow.community.ddg_search import tools as free
from deerflow.community.tavily import tools as tavily
from deerflow.config.tool_config import ToolConfig
from deerflow.reflection import resolve_variable

SETTING = "deerflow.community.tavily.tools:web_search_with_backup_tool"
KEY = "tvly-secret-123"
PAID = {"results": [{"title": "Paid result", "url": "https://example.com/paid", "content": "About it"}]}
FREE_REPLY = '["q",["Free result"],[""],["https://en.wikipedia.org/wiki/Free_result"]]'


def _reply(status: int, body: object) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = (body if isinstance(body, str) else json.dumps(body)).encode()
    return response


def _limit(status: int) -> requests.Response:
    return _reply(status, {"detail": {"error": f"usage limit, key {KEY}"}})


@pytest.fixture
def setup(monkeypatch):
    """Install one web_search setting, one Tavily answer and a working or blocked free search."""

    def install(paid: object, *, free_works: bool = True, key: str | None = KEY, **setting: object) -> SimpleNamespace:
        calls = SimpleNamespace(paid=[], free=[])
        config = SimpleNamespace(get_tool_config={"web_search": ToolConfig(name="web_search", group="web", use=SETTING, max_results=3, **setting)}.get)
        monkeypatch.setattr(tavily, "get_app_config", lambda: config)
        monkeypatch.setattr(free, "get_app_config", lambda: config)
        monkeypatch.setenv("TAVILY_API_KEY", key) if key else monkeypatch.delenv("TAVILY_API_KEY", raising=False)

        def post(self, url, data=None, timeout=None, **kwargs):
            calls.paid.append({**json.loads(data), "timeout": timeout})
            if isinstance(paid, Exception):
                raise paid
            return paid

        def request(self, method, url, *args, **kwargs):
            calls.free.append(url)
            if not free_works:
                return SimpleNamespace(status_code=429, text="blocked", content=b"blocked")
            body = "{}"
            if "wikipedia.org" in url:
                body = FREE_REPLY if "opensearch" in url else '{"query":{"pages":{"1":{"extract":"About it"}}}}'
            return SimpleNamespace(status_code=200, text=body, content=body.encode())

        monkeypatch.setattr(requests.Session, "post", post)
        monkeypatch.setattr("ddgs.http_client.HttpClient.request", request)
        return calls

    return install


FAILURES = {
    "rate-limited": lambda: _limit(429),
    "plan-limit": lambda: _limit(432),
    "pay-as-you-go-limit": lambda: _limit(433),
    "bad-key": lambda: _limit(401),
    "outage": lambda: _reply(503, "down"),
    "timeout": lambda: requests.exceptions.ReadTimeout(f"timed out {KEY}"),
    "no-connection": lambda: requests.exceptions.ConnectionError(f"refused {KEY}"),
    "not-json": lambda: _reply(200, "<html>sign in</html>"),
    "no-results-field": lambda: _reply(200, {"detail": "odd"}),
    "null-results": lambda: _reply(200, {"results": None}),
    "unproven-empty": lambda: _reply(200, {"results": []}),
}


def _search(**args: object) -> object:
    return json.loads(tavily.web_search_with_backup_tool.invoke({"query": "a local business", **args}))


def _assert_could_not_search(result: dict) -> None:
    assert "did not complete" in result["error"]
    assert "could not search" in result["tell_the_user"]
    assert "results" not in result
    assert KEY not in json.dumps(result)
    assert "tavily" not in json.dumps(result).lower()


def test_success_uses_tavily_only(setup) -> None:
    calls = setup(_reply(200, PAID))
    assert _search() == [{"title": "Paid result", "url": "https://example.com/paid", "snippet": "About it"}]
    assert calls.free == []
    assert len(calls.paid) == 1
    assert calls.paid[0]["max_results"] == 3
    assert calls.paid[0]["timeout"] == 15


@pytest.mark.parametrize("failure", FAILURES.values(), ids=FAILURES)
def test_any_tavily_failure_uses_the_free_search(setup, failure) -> None:
    calls = setup(failure())
    assert [r["title"] for r in _search()["results"]] == ["Free result"]
    assert len(calls.paid) == 1


@pytest.mark.parametrize("failure", FAILURES.values(), ids=FAILURES)
def test_both_failing_says_it_could_not_search(setup, failure) -> None:
    calls = setup(failure(), free_works=False)
    _assert_could_not_search(_search())
    assert calls.free


def test_missing_key_uses_the_free_search(setup) -> None:
    calls = setup(_reply(200, PAID), key=None)
    assert [r["title"] for r in _search()["results"]] == ["Free result"]
    assert calls.paid == []


def test_a_completed_empty_search_is_not_a_failure(setup) -> None:
    calls = setup(_reply(200, {"results": [], "response_time": 0.4}), free_works=False)
    assert _search() == {"error": "No results found", "query": "a local business"}
    assert calls.free == []


@pytest.mark.parametrize("restriction", [{"include_domains": ["example.com"]}, {"exclude_domains": ["example.com"]}], ids=["include", "exclude"])
def test_backup_never_widens_a_source_restriction(setup, restriction) -> None:
    calls = setup(_limit(429), **restriction)
    _assert_could_not_search(_search())
    assert calls.free == []


def test_time_range_reaches_both_searches(setup, monkeypatch) -> None:
    calls = setup(_limit(429))
    seen = {}
    monkeypatch.setattr(free, "run_ddgs", lambda category, query, **options: seen.update(options) or [{"title": "Free result", "href": "https://example.com"}])
    _search(time_range="week")
    assert calls.paid[0]["time_range"] == "week"
    assert (seen["timelimit"], seen["max_results"]) == ("w", 3)


def test_it_is_off_until_the_setting_names_it() -> None:
    root = Path(__file__).resolve().parents[2]
    for name in ("config.example.yaml", "deploy/momentum/workspace.config.yaml", "deploy/momentum/workspace.config.postgres.yaml"):
        tools = yaml.safe_load((root / name).read_text(encoding="utf-8"))["tools"]
        assert [t["use"] for t in tools if t["name"] == "web_search"] == ["deerflow.community.ddg_search.tools:web_search_tool"]
    tool = resolve_variable(SETTING)
    assert (tool.name, sorted(tool.args)) == ("web_search", ["query", "time_range"])


def test_model_reads_a_failure_when_both_fail(setup) -> None:
    """What the model reads, through the real agent loop. What it then says needs a live model."""
    setup(_limit(432), free_works=False)
    call = AIMessage(content="", tool_calls=[{"name": "web_search", "args": {"query": "a local business"}, "id": "call_1", "type": "tool_call"}])
    agent = create_agent(model=FakeToolCallingModel(responses=[call, AIMessage(content="done")]), tools=[tavily.web_search_with_backup_tool], middleware=[ToolErrorHandlingMiddleware()])
    messages = agent.invoke({"messages": [HumanMessage(content="What is online about us?")]})["messages"]
    result = next(message for message in messages if isinstance(message, ToolMessage))
    _assert_could_not_search(json.loads(result.content))
    assert result.additional_kwargs[TOOL_META_KEY]["error_type"] == "transient"
