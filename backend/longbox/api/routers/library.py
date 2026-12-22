"""The Library page and its gallery: /library and /library/gallery."""

from __future__ import annotations

from fastapi import APIRouter

from longbox.api import gallery_cache
from longbox.api.deps import Connection
from longbox.api.library import (
    LibraryGallery,
    LibraryResponse,
    load_library,
)

router = APIRouter()


@router.get("/library", response_model=LibraryResponse)
def get_library(conn: Connection) -> LibraryResponse:
    return load_library(conn)


@router.get("/library/gallery", response_model=LibraryGallery)
def get_library_gallery() -> LibraryGallery:
    """The Library page in one response (D3), served from the P9 snapshot when fresh.

    A separate route rather than a reshape of `/library`: the shelf's 4,592 issue
    rows are what the Gallery, Editions and the issue overlay read, and a page of
    cards needs none of them. The three derived states are computed by this
    query, never by the page.

    P9: no `Connection` dependency here on purpose. The access gate has already
    run (app.py's middleware runs before routing), and the snapshot is consulted
    before any database connection is opened — a hit opens none, which is the
    whole point. A miss loads exactly as this route always did, errors included.
    """
    return gallery_cache.serve()
