"""Keep a search that failed apart from a search that found nothing."""

import json
import logging
from typing import Any, Literal

logger = logging.getLogger(__name__)

# What a reply says only when the engine looked and had nothing. Zero parsed items
# is not proof: a challenge page or a new page layout also parses to zero items.
_NOTHING_FOUND = {
    "text": "there are no results for this search",  # Yandex
    "images": '"results":[]',  # DuckDuckGo images JSON
}


class SearchFailedError(Exception):
    """The search did not complete, so nothing is known about the query."""


def search_failed_result(kind: str, query: str) -> str:
    """Build the tool result for a failed search. The cause stays in the server log."""
    return json.dumps(
        {
            # "temporarily unavailable" makes tool_result_meta classify this as transient, not no_results.
            "error": f"{kind} is temporarily unavailable. The search did not complete, so it is unknown what exists online.",
            "tell_the_user": "Say you could not search just now. Do not say that you searched or that nothing was found. Offer to try again or to continue without it.",
            "query": query,
        },
        ensure_ascii=False,
    )


def _watch_replies(ddgs: Any) -> list[str | None]:
    """Collect each engine's reply text, or None when it refused or never answered."""
    replies: list[str | None] = []
    get_engines = getattr(ddgs, "_get_engines", None)
    if get_engines is None:
        return replies

    def watched_engines(category: str, backend: str) -> list[Any]:
        engines = get_engines(category, backend)
        for engine in engines:

            def request(*args: Any, _send: Any = engine.request, **kwargs: Any) -> str | None:
                reply = None
                try:
                    reply = _send(*args, **kwargs)
                finally:
                    replies.append(reply)
                return reply

            engine.request = request
        return engines

    ddgs._get_engines = watched_engines
    return replies


def run_ddgs(category: Literal["text", "images"], query: str, **options: Any) -> list[dict]:
    """Search with DDGS. An empty list means an engine said so and no engine failed.

    DDGS raises the same "No results found." when every engine refused the request
    (403, 429, a 202 challenge page) as when there was truly nothing, so its error
    alone cannot tell the two apart. Anything unproven raises SearchFailedError.
    """
    failure: Exception | None = None
    replies: list[str | None] = []
    try:
        from ddgs import DDGS

        ddgs = DDGS(timeout=30)
        replies = _watch_replies(ddgs)
        results = getattr(ddgs, category)(query, **options)
        if results:
            return list(results)
    except Exception as e:
        failure = e

    no_engine_failed = all(replies) and (failure is None or str(failure) == "No results found.")
    if no_engine_failed and any(_NOTHING_FOUND[category] in reply for reply in replies if reply):
        return []
    refused = sum(not reply for reply in replies)
    logger.error("DDGS %s search failed, %d of %d engine requests unanswered: %s: %s", category, refused, len(replies), type(failure).__name__, failure)
    raise SearchFailedError from failure
