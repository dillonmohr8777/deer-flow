"""A free search with nothing usable gives one answer, and never says nothing was found.

These run the real ddgs library and fake only its HTTP client, because ddgs raises
the same "No results found." for a refused request as for a truly empty page.
"""

import inspect
import json
import sys
import time
from types import SimpleNamespace

import pytest
from _agent_e2e_helpers import FakeToolCallingModel
from ddgs.engines import ENGINES
from ddgs.exceptions import DDGSException, TimeoutException
from langchain.agents import create_agent
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from deerflow.agents.middlewares.tool_error_handling_middleware import ToolErrorHandlingMiddleware
from deerflow.agents.middlewares.tool_progress_middleware import ToolProgressMiddleware
from deerflow.community import search_failure
from deerflow.community.ddg_search import tools as web
from deerflow.community.image_search import tools as images

QUERY = "a local business"
UNUSABLE = "This search did not return anything I can use. That does not mean nothing exists. Say you could not confirm it, and offer to try again or go on without it."
SECRET = "tcp connect to 10.1.2.3:443 key=sk-test-123"
HUMAN_CHECK = "<html>Please verify you are human</html>"
YANDEX_EMPTY = "<html><body><b>Sorry, there are no results for this search</b></body></html>"
YANDEX_HIT = '<li class="serp-item"><h3><a href="https://example.com/a">A Local Business</a></h3><div class="text">About it</div></li>'
IMAGE_TOKEN = {"https://duckduckgo.com": 'vqd="4-123"', "bing.com": "<html></html>"}
TIMED_OUT = TimeoutException(f"operation timed out {SECRET}")


@pytest.fixture
def run(monkeypatch):
    """Search with fake engine replies, keyed by part of the URL. A bare string is a 200."""
    replies, options = {}, {}

    def request(self, method, url, *args, **kwargs):
        reply = next(reply for part, reply in replies.items() if part in url)
        if isinstance(reply, Exception):
            time.sleep(0.08)  # let the other engine answer first
            raise reply
        status, body = reply if isinstance(reply, tuple) else (200, reply)
        return SimpleNamespace(status_code=status, text=body, content=body.encode())

    config = SimpleNamespace(get_tool_config=lambda name: SimpleNamespace(model_extra=options))
    monkeypatch.setattr("ddgs.http_client.HttpClient.request", request)
    monkeypatch.setattr(web, "get_app_config", lambda: config)
    monkeypatch.setattr(images, "get_app_config", lambda: config)

    def search(tool, new_replies: dict, backend: str = "auto") -> str:
        replies.update(new_replies)
        options["backend"] = backend
        return tool.invoke({"query": QUERY})

    return search


both_tools = pytest.mark.parametrize("tool", [web.web_search_tool, images.image_search_tool], ids=["web", "image"])


@both_tools
@pytest.mark.parametrize(
    "reply",
    [DDGSException(f"ConnectError: {SECRET}"), TIMED_OUT, (403, HUMAN_CHECK), (429, HUMAN_CHECK), (202, HUMAN_CHECK), HUMAN_CHECK, "", "\x00\x01 not a search page", '{"results":[]}'],
    ids=["refused", "timeout", "blocked", "rate-limited", "challenge-202", "challenge-200", "blank", "unreadable", "empty"],
)
def test_every_cause_gets_the_same_answer(run, tool, reply) -> None:
    assert json.loads(run(tool, {"": reply})) == {"error": UNUSABLE, "query": QUERY}


@pytest.mark.parametrize(
    ("tool", "backend", "replies"),
    [
        pytest.param(web.web_search_tool, "brave,yandex", {"yandex": YANDEX_EMPTY, "brave": HUMAN_CHECK}, id="empty-plus-human-check"),
        pytest.param(web.web_search_tool, "brave,yandex", {"yandex": YANDEX_EMPTY, "brave": "\ufffd\ufffd\x00"}, id="empty-plus-garbled"),
        pytest.param(web.web_search_tool, "brave", {"brave": f"<html><title>there are no results for this search</title>{HUMAN_CHECK}</html>"}, id="echoed-title"),
        pytest.param(images.image_search_tool, "auto", {"i.js": '{"error":"rate limited","results":[]}', **IMAGE_TOKEN}, id="image-explicit-error"),
        pytest.param(web.web_search_tool, "yandex", {"yandex": YANDEX_EMPTY}, id="real-empty"),
        pytest.param(web.web_search_tool, "brave,yandex", {"yandex": YANDEX_EMPTY, "brave": (429, HUMAN_CHECK)}, id="empty-plus-429"),
        pytest.param(web.web_search_tool, "brave,yandex", {"yandex": YANDEX_EMPTY, "brave": TIMED_OUT}, id="empty-plus-timeout"),
        pytest.param(web.web_search_tool, "yandex", {"yandex": YANDEX_EMPTY.replace("there are no results", "nothing matched")}, id="changed-wording"),
        pytest.param(images.image_search_tool, "auto", {"i.js": '{"results":[]}', **IMAGE_TOKEN}, id="image-empty"),
        pytest.param(images.image_search_tool, "auto", {"i.js": '{"results": []}', **IMAGE_TOKEN}, id="image-empty-spaced"),
        # Not from the review: an item with no link is not a usable result.
        pytest.param(web.web_search_tool, "yandex", {"yandex": '<li class="serp-item">Sorry, there are no results</li>'}, id="item-without-link"),
        pytest.param(images.image_search_tool, "auto", {"i.js": '{"results":[{"title":"t"}]}', **IMAGE_TOKEN}, id="image-without-link"),
    ],
)
def test_reviewed_replies_get_the_same_answer(run, tool, backend, replies) -> None:
    assert json.loads(run(tool, replies, backend)) == {"error": UNUSABLE, "query": QUERY}


def test_usable_results_are_returned_when_another_engine_fails(run) -> None:
    result = json.loads(run(web.web_search_tool, {"yandex": YANDEX_HIT, "brave": TIMED_OUT}, "brave,yandex"))
    assert result == {"query": QUERY, "total_results": 1, "results": [{"title": "A Local Business", "url": "https://example.com/a", "content": "About it"}]}

    hit = '{"results":[{"title":"A","image":"https://example.com/a.jpg","thumbnail":"https://example.com/t.jpg"}]}'
    result = json.loads(run(images.image_search_tool, {"i.js": hit, **IMAGE_TOKEN}))
    assert result["results"] == [{"title": "A", "image_url": "https://example.com/a.jpg", "thumbnail_url": "https://example.com/t.jpg"}]


@pytest.mark.parametrize("image", ["", '"image":"",', '"image":null,'], ids=["missing", "empty", "null"])
def test_a_picture_with_only_a_thumbnail_is_kept(run, image):
    hit = '{"results":[{"title":"Photo",' + image + '"thumbnail":"https://example.org/thumb.jpg"}]}'
    result = json.loads(run(images.image_search_tool, {"i.js": hit, **IMAGE_TOKEN}))
    assert result["results"][0]["thumbnail_url"] == "https://example.org/thumb.jpg"
    assert "error" not in result


def _broken_library(**kwargs):
    raise RuntimeError(SECRET)


@both_tools
@pytest.mark.parametrize("library", [None, SimpleNamespace(DDGS=_broken_library)], ids=["missing", "broken"])
def test_library_that_cannot_start_gets_the_same_answer(run, monkeypatch, tool, library) -> None:
    monkeypatch.setitem(sys.modules, "ddgs", library)
    assert json.loads(run(tool, {})) == {"error": UNUSABLE, "query": QUERY}


def test_no_wording_claims_nothing_was_found_or_names_an_engine() -> None:
    for module in (web, images, search_failure):
        source = inspect.getsource(module).lower()
        assert not [claim for claim in ("no results", "no images", "nothing found", "nothing was found") if claim in source]
    engines = {name for category in ENGINES.values() for name in category}
    assert len(engines) > 5
    assert not [word for word in (*engines, "ddgs", "http", "://", "key", ".com") if word in UNUSABLE.lower()]


class _RecordingModel(FakeToolCallingModel):
    seen: list = []

    def _generate(self, messages, *args, **kwargs):
        self.seen.append(list(messages))
        return super()._generate(messages, *args, **kwargs)


@both_tools
def test_model_never_reads_no_results_even_after_repeats(run, tool) -> None:
    """What the model reads, through the real agent loop. What it then says needs a live model."""
    run(tool, {"": DDGSException(f"ConnectError: {SECRET}")})
    calls = [AIMessage(content="", tool_calls=[{"name": tool.name, "args": {"query": f"{QUERY} {i}"}, "id": f"call_{i}", "type": "tool_call"}]) for i in range(4)]
    model = _RecordingModel(responses=[*calls, AIMessage(content="done")], seen=[])
    agent = create_agent(model=model, tools=[tool], middleware=[ToolProgressMiddleware(), ToolErrorHandlingMiddleware()])

    agent.invoke({"messages": [HumanMessage(content="What is online about us?")]})

    answers = [json.loads(message.content)["error"] for message in model.seen[-1] if isinstance(message, ToolMessage)]
    assert answers == [UNUSABLE] * 4
    everything = " ".join(str(message.content) for turn in model.seen for message in turn).lower()
    assert "no results" not in everything
    assert "10.1.2.3" not in everything
