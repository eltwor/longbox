"""D157: ComicVine's volume search, for the add flow's step 1.

A user-initiated call, so it spends the rolling hour and logs to `cv.request_log`."""

from __future__ import annotations

from longbox.comicvine.client import ComicVineClient

#: The fields the search group actually draws. Asking for fewer keeps the reply small;
#: `publisher` and `image` come back as linked objects with their names in them.
VOLUME_FIELDS = "id,name,start_year,count_of_issues,publisher,image,site_detail_url"


def search_volumes(
    client: ComicVineClient, query: str, limit: int = 20
) -> dict[str, object]:
    """One `/search/` over volumes. The caller owns the budget and the failure policy."""
    return client.get(
        "/search/",
        {
            "query": query,
            "resources": "volume",
            "limit": limit,
            "field_list": VOLUME_FIELDS,
        },
    )
