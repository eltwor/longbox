"""What is waiting on ComicVine or on GCD: /pending."""

from __future__ import annotations

from fastapi import APIRouter

from longbox.api.deps import Connection
from longbox.api.pending import (
    PendingPage,
    load_pending,
)

router = APIRouter()


@router.get("/pending", response_model=PendingPage)
def get_pending(conn: Connection) -> PendingPage:
    """D125: what is waiting on ComicVine or on GCD, and the action for each.

    Three lists, one question each: volumes ComicVine knows and the catalogue cannot
    describe yet, issues with no GCD identity, and read issues whose pages would print
    an empty cast. Every list is a local read — the page's own actions are the existing
    routes (`POST /volumes/{id}/pair`, `POST /issues/{id}/fetch`) — so asking for the
    page cannot move `cv.request_log`.
    """
    return load_pending(conn)
