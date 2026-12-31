"""Tavily first, then the free search, then the one "could not confirm" answer.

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
from deerflow.community.search_failure import search_failed_result
from deerflow.community.tavily import tools as tavily
from deerflow.config.tool_config import ToolConfig
from deerflow.reflection import resolve_variable

SETTING = "deerflow.community.tavily.tools:web_search_with_backup_tool"
KEY = "tvly-secret-123"
QUERY = "a local business"
PAID = {"results": [{"title": "Paid result", "url": "https://example.com/paid", "content": "About it"}]}
FREE_REPLY = '["q",["Free result"],[""],["https://en.wikipedia.org/wiki/Free_result"]]'


def _reply(status: int, body: object) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = (body if isinstance(body, str) else json.dumps(body)).encode()
    return response


def _limit(status: int) -> requests.Response:
    return _reply(status, {"detail": {"error": f"refused {KEY} for {QUERY}"}})


@pytest.fixture
def setup(monkeypatch):
    """Install one web_search setting, one Tavily answer and a working or blocked free search."""

    def install(paid: object, *, free_works: bool = True, key: str | None = KEY, **setting: object) -> SimpleNamespace:
        calls = SimpleNamespace(paid=[], free=[])
        config = SimpleNamespace(get_tool_config={"web_search": ToolConfig(name="web_search", group="web", use=SETTING, max_results=3, **setting)}.get)
        monkeypatch.setattr(tavily, "get_app_config", lambda: config)
        monkeypatch.setattr(free, "get_app_config", lambda: config)
        monkeypatch.delenv("TAVILY_API_KEY", raising=False) if key is None else monkeypatch.setenv("TAVILY_API_KEY", key)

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


# Tavily's answer, and what staff read in the log.
FAILURES = {
    "rate-limited": (lambda: _limit(429), "too many searches at once"),
    "plan-limit": (lambda: _limit(432), "the plan's searches are used up, or access is blocked"),
    "pay-as-you-go-limit": (lambda: _limit(433), "the plan's searches are used up, or access is blocked"),
    "bad-key": (lambda: _limit(401), "the key was refused"),
    "malformed-key": (lambda: requests.exceptions.InvalidHeader(f"Bearer {KEY}"), "InvalidHeader"),
    "outage": (lambda: _reply(503, "down"), "HTTPError"),
    "timeout": (lambda: requests.exceptions.ReadTimeout(f"timed out {KEY}"), "TimeoutError"),
    "no-connection": (lambda: requests.exceptions.ConnectionError(f"refused {KEY} {QUERY}"), "ConnectionError"),
    "not-json": (lambda: _reply(200, "<html>sign in</html>"), "JSONDecodeError"),
    "no-results-field": (lambda: _reply(200, {"detail": "odd"}), "no usable results"),
    "null-results": (lambda: _reply(200, {"results": None}), "TypeError"),
    "empty": (lambda: _reply(200, {"results": []}), "no usable results"),
    "timed-empty": (lambda: _reply(200, {"results": [], "response_time": 0.4}), "no usable results"),
    "no-link": (lambda: _reply(200, {"results": [{"title": "Sorry", "url": "", "content": ""}]}), "no usable results"),
}
each_failure = pytest.mark.parametrize(("failure", "why"), FAILURES.values(), ids=FAILURES)


def _search(**args: object) -> object:
    return json.loads(tavily.web_search_with_backup_tool.invoke({"query": QUERY, **args}))


def _assert_could_not_confirm(result: dict) -> None:
    assert result == json.loads(search_failed_result(QUERY))
    assert "no results" not in json.dumps(result).lower()


def _assert_one_staff_line(caplog, why: str) -> None:
    assert [r.getMessage() for r in caplog.records if r.name == tavily.__name__] == [f"Tavily did not answer a web search: {why}"]
    assert KEY not in caplog.text
    assert QUERY not in caplog.text


def test_success_uses_tavily_only(setup) -> None:
    calls = setup(_reply(200, PAID))
    assert _search() == [{"title": "Paid result", "url": "https://example.com/paid", "snippet": "About it"}]
    assert calls.free == []
    assert len(calls.paid) == 1
    assert calls.paid[0]["max_results"] == 3
    assert calls.paid[0]["timeout"] == 15


@each_failure
def test_any_tavily_failure_uses_the_free_search(setup, caplog, failure, why) -> None:
    calls = setup(failure())
    assert [r["title"] for r in _search()["results"]] == ["Free result"]
    assert len(calls.paid) == 1
    _assert_one_staff_line(caplog, why)


@each_failure
def test_both_failing_says_it_could_not_confirm(setup, caplog, failure, why) -> None:
    calls = setup(failure(), free_works=False)
    _assert_could_not_confirm(_search())
    assert calls.free
    _assert_one_staff_line(caplog, why)


@pytest.mark.parametrize("key", [None, ""], ids=["unset", "blank"])
def test_missing_key_answers_exactly_like_the_free_search(setup, caplog, key) -> None:
    calls = setup(_reply(200, PAID), key=key)
    assert _search() == json.loads(free.web_search_tool.invoke({"query": QUERY}))
    assert calls.paid == []
    _assert_one_staff_line(caplog, "no key is set")


@pytest.mark.parametrize("restriction", [{"include_domains": ["example.com"]}, {"exclude_domains": ["example.com"]}], ids=["include", "exclude"])
def test_backup_never_widens_a_source_restriction(setup, restriction) -> None:
    calls = setup(_limit(429), **restriction)
    _assert_could_not_confirm(_search())
    assert calls.free == []


def test_time_range_reaches_both_searches(setup, monkeypatch) -> None:
    calls = setup(_limit(429))
    seen = {}
    ddgs = SimpleNamespace(text=lambda query, **options: seen.update(options) or [{"title": "Free result", "href": "https://example.com"}])
    monkeypatch.setattr("ddgs.DDGS", lambda **kwargs: ddgs)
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
    call = AIMessage(content="", tool_calls=[{"name": "web_search", "args": {"query": QUERY}, "id": "call_1", "type": "tool_call"}])
    agent = create_agent(model=FakeToolCallingModel(responses=[call, AIMessage(content="done")]), tools=[tavily.web_search_with_backup_tool], middleware=[ToolErrorHandlingMiddleware()])
    messages = agent.invoke({"messages": [HumanMessage(content="What is online about us?")]})["messages"]
    result = next(message for message in messages if isinstance(message, ToolMessage))
    _assert_could_not_confirm(json.loads(result.content))
    assert result.additional_kwargs[TOOL_META_KEY]["error_type"] == "unknown"
