"""D13 pin: a read on a ComicVine-only issue is counted everywhere."""

from __future__ import annotations

import os
from collections.abc import Iterator

import httpx
import psycopg
import pytest

from support import jsdom, token as _token

SECRET = "d13-cv-only-secret"

#: The only CV-only issue with a read mark (measured 2026-11-25).
CV_ISSUE = 64367
CV_ISSUE_NUMBER = "0"
CV_VOLUME = 6312
CV_VOLUME_NAME = "Batman: Dark Victory"
CV_SERIES = 13
CV_READ_ON = "2026-09-27"
CV_MONTH = "2026-09"


SERVER_SECRET = SECRET


@pytest.fixture(scope="module")
def client(server: str) -> Iterator[httpx.Client]:
    with httpx.Client(base_url=server, timeout=120.0) as http:
        response = http.post("/session", json={"secret": SECRET})
        assert response.status_code == 200, response.text
        assert _token(http), "the session response set no token"
        # /health is the one route outside the gate.
        assert httpx.get(f"{server}/health", timeout=5.0).status_code == 200
        assert http.get("/history/months").status_code == 200
        yield http


@pytest.fixture(scope="module", autouse=True)
def untouched(db: psycopg.Connection) -> Iterator[None]:
    """This module reads and counts; it must not write a mark or call ComicVine."""
    before = {"user_issue_read": _count(db, "user_issue_read"), "cv.request_log": _count(db, "cv.request_log")}
    yield
    assert _count(db, "user_issue_read") == before["user_issue_read"], (
        "the test wrote a read mark"
    )
    assert _count(db, "cv.request_log") == before["cv.request_log"], (
        "the test called ComicVine"
    )


def _count(db: psycopg.Connection, table: str) -> int:
    with db.cursor() as cur:
        cur.execute(f"select count(*) from {table}")
        return cur.fetchone()[0]


def _read_marks(db: psycopg.Connection) -> int:
    with db.cursor() as cur:
        cur.execute("select count(*) from user_issue_read")
        return cur.fetchone()[0]


def _linked_read_marks(db: psycopg.Connection) -> int:
    """Read marks whose canonical issue belongs to a series (a gallery row)."""
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from user_issue_read r "
            "join canonical_issue ci on ci.id = r.canonical_issue_id "
            "where ci.canonical_series_id is not null"
        )
        return cur.fetchone()[0]


def _series_counts(db: psycopg.Connection, series_id: int) -> tuple[int, int]:
    """The series' issues and read marks, counted over canonical issues only."""
    with db.cursor() as cur:
        cur.execute(
            "select count(*), count(r.canonical_issue_id) "
            "from canonical_issue ci "
            "left join user_issue_read r on r.canonical_issue_id = ci.id "
            "where ci.canonical_series_id = %s",
            (series_id,),
        )
        return cur.fetchone()


def _history_issue_ids(month: dict) -> set[int]:
    return {
        issue["canonical_issue_id"]
        for group in month["groups"]
        for issue in group["issues"]
    }


def test_the_original_five_stay_cv_only(db: psycopg.Connection) -> None:
    """The premise, so a change in the data cannot silently void the pin."""
    with db.cursor() as cur:
        cur.execute(
            "select ci.id from canonical_issue ci "
            "where not exists ("
            "    select 1 from issue_crosswalk ic "
            "    where ic.cv_issue_id = ci.cv_issue_id and ic.orphaned_at is null"
            ") order by ci.id"
        )
        ids = [row[0] for row in cur.fetchall()]
        # The original five stay CV-only. Issues imported from library.json
        # (ten more as of the 2026-11-25 re-import) join the set until the GCD
        # dump catches up and the matcher links them.
        assert {1, 2, 3, 4, CV_ISSUE} <= set(ids), f"the CV-only set moved: {ids}"

        # ...and they exist because the column cannot be null, which stays true:
        # relaxing it would make "no GCD twin" look like "not linked yet".
        cur.execute(
            "select is_nullable from information_schema.columns "
            "where table_schema = 'public' and table_name = 'issue_crosswalk' "
            "and column_name = 'gcd_issue_id'"
        )
        assert cur.fetchone()[0] == "NO", "issue_crosswalk.gcd_issue_id must stay NOT NULL"


def test_history_counts_every_read_mark_including_the_cv_only_one(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    payload = client.get("/history/months").json()
    total = _read_marks(db)

    # The header's number is the read marks, not the read marks the crosswalk
    # happens to hold. That gap was 793 against 794.
    assert payload["total_issues"] == total
    assert sum(month["issue_count"] for month in payload["months"]) == total

    september = next(month for month in payload["months"] if month["month"] == CV_MONTH)
    assert CV_ISSUE in _history_issue_ids(september)

    group = next(
        group
        for group in september["groups"]
        if group["label"] == CV_VOLUME_NAME
    )
    issue = next(i for i in group["issues"] if i["canonical_issue_id"] == CV_ISSUE)
    # A row without a GCD side still has the number ComicVine gave it.
    assert issue["issue_number"] == CV_ISSUE_NUMBER
    assert issue["read_at"] == CV_READ_ON


def test_the_single_month_route_and_the_csv_list_it(client: httpx.Client) -> None:
    month = client.get(f"/history?month={CV_MONTH}").json()
    assert CV_ISSUE in _history_issue_ids(month)

    csv = client.get("/history/export.csv")
    assert csv.status_code == 200
    lines = csv.text.strip().splitlines()
    assert lines[0] == "month,read_on,series,issue,read_in"
    rows = [line.split(",") for line in lines[1:]]
    # One row per read issue, the CV-only one included.
    assert len(rows) == client.get("/history/months").json()["total_issues"]
    hits = [
        row
        for row in rows
        if row[1] == CV_READ_ON and row[2] == CV_VOLUME_NAME and row[3] == CV_ISSUE_NUMBER
    ]
    assert len(hits) == 1, f"the CV-only read is not in the export: {hits}"


def test_the_gallery_and_the_shelf_list_count_it(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    gallery = client.get("/library/gallery").json()
    issue_count, read_count = _series_counts(db, CV_SERIES)
    card = next(
        volume
        for volume in gallery["volumes"]
        if volume["canonical_series_id"] == CV_SERIES
    )
    # The card said 13 of 13 while one issue of the volume was read and uncounted.
    assert (card["issue_count"], card["read_count"]) == (issue_count, read_count)
    assert card["read_count"] > 0
    assert gallery["total_read"] == _linked_read_marks(db)

    shelf = client.get("/library").json()
    row = next(
        issue for issue in shelf["issues"] if issue["canonical_issue_id"] == CV_ISSUE
    )
    assert row["read"] is True
    assert row["read_at"] == CV_READ_ON
    assert row["issue_number"] == CV_ISSUE_NUMBER
    assert row["series_name"] == CV_VOLUME_NAME
    assert len(shelf["issues"]) == _count(db, "canonical_issue")


def test_the_volume_and_issue_pages_show_its_read_state(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    volume = client.get(f"/volumes/{CV_VOLUME}").json()
    row = next(
        issue for issue in volume["issues"] if issue["cv_issue_id"] == 106658
    )
    # shelf was false here too: the page matched the canonical issue through the
    # crosswalk, which cannot hold a CV-only issue.
    assert row["canonical_issue_id"] == CV_ISSUE
    assert row["shelf"] is True
    assert row["read"] is True

    issue = client.get(f"/issues/{CV_ISSUE}/detail").json()
    assert issue["on_shelf"] is True
    assert issue["issue_number"] == CV_ISSUE_NUMBER
    assert issue["read_at"] == CV_READ_ON


def test_the_page_shows_it_end_to_end(client: httpx.Client) -> None:
    """The real HistoryView, in jsdom, against this server: #0 under 09 2026."""
    token = _token(client)
    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": token,
            "LONGBOX_TEST_CV_MONTH": CV_MONTH,
            "LONGBOX_TEST_CV_LABEL": CV_VOLUME_NAME,
            "LONGBOX_TEST_CV_ISSUE": CV_ISSUE_NUMBER,
            "LONGBOX_TEST_CV_READ_ON": CV_READ_ON,
        }
    )
    result = jsdom("src/cv_only_reads.test.tsx", env=env, timeout=600)
    assert result.returncode == 0, result.stdout + result.stderr
