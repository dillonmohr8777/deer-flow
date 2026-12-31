import json
import logging

from langchain.tools import tool
from tavily import TavilyClient
from tavily.errors import ForbiddenError, InvalidAPIKeyError, MissingAPIKeyError, UsageLimitExceededError

from deerflow.community.ddg_search.tools import web_search_tool as free_web_search_tool
from deerflow.community.search_failure import search_failed_result
from deerflow.community.search_time_range import SearchTimeRange
from deerflow.config import get_app_config

logger = logging.getLogger(__name__)

# The SDK waits 60 seconds. With a backup ready, a person should not wait that long.
_SECONDS_BEFORE_BACKUP = 15

# What staff read in the log. The error's own text can hold the key or the search, so it is never logged.
_WHY = {
    MissingAPIKeyError: "no key is set",
    InvalidAPIKeyError: "the key was refused",
    ForbiddenError: "the plan's searches are used up, or access is blocked",
    UsageLimitExceededError: "too many searches at once",
}


def _get_tavily_client(tool_name: str = "web_search") -> TavilyClient:
    config = get_app_config().get_tool_config(tool_name)
    api_key = None
    if config is not None and "api_key" in config.model_extra:
        api_key = config.model_extra.get("api_key")
    return TavilyClient(api_key=api_key)


def _search(query: str, time_range: SearchTimeRange | None, **search_kwargs: object) -> dict:
    config = get_app_config().get_tool_config("web_search")
    max_results = 5
    if config is not None and "max_results" in config.model_extra:
        max_results = config.model_extra.get("max_results")

    client = _get_tavily_client()
    search_kwargs["max_results"] = max_results
    if config is not None:
        for key in ("include_domains", "exclude_domains"):
            if key in config.model_extra:
                search_kwargs[key] = config.model_extra[key]
    if search_kwargs.get("include_domains"):
        search_kwargs["include_domains_mode"] = "filter"
    if time_range is not None:
        search_kwargs["time_range"] = time_range
    return client.search(query, **search_kwargs)


def _normalize(res: dict) -> list[dict]:
    return [
        {
            "title": result["title"],
            "url": result["url"],
            "snippet": result["content"],
        }
        for result in res["results"]
    ]


@tool("web_search", parse_docstring=True)
def web_search_tool(query: str, time_range: SearchTimeRange | None = None) -> str:
    """Search the web.

    Args:
        query: The query to search for.
        time_range: Optional relative publication/update window. Use only when the request requires recent results.
    """
    return json.dumps(_normalize(_search(query, time_range)), indent=2, ensure_ascii=False)


@tool("web_search", parse_docstring=True)
def web_search_with_backup_tool(query: str, time_range: SearchTimeRange | None = None) -> str:
    """Search the web for information. Use this tool to find current information, news, articles, and facts from the internet.

    Args:
        query: Search keywords describing what you want to find. Be specific for better results.
        time_range: Optional relative publication/update window. Use only when the request requires recent results.
    """
    try:
        results = _normalize(_search(query, time_range, timeout=_SECONDS_BEFORE_BACKUP))
        if any(result["url"] for result in results):
            return json.dumps(results, indent=2, ensure_ascii=False)
        why = "no usable results"
    except Exception as e:
        why = _WHY.get(type(e), type(e).__name__)
    logger.warning("Tavily did not answer a web search: %s", why)

    config = get_app_config().get_tool_config("web_search")
    if config is not None and (config.model_extra.get("include_domains") or config.model_extra.get("exclude_domains")):
        # The free search cannot honor a source restriction, so do not widen it.
        return search_failed_result(query)
    return free_web_search_tool.func(query=query, time_range=time_range)


@tool("web_fetch", parse_docstring=True)
def web_fetch_tool(url: str) -> str:
    """Fetch the contents of a web page at a given URL.
    Only fetch EXACT URLs that have been provided directly by the user or have been returned in results from the web_search and web_fetch tools.
    This tool can NOT access content that requires authentication, such as private Google Docs or pages behind login walls.
    Do NOT add www. to URLs that do NOT have them.
    URLs must include the schema: https://example.com is a valid URL while example.com is an invalid URL.

    Args:
        url: The URL to fetch the contents of.
    """
    client = _get_tavily_client("web_fetch")
    res = client.extract([url])
    if "failed_results" in res and len(res["failed_results"]) > 0:
        return f"Error: {res['failed_results'][0]['error']}"
    elif "results" in res and len(res["results"]) > 0:
        result = res["results"][0]
        # Extract results guarantee a URL and content, but not a page title.
        title = result.get("title") or result.get("url") or url
        return f"# {title}\n\n{result['raw_content'][:4096]}"
    else:
        return "Error: No results found"
