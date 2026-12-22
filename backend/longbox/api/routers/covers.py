"""Cover images: the proxy and the four cover states."""

from __future__ import annotations

from fastapi import (
    APIRouter,
    HTTPException,
    Query,
    Response,
)

from longbox.api import cover_proxy
from longbox.api.characters import unknown as unknown_character
from longbox.api.covers import (
    CharacterCoverState,
    CoverState,
    CoverWrite,
    EditionCoverState,
    character_cover_state,
    clean_cover_url,
    clear_character_cover,
    clear_cover,
    clear_edition_cover,
    cover_state,
    edition_cover_state,
    store_character_cover,
    store_cover,
    store_edition_cover,
)
from longbox.api.deps import (
    Connection,
    _require_edition,
    _require_series,
)

router = APIRouter()


@router.get("/covers", response_class=Response)
def get_cover_image(src: str = Query(...)) -> Response:
    """One cover image, kept on this disk after the first fetch (D92).

    Every card in a grid points at `comicvine.gamespot.com`, and a browser opens about
    six connections to one host: fifty covers behind one internet host is a slow page
    no matter how fast this API is, and going back to page 2 re-downloads page 1.
    Serving the bytes from here makes the second view local and keeps the network out
    of the loop entirely.

    It is not a general proxy. The address must be http(s) on a cover host, or the
    answer is 404 — a route that fetches whatever address it is handed would fetch
    `http://127.0.0.1:5432` for anyone who asked. And it never touches the ComicVine
    client: a JPEG is not an API call, costs no budget and writes no
    `cv.request_log` row. The page falls back to the direct image on any failure, so
    this route may say no without breaking a page.
    """
    try:
        cleaned = cover_proxy.check_url(src)
        data, media, source = cover_proxy.read_cover(cleaned)
    except cover_proxy.CoverError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    return Response(
        content=data,
        media_type=media,
        headers={
            "Cache-Control": cover_proxy.CACHE_CONTROL,
            "ETag": f'"{cover_proxy.digest(cleaned)}"',
            "X-Cover-Source": source,
        },
    )


@router.get("/series/{series_id}/cover", response_model=CoverState)
def get_cover(series_id: int, conn: Connection) -> CoverState:
    _require_series(conn, series_id)
    return cover_state(conn, series_id)


@router.put("/series/{series_id}/cover", response_model=CoverState)
def set_cover(
    series_id: int,
    conn: Connection,
    body: CoverWrite,
) -> CoverState:
    """Set or clear the owner's cover (D18).

    A null — or a blank string — clears it, which hands the volume back to the two
    source covers and deletes the row: "no row" and "no cover" are never two
    different states. The URL is checked here rather than in the page, so a bad
    address is refused by the thing that stores it.
    """
    _require_series(conn, series_id)
    if body.cover_url is None or not body.cover_url.strip():
        state = clear_cover(conn, series_id)
    else:
        try:
            url = clean_cover_url(body.cover_url)
        except ValueError as exc:
            conn.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from None
        state = store_cover(conn, series_id, url)
    conn.commit()
    return state


@router.get("/characters/{character_id}/cover", response_model=CharacterCoverState)
def get_character_cover(character_id: int, conn: Connection) -> CharacterCoverState:
    """What the owner has set on this person; the rest of the chain is in the payloads."""
    if unknown_character(conn, character_id):
        raise HTTPException(status_code=404, detail="unknown character")
    return character_cover_state(conn, character_id)


@router.put("/characters/{character_id}/cover", response_model=CharacterCoverState)
def set_character_cover(
    character_id: int,
    conn: Connection,
    body: CoverWrite,
) -> CharacterCoverState:
    """Set or clear a person's portrait (D47), by D18's rules exactly.

    A null — or a blank string — clears it, which hands the character back to its own
    ComicVine picture and then to the best portrait in its family, and deletes the row:
    "no row" and "no override" are never two different states. The URL is checked by
    the thing that stores it, so a page address is refused with a sentence.
    """
    if unknown_character(conn, character_id):
        raise HTTPException(status_code=404, detail="unknown character")
    if body.cover_url is None or not body.cover_url.strip():
        state = clear_character_cover(conn, character_id)
    else:
        try:
            url = clean_cover_url(body.cover_url)
        except ValueError as exc:
            conn.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from None
        state = store_character_cover(conn, character_id, url)
    conn.commit()
    return state


@router.get("/editions/{edition_id}/cover", response_model=EditionCoverState)
def get_edition_cover(edition_id: int, conn: Connection) -> EditionCoverState:
    """What the owner has set on this book; the rest of the chain is in the payloads."""
    _require_edition(conn, edition_id)
    return edition_cover_state(conn, edition_id)


@router.put("/editions/{edition_id}/cover", response_model=EditionCoverState)
def set_edition_cover(
    edition_id: int,
    conn: Connection,
    body: CoverWrite,
) -> EditionCoverState:
    """Set or clear a book's cover (D37), by D18's rules exactly.

    A null — or a blank string — clears it, which hands the book back to its first
    issue and deletes the row. The URL is checked by the thing that stores it, so a
    page address is refused with a sentence rather than stored.
    """
    _require_edition(conn, edition_id)
    if body.cover_url is None or not body.cover_url.strip():
        state = clear_edition_cover(conn, edition_id)
    else:
        try:
            url = clean_cover_url(body.cover_url)
        except ValueError as exc:
            conn.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from None
        state = store_edition_cover(conn, edition_id, url)
    conn.commit()
    return state
