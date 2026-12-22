"""When the next issue of a still-running series should land (D15).

Recomputed from the anchor on every read; only the owner's override is stored."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from datetime import date, timedelta
from typing import Literal

import psycopg
from pydantic import BaseModel

from longbox.api.cvdates import as_date

#: Four weeks: one shipping month, which is what a monthly series means by "next".
STEP_DAYS = 28

#: P1a (measured 2026-12-21 on a clone of the local database): `as_date`'s shape
#: subquery is a plain `select`, so the planner flattens it into the scalar
#: subquery and re-runs `regexp_match` once per `p[N]` reference — EXPLAIN VERBOSE
#: showed 40 regexp calls in ANCHORS_SQL's plan, and the gallery's warm median was
#: about 1.2 s locally (465 ms on Neon in P0). Fencing the subquery with `offset 0`
#: stops the flattening: the match runs once per row and the `p[N]` references
#: become plain reads of that one row. The expression is derived from `as_date`'s
#: own output rather than restated, so the calendar rule cannot drift between the
#: two; the fence is the only difference, and
#: `tests/test_release_anchor_performance.py` pins their parity over every edge
#: case and every date text the database holds.
def _date_once(value: str) -> str:
    """`as_date(value)` with its shape subquery fenced against planner flattening."""
    expr = as_date(value)
    head, sep, tail = expr.rpartition(" as p) shape)")
    if not sep:
        raise AssertionError(
            "cvdates.as_date no longer ends in its shape subquery;"
            " re-derive the P1a fence in next_release._date_once"
        )
    return head + " as p offset 0) shape)" + tail

#: A row that is not a date is not an anchor (D49). Both date expressions come from
#: `cvdates.as_date` (fenced by `_date_once` above, P1a), so a month-0 or day-0
#: value — GCD's month-precision key date is the common case — is null and the
#: chain moves on instead of turning the page into a 500.
#: `tests/test_next_release*.py` pins the 3816 case that found this.
#:
#: D229: the anchor is read for **many** volumes at once, `= any(...)` and a `group by`,
#: because the Library's gallery draws 125 cards in one response and a query per card
#: would be 125 round trips to say one thing each. The single-volume read below is the
#: same statement with one id in the array, so a card and its volume page cannot
#: disagree about the anchor.
ANCHORS_SQL = """
select volume, max(day) from (
    -- ComicVine's own issues: store date first, cover date second, because the
    -- store date is the day it was actually in shops.
    select i.cv_volume_id as volume, {cv_date} as day
    from cv.issue i
    where i.cv_volume_id = any(%(volumes)s)
    union all
    -- GCD's key date, only for issues ComicVine has no row for: the fallback is
    -- there so a series whose issues were never fetched still has an anchor.
    select cs.cv_volume_id as volume, {gcd_date} as day
    from canonical_issue ci
    join canonical_series cs on cs.id = ci.canonical_series_id
    left join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id
    join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
    where cs.cv_volume_id = any(%(volumes)s)
      and cvi.cv_issue_id is null
) anchors
group by 1
""".format(
    cv_date=_date_once("coalesce(nullif(i.store_date, ''), nullif(i.cover_date, ''))"),
    gcd_date=_date_once("gi.key_date"),
)

OVERRIDE_SQL = """
select next_release from user_series_next_release where canonical_series_id = %s
"""

#: D229: the owner's overrides for a whole shelf in one read, as `{series_id: date}`.
OVERRIDES_SQL = """
select canonical_series_id, next_release
from user_series_next_release
where canonical_series_id = any(%(series)s)
"""


class NextRelease(BaseModel):
    """The effective next-release date and where it came from."""

    #: `dt.date`, aliased: a field named `date` shadows the type inside the body.
    date: dt.date | None
    #: `override`, `estimate`, or `none` when nothing dates the run yet.
    source: Literal["none", "estimate", "override"]

    def as_dict(self) -> dict[str, object]:
        return {
            "date": self.date.isoformat() if self.date else None,
            "source": self.source,
        }


class NextReleaseWrite(BaseModel):
    """`null` clears the override and lets the estimate speak again.

    Declared here rather than in `app.py` because its field is named `date`: in a
    module that also imports `date` from `datetime`, the class body's own name wins
    and the annotation resolves to the field instead of the type.
    """

    date: dt.date | None = None


def roll_forward(start: date, today: date, step_days: int = STEP_DAYS) -> date:
    """`start`, or the first day on its four-week grid at or after `today`.

    Arithmetic rather than a loop: `ceil(gap / step)` steps, so a series that last
    shipped in 1988 costs the same as one that shipped last month.
    """
    if step_days <= 0:
        raise ValueError("step_days must be positive")
    if start >= today:
        return start
    gap = (today - start).days
    steps = -(-gap // step_days)  # ceiling division on positive integers
    return start + timedelta(days=step_days * steps)


def estimate(anchor: date | None, today: date, step_days: int = STEP_DAYS) -> date | None:
    """The derived next release: one step past the anchor, then rolled forward.

    One step past the anchor even when the anchor is recent, because the anchor is
    the issue that already shipped: the next one is a shipping month later.
    """
    if anchor is None:
        return None
    return roll_forward(anchor + timedelta(days=step_days), today, step_days)


def volume_anchors(
    conn: psycopg.Connection, cv_volume_ids: Iterable[int]
) -> dict[int, date]:
    """Each volume's last released day, from local rows only, in one read (D229).

    Only volumes that own a dated row appear; an absent key is "nothing dates this
    run yet", which is the same statement as a missing anchor on the volume page.
    """
    volumes = sorted({volume for volume in cv_volume_ids if volume is not None})
    if not volumes:
        return {}
    with conn.cursor() as cur:
        cur.execute(ANCHORS_SQL, {"volumes": volumes})
        return {int(row[0]): row[1] for row in cur.fetchall() if row[1] is not None}


def volume_anchor(conn: psycopg.Connection, cv_volume_id: int | None) -> date | None:
    """The volume's last released day, from local rows only."""
    if cv_volume_id is None:
        return None
    return volume_anchors(conn, [cv_volume_id]).get(cv_volume_id)


def load_overrides(
    conn: psycopg.Connection, canonical_series_ids: Iterable[int]
) -> dict[int, date]:
    """D229: every override on these series, as `{canonical_series_id: date}`."""
    series = sorted({series_id for series_id in canonical_series_ids})
    if not series:
        return {}
    with conn.cursor() as cur:
        cur.execute(OVERRIDES_SQL, {"series": series})
        return {int(row[0]): row[1] for row in cur.fetchall()}


def load_override(conn: psycopg.Connection, canonical_series_id: int) -> date | None:
    with conn.cursor() as cur:
        cur.execute(OVERRIDE_SQL, (canonical_series_id,))
        row = cur.fetchone()
        return row[0] if row is not None else None


def resolve(
    conn: psycopg.Connection,
    canonical_series_id: int | None,
    cv_volume_id: int | None,
    today: date,
) -> NextRelease:
    """The effective date: the owner's word, else the estimate, else nothing.

    An override wins verbatim — no rolling, no rounding: the owner typed a date
    because he knows something the calendar does not.
    """
    if canonical_series_id is not None:
        override = load_override(conn, canonical_series_id)
        if override is not None:
            return NextRelease(date=override, source="override")
    derived = estimate(volume_anchor(conn, cv_volume_id), today)
    if derived is not None:
        return NextRelease(date=derived, source="estimate")
    return NextRelease(date=None, source="none")


def resolve_many(
    conn: psycopg.Connection,
    heads: Iterable[tuple[int, int | None]],
    today: date,
) -> dict[int, NextRelease]:
    """D229: `resolve` for many `(canonical_series_id, cv_volume_id)` pairs at once.

    Two set-based reads — the overrides, then the anchors — and then the same
    `estimate` per row in Python. Nothing about the rule is restated: the owner's word
    still wins verbatim, the estimate is still one shipping month past the anchor rolled
    onto its four-week grid, and a run nothing dates is still `none`. That is what keeps
    a Library card and the volume page it opens in agreement.

    A volume page reads one row and does not go through here; this exists so the
    gallery's 125 cards do not become 250 statements.
    """
    rows = list(heads)
    overrides = load_overrides(conn, [series_id for series_id, _ in rows])
    anchors = volume_anchors(conn, [volume for _, volume in rows if volume is not None])
    resolved: dict[int, NextRelease] = {}
    for series_id, cv_volume_id in rows:
        override = overrides.get(series_id)
        if override is not None:
            resolved[series_id] = NextRelease(date=override, source="override")
            continue
        derived = estimate(
            anchors.get(cv_volume_id) if cv_volume_id is not None else None, today
        )
        resolved[series_id] = NextRelease(
            date=derived, source="estimate" if derived is not None else "none"
        )
    return resolved


def store_override(
    conn: psycopg.Connection, canonical_series_id: int, next_release: date
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "insert into user_series_next_release (canonical_series_id, next_release) "
            "values (%s, %s) "
            "on conflict (canonical_series_id) do update set "
            "next_release = excluded.next_release, updated_at = now()",
            (canonical_series_id, next_release),
        )


def clear_override(conn: psycopg.Connection, canonical_series_id: int) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "delete from user_series_next_release where canonical_series_id = %s",
            (canonical_series_id,),
        )
