"""D15 done-check: the next release is derived, overrulable and advanced from the page."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import date, timedelta

import httpx
import psycopg
import pytest
from longbox.api.cvdates import as_date
from longbox.api.next_release import STEP_DAYS, estimate, roll_forward

from tests.user_state import restoring

from support import jsdom, token as _token

SECRET = "d15-next-release-secret"

#: Detective Comics, still running, last shipped 2016-05-04 — old enough that the
#: estimate has to roll, which is the rule this milestone is about.
ONGOING_SERIES, ONGOING_VOLUME, ONGOING_NAME = 41, 42594, "Detective Comics"
ONGOING_ANCHOR = date(2016, 5, 4)
#: JLA Secret Files, finished in 2000: the page must not promise a date for it.
DONE_SERIES, DONE_VOLUME, DONE_ANCHOR = 12, 6166, date(2000, 12, 1)
UNKNOWN_SERIES = 999_999_999
#: D49: Superman (2006). Its series carries GCD month-precision key dates behind the
#: three ComicVine issues it does have, and `::date` on one of those turned the page
#: into a 500 — the case this milestone repairs.
BROKEN_VOLUME = 3816

#: The one user table this file writes.
TOUCHED = ("user_series_next_release",)


SERVER_SECRET = SECRET


def override_row(db: psycopg.Connection, series_id: int) -> date | None:
    with db.cursor() as cur:
        cur.execute(
            "select next_release from user_series_next_release "
            "where canonical_series_id = %s",
            (series_id,),
        )
        row = cur.fetchone()
        return row[0] if row is not None else None


def request_log_count(db: psycopg.Connection) -> int:
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return cur.fetchone()[0]


def clear_override(db: psycopg.Connection, series_id: int) -> None:
    """No override on this series for the run. Committed: the server is elsewhere."""
    with db.cursor() as cur:
        cur.execute(
            "delete from user_series_next_release where canonical_series_id = %s",
            (series_id,),
        )
    db.commit()


@pytest.fixture(scope="module", autouse=True)
def restored(db: psycopg.Connection) -> Iterator[None]:
    """This series' row, put back exactly as found — and no other row addressed."""
    with restoring(db, TOUCHED) as touched:
        touched.add("user_series_next_release", ONGOING_SERIES)
        with db.cursor() as cur:
            cur.execute("select count(*) from user_issue_read")
            before_reads = cur.fetchone()[0]
        clear_override(db, ONGOING_SERIES)
        yield
        with db.cursor() as cur:
            cur.execute("select count(*) from user_issue_read")
            assert cur.fetchone()[0] == before_reads, "the test wrote a read mark"


def test_the_anchor_is_the_books_own_last_date(db: psycopg.Connection) -> None:
    """The premise, pinned: a re-fetch that moved the run fails here, not later."""
    with db.cursor() as cur:
        cur.execute(
            "select max(substring(coalesce(nullif(i.store_date, ''), "
            "  nullif(i.cover_date, '')) from '^[0-9]{4}-[0-9]{2}-[0-9]{2}')::date) "
            "from cv.issue i where i.cv_volume_id = %s",
            (ONGOING_VOLUME,),
        )
        assert cur.fetchone()[0] == ONGOING_ANCHOR


def test_the_estimate_is_derived_and_rolled_forward(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    log_before = request_log_count(db)
    header = client.get(f"/volumes/{ONGOING_VOLUME}/page").json()["header"]

    expected = estimate(ONGOING_ANCHOR, date.today())
    assert expected is not None
    assert header["ongoing"] is True
    assert header["next_release"] == {
        "date": expected.isoformat(),
        "source": "estimate",
    }
    # Today or later, on the anchor's four-week grid — the rule, restated.
    assert expected >= date.today()
    assert (expected - ONGOING_ANCHOR).days % STEP_DAYS == 0
    assert expected - timedelta(days=STEP_DAYS) < date.today()

    # Nothing was stored to make that number true.
    assert override_row(db, ONGOING_SERIES) is None
    assert request_log_count(db) == log_before


def test_an_override_wins_verbatim(client: httpx.Client, db: psycopg.Connection) -> None:
    clear_override(db, ONGOING_SERIES)
    chosen = "2027-03-05"
    state = client.put(
        f"/series/{ONGOING_SERIES}/next-release", json={"date": chosen}
    ).json()
    assert state == {"date": chosen, "source": "override"}
    assert override_row(db, ONGOING_SERIES) == date(2027, 3, 5)

    header = client.get(f"/volumes/{ONGOING_VOLUME}/page").json()["header"]
    # Verbatim: the estimate would be a different date, and no maths runs on this one.
    assert header["next_release"] == {"date": chosen, "source": "override"}
    assert header["next_release"]["date"] != estimate(
        ONGOING_ANCHOR, date.today()
    ).isoformat()


def test_advance_writes_the_rolled_forward_date(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    today = date.today()
    # An override from the past is rolled to the first grid day at or after today.
    client.put(f"/series/{ONGOING_SERIES}/next-release", json={"date": "2020-01-01"})
    state = client.post(f"/series/{ONGOING_SERIES}/next-release/advance").json()
    rolled = roll_forward(date(2020, 1, 1), today)
    assert state == {"date": rolled.isoformat(), "source": "override"}
    assert override_row(db, ONGOING_SERIES) == rolled

    # With no override, advance keeps what the page already showed.
    client.put(f"/series/{ONGOING_SERIES}/next-release", json={"date": None})
    assert override_row(db, ONGOING_SERIES) is None
    state = client.post(f"/series/{ONGOING_SERIES}/next-release/advance").json()
    assert state["source"] == "override"
    assert override_row(db, ONGOING_SERIES) == estimate(ONGOING_ANCHOR, today)


def test_clearing_returns_to_the_estimate(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    client.put(f"/series/{ONGOING_SERIES}/next-release", json={"date": "2027-01-15"})
    assert override_row(db, ONGOING_SERIES) is not None

    state = client.put(
        f"/series/{ONGOING_SERIES}/next-release", json={"date": None}
    ).json()
    assert state["source"] == "estimate"
    assert override_row(db, ONGOING_SERIES) is None
    header = client.get(f"/volumes/{ONGOING_VOLUME}/page").json()["header"]
    assert header["next_release"]["source"] == "estimate"


def test_the_routes_are_gated_and_know_their_series(
    server: str, client: httpx.Client
) -> None:
    # M27: no session, no write.
    assert (
        httpx.put(
            f"{server}/series/{ONGOING_SERIES}/next-release",
            json={"date": "2027-01-15"},
            timeout=30.0,
        ).status_code
        == 401
    )
    assert (
        httpx.post(
            f"{server}/series/{ONGOING_SERIES}/next-release/advance", timeout=30.0
        ).status_code
        == 401
    )
    # ...and the cookie is what the page sends.
    assert (
        client.put(
            f"/series/{UNKNOWN_SERIES}/next-release", json={"date": "2027-01-15"}
        ).status_code
        == 404
    )
    assert (
        client.post(f"/series/{UNKNOWN_SERIES}/next-release/advance").status_code
        == 404
    )
    assert (
        client.put(
            f"/series/{ONGOING_SERIES}/next-release", json={"date": "not a date"}
        ).status_code
        == 422
    )


def test_a_finished_run_still_answers_but_says_nothing(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The API computes; the page decides. A finished run carries the flag that hides it."""
    with db.cursor() as cur:
        cur.execute(
            "select max(substring(coalesce(nullif(i.store_date, ''), "
            "  nullif(i.cover_date, '')) from '^[0-9]{4}-[0-9]{2}-[0-9]{2}')::date) "
            "from cv.issue i where i.cv_volume_id = %s",
            (DONE_VOLUME,),
        )
        assert cur.fetchone()[0] == DONE_ANCHOR
    header = client.get(f"/volumes/{DONE_VOLUME}/page").json()["header"]
    assert header["ongoing"] is False
    # What the API says is an estimate of a run that has stopped; the page hides it,
    # which is the next test's assertion.
    assert header["next_release"]["source"] in {"estimate", "none"}


def test_the_page_shows_advances_and_clears_the_date(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The real VolumeView in jsdom, against this server."""
    clear_override(db, ONGOING_SERIES)
    today = date.today()
    expected = estimate(ONGOING_ANCHOR, today)
    assert expected is not None
    advance_target = expected.isoformat()

    log_before = request_log_count(db)
    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_SERIES": str(ONGOING_SERIES),
            "LONGBOX_TEST_VOLUME": str(ONGOING_VOLUME),
            "LONGBOX_TEST_ESTIMATE": expected.isoformat(),
            "LONGBOX_TEST_ADVANCE": advance_target,
            "LONGBOX_TEST_DONE_VOLUME": str(DONE_VOLUME),
            "LONGBOX_TEST_DONE_NAME": "JLA Secret Files",
        }
    )
    result = jsdom("src/next_release.test.tsx", env=env, timeout=600)
    assert result.returncode == 0, result.stdout + result.stderr
    # Reading a page spends nothing, and neither does writing a date.
    assert request_log_count(db) == log_before


# --- D49 and D54: a date is a date, or the month it names ------------------------
#
# GCD writes its key date at month precision — "1993-08-00", 731,264 rows of the issue
# index — and 30 of its full days do not exist at all ("1993-02-30"). `::date` raised
# on either, which made /volumes/3816 a 500 for the sake of a line that only wanted to
# say when the next issue lands. D49 made every unreadable value null; D54 (the owner's
# ruling) keeps the month a day-0 value names and reads it as the 1st, because the only
# thing that day does is anchor an estimate. An impossible day is still nothing, and a
# month 0 still names no month. These tests pin the rule, the volume that found it, and
# poisoned store dates: the column the milestones name.


def as_real_date(value: str | None) -> date | None:
    """The date a value means, decided by Python rather than by the module.

    Day 0 means the 1st (D54); anything a calendar does not have is None.
    """
    if not value or len(value) < 10:
        return None
    head = value[:10]
    if head[4] != "-" or head[7] != "-":
        return None
    year, month, day = head[:4], head[5:7], head[8:10]
    if not (year.isdigit() and month.isdigit() and day.isdigit()):
        return None
    if year == "0000":
        return None
    try:
        if day == "00":
            return date(int(year), int(month), 1)
        return date(int(year), int(month), int(day))
    except ValueError:
        return None


def anchor_of(db: psycopg.Connection, volume: int) -> date | None:
    """The anchor, stated here: the latest real store/cover/key date of the volume."""
    days: list[str | None] = []
    with db.cursor() as cur:
        cur.execute(
            "select coalesce(nullif(i.store_date, ''), nullif(i.cover_date, ''))"
            " from cv.issue i where i.cv_volume_id = %s",
            (volume,),
        )
        days += [row[0] for row in cur.fetchall()]
        cur.execute(
            "select gi.key_date from canonical_series cs"
            " join canonical_issue ci on ci.canonical_series_id = cs.id"
            " left join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id"
            " join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id"
            " where cs.cv_volume_id = %s and cvi.cv_issue_id is null",
            (volume,),
        )
        days += [row[0] for row in cur.fetchall()]
    real = [as_real_date(day) for day in days]
    return max(day for day in real if day is not None) if any(real) else None


@pytest.fixture(scope="module")
def cv_issue_rows(db: psycopg.Connection) -> Iterator[object]:
    """`cv.issue` by key: the poison in the third test is put back exactly (D42)."""
    with restoring(db, ["cv.issue"]) as touched:
        yield touched


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1993-08-15", date(1993, 8, 15)),
        ("2024-02-29", date(2024, 2, 29)),
        # D54: month precision reads as the 1st. This is what eight tenths of GCD's
        # key dates look like, and dropping them cost every series its anchor.
        ("1993-08-00", date(1993, 8, 1)),
        ("1993-02-00", date(1993, 2, 1)),
        ("2024-02-00", date(2024, 2, 1)),
        # The month is what the source said; the day is the one it did not.
        ("1993-12-00T00:00:00", date(1993, 12, 1)),
    ],
)
def test_a_month_precision_date_reads_as_the_first(
    db: psycopg.Connection, value: str, expected: date
) -> None:
    """Day 0 names a month, and the month is the anchor's own signal."""
    with db.cursor() as cur:
        cur.execute("select " + as_date("%s"), (value,))
        assert cur.fetchone()[0] == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        # A month nobody numbered, and a month that does not exist. There is no 1st.
        ("1993-00-15", None),
        ("1993-00-00", None),
        ("1993-13-01", None),
        ("1993-13-00", None),
        # A day that does not exist in its month — the 30 rows a strict shape misses.
        ("1993-02-30", None),
        ("2023-02-29", None),
        ("1993-04-31", None),
        # The calendar has no year zero.
        ("0000-01-01", None),
        ("0000-00-00", None),
        # Nothing date-shaped at all.
        ("", None),
        ("not a date", None),
        ("1993-8-5", None),
        ("1993-08", None),
    ],
)
def test_a_date_that_is_not_a_date_reads_as_nothing(
    db: psycopg.Connection, value: str, expected: date | None
) -> None:
    """The rule behind the anchor: match the shape, then check the month and day."""
    with db.cursor() as cur:
        cur.execute("select " + as_date("%s"), (value,))
        assert cur.fetchone()[0] == expected


def test_volume_3816_answers_from_the_dates_it_has(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The reported case: Superman (2006) answers, anchored on its own store dates."""
    log_before = request_log_count(db)
    # The premise, so a shift in the data fails here instead of removing the case:
    # month-precision GCD dates sit behind this series, and its own ComicVine issues
    # carry real dates that the anchor can use instead.
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from canonical_series cs"
            " join canonical_issue ci on ci.canonical_series_id = cs.id"
            " join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id"
            " left join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id"
            " where cs.cv_volume_id = %s and cvi.cv_issue_id is null"
            "   and gi.key_date ~ '-00$'",
            (BROKEN_VOLUME,),
        )
        assert cur.fetchone()[0] > 0, "this volume no longer carries a month-0 date"
    anchor = anchor_of(db, BROKEN_VOLUME)
    assert anchor is not None, "the volume has no real date left to anchor on"

    response = client.get(f"/volumes/{BROKEN_VOLUME}/page")
    assert response.status_code == 200, response.text
    expected = estimate(anchor, date.today())
    assert expected is not None
    assert response.json()["header"]["next_release"] == {
        "date": expected.isoformat(),
        "source": "estimate",
    }

    # The note's own query reads the same column, and answers: `type` is derived from
    # that last release, so a 500 there would show up here too.
    exported = client.get(f"/volumes/{BROKEN_VOLUME}/export")
    assert exported.status_code == 200, exported.text
    assert exported.json()["fields"]["type"] == "completed"
    assert request_log_count(db) == log_before

def poisonable_volume(db: psycopg.Connection, *, gcd_free: bool) -> tuple[int, list]:
    """A small, dated, on-a-series volume and the rows that date it."""
    gcd_clause = (
        "   and not exists ("
        "       select 1 from canonical_series gs"
        "         join canonical_issue gci on gci.canonical_series_id = gs.id"
        "         left join cv.issue gcvi on gcvi.cv_issue_id = gci.cv_issue_id"
        "         join gcd.gcd_issue ggi on ggi.id = gci.gcd_issue_id"
        "        where gs.cv_volume_id = i.cv_volume_id"
        "          and gcvi.cv_issue_id is null"
        "          and ggi.key_date ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}'"
        "   )"
        if gcd_free
        else ""
    )
    with db.cursor() as cur:
        cur.execute(
            "select i.cv_volume_id"
            " from cv.issue i"
            " where coalesce(nullif(i.store_date, ''), nullif(i.cover_date, ''))"
            "       ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}'"
            "   and exists (select 1 from canonical_series cs"
            "                where cs.cv_volume_id = i.cv_volume_id)"
            + gcd_clause
            + " group by i.cv_volume_id"
            " having count(*) between 1 and 3"
            " order by i.cv_volume_id"
            " limit 1"
        )
        row = cur.fetchone()
        assert row is not None, "no small volume dates itself with ComicVine rows alone"
        volume = int(row[0])
        cur.execute(
            "select i.cv_issue_id, i.store_date, i.cover_date from cv.issue i"
            " where i.cv_volume_id = %s"
            "   and coalesce(nullif(i.store_date, ''), nullif(i.cover_date, ''))"
            "       ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}'",
            (volume,),
        )
        return volume, cur.fetchall()


def poison(
    db: psycopg.Connection, touched, originals: list, value: str
) -> None:
    """Replace every dated row of the volume with `value`, naming each row it writes."""
    for cv_issue_id, _store, _cover in originals:
        touched.add("cv.issue", cv_issue_id)
        with db.cursor() as cur:
            cur.execute(
                "update cv.issue set store_date = %s, cover_date = %s"
                " where cv_issue_id = %s",
                (value, value, cv_issue_id),
            )
    db.commit()


def unpoison(
    db: psycopg.Connection, originals: list
) -> None:
    """Put back exactly what each row held (D42)."""
    for cv_issue_id, store, cover in originals:
        with db.cursor() as cur:
            cur.execute(
                "update cv.issue set store_date = %s, cover_date = %s"
                " where cv_issue_id = %s",
                (store, cover, cv_issue_id),
            )
    db.commit()


def test_a_month_zero_store_date_is_no_anchor_and_no_500(
    client: httpx.Client, db: psycopg.Connection, cv_issue_rows
) -> None:
    """A store date of "1993-00-15" names no month, so it anchors nothing (D49)."""
    volume, originals = poisonable_volume(db, gcd_free=True)
    assert anchor_of(db, volume) is not None
    try:
        poison(db, cv_issue_rows, originals, "1993-00-15")
        assert anchor_of(db, volume) is None, "a month-0 date still anchored the volume"

        response = client.get(f"/volumes/{volume}/page")
        assert response.status_code == 200, response.text
        assert response.json()["header"]["next_release"] == {
            "date": None,
            "source": "none",
        }
    finally:
        unpoison(db, originals)
    assert anchor_of(db, volume) is not None, "the poison was not put back"


def test_a_month_precision_store_date_anchors_the_first_of_that_month(
    client: httpx.Client, db: psycopg.Connection, cv_issue_rows
) -> None:
    """D54, the owner's ruling: "1993-08-00" anchors an estimate on 1993-08-01."""
    volume, originals = poisonable_volume(db, gcd_free=True)
    assert anchor_of(db, volume) is not None
    try:
        poison(db, cv_issue_rows, originals, "1993-08-00")
        # The rule, read by this file's own helper: the 1st of the month the source
        # named. Under D49 this was None, and the page answered "no next release".
        assert anchor_of(db, volume) == date(1993, 8, 1)

        response = client.get(f"/volumes/{volume}/page")
        assert response.status_code == 200, response.text
        expected = estimate(date(1993, 8, 1), date.today())
        assert expected is not None
        assert response.json()["header"]["next_release"] == {
            "date": expected.isoformat(),
            "source": "estimate",
        }
    finally:
        unpoison(db, originals)
    assert anchor_of(db, volume) is not None, "the poison was not put back"
