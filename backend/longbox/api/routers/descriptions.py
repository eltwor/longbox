"""A series' description."""

from __future__ import annotations

from fastapi import (
    APIRouter,
    HTTPException,
)

from longbox.api.deps import (
    Connection,
    _require_series,
)
from longbox.api.descriptions import (
    DescriptionState,
    DescriptionWrite,
    clean_text,
    clear_description,
    description_state,
    store_description,
)

router = APIRouter()


@router.get("/series/{series_id}/description", response_model=DescriptionState)
def get_description(series_id: int, conn: Connection) -> DescriptionState:
    """What the owner has written for this series, which is the only stored part."""
    _require_series(conn, series_id)
    return description_state(conn, series_id)


@router.put("/series/{series_id}/description", response_model=DescriptionState)
def set_description(
    series_id: int,
    conn: Connection,
    body: DescriptionWrite,
) -> DescriptionState:
    """Set or clear the owner's description (D44), by D18's cover rules exactly.

    A null — or a blank string — clears it, which hands the volume back to the
    catalogue's first paragraph and deletes the row: "no row" and "no description"
    are never two different states. The words are checked here rather than in the
    page, so an empty or endless field is refused by the thing that stores it.
    """
    _require_series(conn, series_id)
    if body.text is None or not body.text.strip():
        state = clear_description(conn, series_id)
    else:
        try:
            text = clean_text(body.text)
        except ValueError as exc:
            conn.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from None
        state = store_description(conn, series_id, text)
    conn.commit()
    return state
