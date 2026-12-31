"""What a search tells the model when nothing usable came back."""

import json


def search_failed_result(query: str) -> str:
    """One answer for every cause, because the free engines do not show whether they were blocked or found nothing."""
    return json.dumps(
        {
            "error": "This search did not return anything I can use. That does not mean nothing exists. Say you could not confirm it, and offer to try again or go on without it.",
            "query": query,
        },
        ensure_ascii=False,
    )
