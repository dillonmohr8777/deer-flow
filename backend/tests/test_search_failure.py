"""A search that failed must never read as a search that found nothing.

These run the real ddgs library and fake only its HTTP client, because ddgs raises
the same "No results found." for a refused request as for a truly empty page.
"""

import json
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from _agent_e2e_helpers import FakeToolCallingModel
from ddgs.exceptions import DDGSException, TimeoutException
from langchain.agents import create_agent
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from deerflow.agents.middlewares.tool_error_handling_middleware import ToolErrorHandlingMiddleware
from deerflow.agents.middlewares.tool_progress_middleware import ToolProgressMiddleware
from deerflow.agents.middlewares.tool_result_meta import TOOL_META_KEY
from deerflow.community.ddg_search import tools as web
from deerflow.community.image_search import tools as images

SECRET = "tcp connect to 10.1.2.3:443 key=sk-test-123"
CHALLENGE = "<html><body>Please complete the following challenge to confirm this search was made by a human.</body></html>"

# What each engine sends when it looked and had nothing. The Yandex text is from its live page.
EMPTY_REPLIES = {
    "yandex.com": "<html><body><b>Sorry, there are no results for this search</b></body></html>",
    "wikipedia.org": '["q",[],[],[]]',
    "grokipedia.com": '{"results":[]}',
    "duckduckgo.com/i.js": '{"query":"q","results":[]}',
    "https://duckduckgo.com": 'vqd="4-123"',
}


def _empty(url: str) -> tuple[int, str]:
    return 200, next((body for host, body in EMPTY_REPLIES.items() if host in url), "<html><body></body></html>")


def _refuse(status: int, body: str = CHALLENGE):
    return lambda url: (status, body)


def _raise(error: Exception):
    def reply(url: str):
        raise error

    return reply


def _one_engine_refused(url: str) -> tuple[int, str]:
    return (429, CHALLENGE) if "brave.com" in url or "bing.com" in url else _empty(url)


def _one_engine_unreadable(url: str) -> tuple[int, str]:
    return (200, CHALLENGE) if "wikipedia.org" in url or "i.js" in url else _empty(url)


def _web_engines_unreadable(url: str) -> tuple[int, str]:
    """Every request gets a 200 and parses to zero items, but no page says there was nothing."""
    if "i.js" in url:
        return 200, '{"error":"challenge"}'
    return _empty(url) if any(host in url for host in ("wikipedia.org", "grokipedia.com", "https://duckduckgo.com")) else (200, CHALLENGE)


@pytest.fixture(params=[(web, web.web_search_tool), (images, images.image_search_tool)], ids=["web", "image"])
def search(request, monkeypatch):
    module, tool = request.param
    config = MagicMock()
    config.get_tool_config.return_value = None
    monkeypatch.setattr(module, "get_app_config", lambda: config)
    return tool


@pytest.fixture
def engines_reply(monkeypatch):
    def install(reply) -> None:
        def request(self, method, url, *args, **kwargs):
            status, body = reply(url)
            return SimpleNamespace(status_code=status, text=body, content=body.encode())

        monkeypatch.setattr("ddgs.http_client.HttpClient.request", request)

    return install


def _assert_failed(result: str) -> None:
    parsed = json.loads(result)
    assert "did not complete" in parsed["error"]
    assert "could not search" in parsed["tell_the_user"]
    assert "try again" in parsed["tell_the_user"]
    assert "continue without it" in parsed["tell_the_user"]
    assert "results" not in parsed
    for leak in ("No results found", "No images found", "10.1.2.3", "sk-test", "Traceback", "Exception", "ddgs", "duckduckgo"):
        assert leak.lower() not in result.lower()


@pytest.mark.parametrize(
    "reply",
    [
        _raise(DDGSException(f"ConnectError: {SECRET}")),
        _raise(TimeoutException(f"operation timed out {SECRET}")),
        _refuse(403),
        _refuse(429),
        _refuse(202),
        _refuse(200),
        _refuse(200, ""),
        _refuse(200, "\x00\x01 not a search page"),
        _one_engine_refused,
        _one_engine_unreadable,
        _web_engines_unreadable,
    ],
    ids=["refused-connection", "timeout", "blocked", "rate-limited", "challenge-202", "challenge-200", "blank-reply", "unreadable", "one-engine-rate-limited", "one-engine-unreadable", "web-engines-unreadable"],
)
def test_failed_search_is_reported_as_failed(search, engines_reply, reply) -> None:
    engines_reply(reply)
    _assert_failed(search.invoke({"query": "a local business"}))


def test_missing_library_is_reported_as_failed(search, monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "ddgs", None)
    _assert_failed(search.invoke({"query": "a local business"}))


def test_only_a_real_empty_result_says_nothing_was_found(search, engines_reply) -> None:
    engines_reply(_empty)
    expected = "No results found" if search.name == "web_search" else "No images found"
    assert json.loads(search.invoke({"query": "a local business"})) == {"error": expected, "query": "a local business"}


def test_results_survive_when_some_engines_refuse(monkeypatch, engines_reply) -> None:
    config = MagicMock()
    config.get_tool_config.return_value = None
    monkeypatch.setattr(web, "get_app_config", lambda: config)
    wikipedia = '["q",["A Local Business"],[""],["https://en.wikipedia.org/wiki/A_Local_Business"]]'
    engines_reply(lambda url: (200, wikipedia if "opensearch" in url else '{"query":{"pages":{"1":{"extract":"About it"}}}}') if "wikipedia.org" in url else (403, CHALLENGE))
    assert json.loads(web.web_search_tool.invoke({"query": "a local business"}))["total_results"] == 1


class _RecordingModel(FakeToolCallingModel):
    seen: list = []

    def _generate(self, messages, *args, **kwargs):
        self.seen.append(list(messages))
        return super()._generate(messages, *args, **kwargs)


def test_model_is_told_the_search_failed_even_after_repeats(search, engines_reply) -> None:
    """What the model reads, through the real agent loop. What it then says needs a live model."""
    engines_reply(_raise(DDGSException(f"ConnectError: {SECRET}")))
    calls = [AIMessage(content="", tool_calls=[{"name": search.name, "args": {"query": f"a local business {i}"}, "id": f"call_{i}", "type": "tool_call"}]) for i in range(4)]
    model = _RecordingModel(responses=[*calls, AIMessage(content="done")], seen=[])
    agent = create_agent(model=model, tools=[search], middleware=[ToolProgressMiddleware(), ToolErrorHandlingMiddleware()])

    agent.invoke({"messages": [HumanMessage(content="What is online about us?")]})

    final_input = model.seen[-1]
    tool_messages = [message for message in final_input if isinstance(message, ToolMessage)]
    assert len(tool_messages) == 4
    for message in tool_messages:
        _assert_failed(message.content)
        assert message.additional_kwargs[TOOL_META_KEY]["error_type"] == "transient"
    everything = " ".join(str(message.content) for turn in model.seen for message in turn).lower()
    assert "no results" not in everything
    assert "10.1.2.3" not in everything
