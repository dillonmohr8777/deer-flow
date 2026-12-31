# Tavily tools

The client helper selects credentials by tool name: search defaults to
`web_search`, fetch passes `web_fetch`, and an omitted key uses the SDK's
`TAVILY_API_KEY` fallback. Keep credential regressions in `backend/tests/test_tavily_tools.py`
on the real helper and SDK constructor, mocking only search/extract calls.

Search forwards `include_domains` and `exclude_domains` only when present in
the `web_search` tool config's `model_extra`, alongside `max_results` and optional
`time_range`. Preserve explicit empty lists (no restriction of that kind) and
omit absent keys. These are deployment-only search-source settings; keep the
model-visible signature limited to `query` and `time_range`. Offline regressions
in `backend/tests/test_tavily_tools.py` pin SDK arguments and the tool schema.
For non-empty `include_domains`, explicitly send `include_domains_mode="filter"`
through the SDK's keyword arguments; inclusion must restrict sources rather than
boost them. Omit the mode when the include list is absent or empty.

`web_search_with_backup_tool` is a second `web_search` entry, off unless `use:`
names it: Tavily for 15 seconds, then `ddg_search`, then `search_failed_result`.
Any exception moves on, including a missing key and the 429, 432 and 433 limits,
and so does a reply with no linked result. It never says "No results found".
Staff get one warning per fallback, worded by `_WHY`; never log the SDK's error
text, which can hold the key or the query.
A configured domain restriction skips the backup, which cannot honor it.
`backend/tests/test_search_with_backup.py` pins this with both real libraries and
fake HTTP clients.
