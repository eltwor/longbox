"""Series state: reading, hidden, favourites, tags, ongoing, next release."""

from __future__ import annotations

from datetime import date

from fastapi import (
    APIRouter,
    HTTPException,
)
from pydantic import BaseModel

from longbox.api.deps import (
    Connection,
    _flag,
    _require_series,
    _tags,
)
from longbox.api.next_release import (
    NextRelease,
    NextReleaseWrite,
    clear_override,
    roll_forward,
    store_override,
)
from longbox.api.next_release import (
    resolve as resolve_next_release,
)

router = APIRouter()


class ReadingState(BaseModel):
    canonical_series_id: int
    reading: bool


class HiddenState(BaseModel):
    """D4b: whether a volume is out of the Library. Not a delete, a hide."""

    canonical_series_id: int
    hidden: bool


class SeriesFavouriteState(BaseModel):
    canonical_series_id: int
    favourite: bool


class TagsState(BaseModel):
    canonical_series_id: int
    tags: list[str]


class TagsWrite(BaseModel):
    tags: list[str]


class OngoingWrite(BaseModel):
    """D113: the owner's own on/off, or null to hand the answer back to the catalogue."""

    ongoing: bool | None = None


class OngoingState(BaseModel):
    canonical_series_id: int
    #: The effective flag the page prints: his override, else GCD's, else null.
    ongoing: bool | None
    #: His own value, or null when there is no override and the catalogue answers.
    override: bool | None


# --- Ongoing (D113) --------------------------------------------------------
#
# `ongoing` was GCD's editorial flag through the series link, and the owner reported
# the cases where that is wrong: a renumbered run whose GCD series was closed years
# ago, a one-shot typed as current. Nothing in the catalogue can settle those, so his
# answer is stored and its absence is what makes the computed one effective. The write
# lands on the *series*: a run is a series, and a volume with no series link has no row
# to hang the flag on — which is exactly why the page prints nothing for it.

ONGOING_SQL = """
select case
           when cs.gcd_series_id is null then null
           else coalesce(gs.is_current, 0) = 1
       end,
       (select o.ongoing from user_series_ongoing o where o.canonical_series_id = cs.id)
from canonical_series cs
left join gcd.gcd_series gs on gs.id = cs.gcd_series_id
where cs.id = %s
"""


# --- Next release (D15) -----------------------------------------------------
#
# The estimate is never stored: it is a function of the book's last shipped date
# and of today, and a row holding it would be a second source of truth that goes
# stale by itself. Only the owner's override is a row, and its absence is what
# makes the estimate the effective date.


def _series_volume(conn: Connection, series_id: int) -> int | None:
    with conn.cursor() as cur:
        cur.execute(
            "select cv_volume_id from canonical_series where id = %s", (series_id,)
        )
        row = cur.fetchone()
        return row[0] if row is not None else None


def _ongoing_state(conn: Connection, series_id: int) -> OngoingState:
    with conn.cursor() as cur:
        cur.execute(ONGOING_SQL, (series_id,))
        row = cur.fetchone()
    computed, override = (row if row is not None else (None, None))
    return OngoingState(
        canonical_series_id=series_id,
        ongoing=override if override is not None else computed,
        override=override,
    )


def _normalise_tags(tags: list[str]) -> list[str]:
    return sorted({tag.strip() for tag in tags if tag.strip()})


@router.get("/series/{series_id}/reading", response_model=ReadingState)
def get_reading(series_id: int, conn: Connection) -> ReadingState:
    _require_series(conn, series_id)
    return ReadingState(
        canonical_series_id=series_id,
        reading=_flag(conn, "user_series_reading", "canonical_series_id", series_id),
    )


@router.put("/series/{series_id}/reading", response_model=ReadingState)
def set_reading(series_id: int, conn: Connection) -> ReadingState:
    _require_series(conn, series_id)
    with conn.cursor() as cur:
        cur.execute(
            "insert into user_series_reading (canonical_series_id) values (%s) "
            "on conflict (canonical_series_id) do nothing",
            (series_id,),
        )
    conn.commit()  # P9: commit in-handler so the snapshot invalidation is post-commit and pre-response
    return ReadingState(canonical_series_id=series_id, reading=True)


@router.delete("/series/{series_id}/reading", response_model=ReadingState)
def clear_reading(series_id: int, conn: Connection) -> ReadingState:
    _require_series(conn, series_id)
    with conn.cursor() as cur:
        cur.execute(
            "delete from user_series_reading where canonical_series_id = %s",
            (series_id,),
        )
    conn.commit()  # P9: post-commit invalidation fires in-handler, before the response
    return ReadingState(canonical_series_id=series_id, reading=False)


@router.get("/series/{series_id}/hidden", response_model=HiddenState)
def get_hidden(series_id: int, conn: Connection) -> HiddenState:
    _require_series(conn, series_id)
    return HiddenState(
        canonical_series_id=series_id,
        hidden=_flag(conn, "user_series_hidden", "canonical_series_id", series_id),
    )


@router.put("/series/{series_id}/hidden", response_model=HiddenState)
def hide_series(series_id: int, conn: Connection) -> HiddenState:
    """Remove a volume from the Library (D4b).

    Nothing is deleted: this drops the volume out of `GET /library/gallery`, so its
    card and its share of the To read / Favourites / Caught up counts go with it.
    Read marks, tags, Reading, To read and Favourite all stay, which is what makes
    the action reversible.
    """
    _require_series(conn, series_id)
    with conn.cursor() as cur:
        cur.execute(
            "insert into user_series_hidden (canonical_series_id) values (%s) "
            "on conflict (canonical_series_id) do nothing",
            (series_id,),
        )
    conn.commit()  # P9: post-commit invalidation fires in-handler, before the response
    return HiddenState(canonical_series_id=series_id, hidden=True)


@router.delete("/series/{series_id}/hidden", response_model=HiddenState)
def restore_series(series_id: int, conn: Connection) -> HiddenState:
    _require_series(conn, series_id)
    with conn.cursor() as cur:
        cur.execute(
            "delete from user_series_hidden where canonical_series_id = %s",
            (series_id,),
        )
    conn.commit()  # P9: post-commit invalidation fires in-handler, before the response
    return HiddenState(canonical_series_id=series_id, hidden=False)


@router.put("/series/{series_id}/next-release", response_model=NextRelease)
def set_next_release(
    series_id: int, conn: Connection, body: NextReleaseWrite
) -> NextRelease:
    """Set or clear the manual date. An override wins verbatim, with no rolling."""
    _require_series(conn, series_id)
    if body.date is None:
        clear_override(conn, series_id)
    else:
        store_override(conn, series_id, body.date)
    conn.commit()
    return resolve_next_release(conn, series_id, _series_volume(conn, series_id), date.today())


@router.post("/series/{series_id}/next-release/advance", response_model=NextRelease)
def advance_next_release(series_id: int, conn: Connection) -> NextRelease:
    """"Advance" turns what the page shows into the owner's word for the next one.

    It resolves the effective date, rolls it forward in four-week steps until it is
    today or later, and writes that as the override — so the next time the estimate
    drifts, the page still says the date the reader last saw.
    """
    _require_series(conn, series_id)
    volume = _series_volume(conn, series_id)
    today = date.today()
    current = resolve_next_release(conn, series_id, volume, today)
    if current.date is None:
        raise HTTPException(
            status_code=422, detail="no released issue to count from"
        )
    store_override(conn, series_id, roll_forward(current.date, today))
    conn.commit()
    return resolve_next_release(conn, series_id, volume, today)


@router.get("/series/{series_id}/tags", response_model=TagsState)
def get_tags(series_id: int, conn: Connection) -> TagsState:
    _require_series(conn, series_id)
    return TagsState(canonical_series_id=series_id, tags=_tags(conn, series_id))


@router.put("/series/{series_id}/tags", response_model=TagsState)
def set_tags(
    series_id: int,
    conn: Connection,
    body: TagsWrite,
) -> TagsState:
    _require_series(conn, series_id)
    tags = _normalise_tags(body.tags)
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "delete from user_series_tag where canonical_series_id = %s",
            (series_id,),
        )
        for tag in tags:
            cur.execute(
                "insert into user_series_tag (canonical_series_id, tag) "
                "values (%s, %s)",
                (series_id, tag),
            )
    conn.commit()  # P9: the block above is a savepoint; commit the outer transaction here
    return TagsState(canonical_series_id=series_id, tags=tags)


@router.delete("/series/{series_id}/tags", response_model=TagsState)
def clear_tags(series_id: int, conn: Connection) -> TagsState:
    _require_series(conn, series_id)
    with conn.cursor() as cur:
        cur.execute(
            "delete from user_series_tag where canonical_series_id = %s",
            (series_id,),
        )
    conn.commit()  # P9: post-commit invalidation fires in-handler, before the response
    return TagsState(canonical_series_id=series_id, tags=[])


@router.get("/series/{series_id}/favourite", response_model=SeriesFavouriteState)
def get_series_favourite(series_id: int, conn: Connection) -> SeriesFavouriteState:
    _require_series(conn, series_id)
    return SeriesFavouriteState(
        canonical_series_id=series_id,
        favourite=_flag(
            conn, "user_series_favourite", "canonical_series_id", series_id
        ),
    )


@router.put("/series/{series_id}/favourite", response_model=SeriesFavouriteState)
def set_series_favourite(series_id: int, conn: Connection) -> SeriesFavouriteState:
    _require_series(conn, series_id)
    with conn.cursor() as cur:
        cur.execute(
            "insert into user_series_favourite (canonical_series_id) values (%s) "
            "on conflict (canonical_series_id) do nothing",
            (series_id,),
        )
    conn.commit()  # P9: post-commit invalidation fires in-handler, before the response
    return SeriesFavouriteState(canonical_series_id=series_id, favourite=True)


@router.delete("/series/{series_id}/favourite", response_model=SeriesFavouriteState)
def clear_series_favourite(series_id: int, conn: Connection) -> SeriesFavouriteState:
    _require_series(conn, series_id)
    with conn.cursor() as cur:
        cur.execute(
            "delete from user_series_favourite where canonical_series_id = %s",
            (series_id,),
        )
    conn.commit()  # P9: post-commit invalidation fires in-handler, before the response
    return SeriesFavouriteState(canonical_series_id=series_id, favourite=False)


@router.put("/series/{series_id}/ongoing", response_model=OngoingState)
def set_ongoing(
    series_id: int, conn: Connection, body: OngoingWrite
) -> OngoingState:
    """Write the owner's on/off, or clear it with `null`.

    Committed here, like the next-release pair beside it: the reply is the state the
    write produced, so the transaction must be durable before it is read back.
    """
    _require_series(conn, series_id)
    with conn.cursor() as cur:
        if body.ongoing is None:
            cur.execute(
                "delete from user_series_ongoing where canonical_series_id = %s",
                (series_id,),
            )
        else:
            cur.execute(
                "insert into user_series_ongoing (canonical_series_id, ongoing)"
                " values (%s, %s)"
                " on conflict (canonical_series_id) do update"
                " set ongoing = excluded.ongoing, updated_at = now()",
                (series_id, body.ongoing),
            )
    conn.commit()
    return _ongoing_state(conn, series_id)


@router.delete("/series/{series_id}/ongoing", response_model=OngoingState)
def clear_ongoing(series_id: int, conn: Connection) -> OngoingState:
    """Hand the flag back to the catalogue in one click."""
    _require_series(conn, series_id)
    with conn.cursor() as cur:
        cur.execute(
            "delete from user_series_ongoing where canonical_series_id = %s",
            (series_id,),
        )
    conn.commit()
    return _ongoing_state(conn, series_id)
