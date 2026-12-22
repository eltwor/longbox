"""Search over the catalogue and over issues."""

from __future__ import annotations

from fastapi import (
    APIRouter,
    Query,
)

from longbox.api.deps import Connection
from longbox.api.issue_search import (
    IssueChoice,
    search_issues,
)
from longbox.api.search import (
    SearchResponse,
    search_all,
)

router = APIRouter()


# --- Search -----------------------------------------------------------------


@router.get("/search", response_model=SearchResponse)
def get_search(
    conn: Connection,
    q: str = "",
    limit: int = Query(20, ge=1, le=50),
) -> SearchResponse:
    """Series, characters and creators by name or alias, all local.

    An empty query answers three empty lists; searching is not browsing.
    """
    return search_all(conn, q, limit)


@router.get("/search/issues", response_model=list[IssueChoice])
def get_issue_search(
    conn: Connection,
    q: str = "",
    limit: int = Query(20, ge=1, le=50),
) -> list[IssueChoice]:
    """Issues by series name, title or number — the reading-list picker's search.

    Its own route rather than a fourth group on `/search`: the Search page asks
    which series to open, and a reading list asks which issue to append.
    """
    return search_issues(conn, q, limit)
