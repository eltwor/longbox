"""D218: ignore a ComicVine volume: /cv-volumes/{cv_volume_id}/hide.

The same shape as a series' hide (D4b): a stored flag, a document that states it, and
the two routes that move it. It is a separate namespace because the thing being named
is separate — a ComicVine volume, not a `canonical_series` — and because the volume
this exists for is exactly the one with no series to hang a flag on.
"""

from __future__ import annotations

from fastapi import (
    APIRouter,
    HTTPException,
)

from longbox.api.cv_volume_hidden import (
    CvVolumeHiddenState,
    hide_volume,
    is_hidden,
    unhide_volume,
    volume_exists,
)
from longbox.api.deps import Connection

router = APIRouter()


def _require_volume(conn: Connection, cv_volume_id: int) -> None:
    if not volume_exists(conn, cv_volume_id):
        raise HTTPException(status_code=404, detail="comicvine volume not found")


@router.get("/cv-volumes/{cv_volume_id}/hide", response_model=CvVolumeHiddenState)
def get_cv_volume_hidden(cv_volume_id: int, conn: Connection) -> CvVolumeHiddenState:
    """Whether this volume is ignored, for a client that asks directly."""
    _require_volume(conn, cv_volume_id)
    return CvVolumeHiddenState(
        cv_volume_id=cv_volume_id, hidden=is_hidden(conn, cv_volume_id)
    )


@router.post("/cv-volumes/{cv_volume_id}/hide", response_model=CvVolumeHiddenState)
def hide_cv_volume(cv_volume_id: int, conn: Connection) -> CvVolumeHiddenState:
    """Ignore this volume: its issues leave Pending, the Library and the catalogue.

    Nothing is deleted and no read mark moves, so the action is reversible — the
    volume page still answers for it and offers the way back. A wrong pull is the
    whole point: ComicVine files some collected volumes as if they held singular
    issues, and those issues have no GCD identity and no series either.
    """
    _require_volume(conn, cv_volume_id)
    hide_volume(conn, cv_volume_id)
    conn.commit()  # P9: post-commit invalidation fires in-handler, before the response
    return CvVolumeHiddenState(cv_volume_id=cv_volume_id, hidden=True)


@router.delete("/cv-volumes/{cv_volume_id}/hide", response_model=CvVolumeHiddenState)
def restore_cv_volume(cv_volume_id: int, conn: Connection) -> CvVolumeHiddenState:
    _require_volume(conn, cv_volume_id)
    unhide_volume(conn, cv_volume_id)
    conn.commit()  # P9: post-commit invalidation fires in-handler, before the response
    return CvVolumeHiddenState(cv_volume_id=cv_volume_id, hidden=False)
