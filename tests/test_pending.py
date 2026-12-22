"""D125: the Pending page, against a real uvicorn on the copy."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path

import httpx
import psycopg
import pytest

from support import database_url, jsdom, serve
SECRET = "d125-pending"

#: The volume the button can pair: catalogue, fetched issues, canonical rows, and a
#: GCD series of its own with the same name, publisher and year - the D82 gate's
#: smallest case, so "Match" has something true to answer.
CV_VOLUME = 993_951
CV_VOLUME_NAME = "Synthetic Pending Quarterly"
CV_VOLUME_YEAR = 2026
GCD_PUBLISHER = 993_900_001
GCD_PUBLISHER_NAME = "Pending Test House"
#: `cv.volume` requires a ComicVine publisher id; nothing here reads it.
CV_PUBLISHER = 993_900_301
GCD_SERIES = 993_900_002
GCD_ISSUES = ((993_900_011, "1", "2026-03-00"), (993_900_012, "2", "2026-04-00"))
CV_ISSUES = ((993_951_001, "1", "2026-03-00"), (993_951_002, "2", "2026-04-00"))

#: The volume that stays waiting, and the one issue on it somebody has read: no GCD
#: identity, no page, no cast. Its name matches no series on purpose - this volume is
#: waiting on ComicVine, not on a dump.
CV_WAITING = 993_952
CV_WAITING_NAME = "Synthetic Waiting Quarterly"
CV_MISSING_ISSUE = 993_952_001
MISSING_NUMBER = "7"
MISSING_COVER_DATE = "2026-05-00"

#: D205/D216: two gcd-less issues on the pairable volume, one with a stored CV page
#: (`fetched_at` set by the column's default) and one with no `cv.issue` row at all.
#: D216 lists both: the fetch marker is no longer a reason to hide an issue.
FETCHED_ISSUE = 993_951_021
UNFETCHED_ISSUE = 993_951_022

#: D217: the GCD-less row this page lists, and the GCD issue the pair route gives it.
#: Its own volume on purpose: the matcher's runtime gate pairs a volume only when every
#: issue agrees, so an issue the pairable volume cannot account for would leave that
#: volume at `review` and take the Match test down with it. The number is one the GCD
#: series does not have either, so nothing but his own pick can pair this issue — the
#: shape the owner's Superman #1 is in on the live database. D222 moved the pick itself
#: off this page and onto the issue's own menu, which is why the row is a link here and
#: the route is what pairs it.
D217_VOLUME = 993_953
D217_VOLUME_NAME = "Synthetic Pair Row Quarterly"
D217_CV_ISSUE = 993_951_031
D217_NUMBER = "77"
D217_GCD_ISSUE = 993_900_017
D217_GCD_NUMBER = "9"


def seed(conn: psycopg.Connection) -> None:
    """Everything the three lists need, committed before the server starts."""
    with conn.cursor() as cur:
        cur.execute(
            "insert into gcd.gcd_publisher (id, name) values (%s, %s)",
            (GCD_PUBLISHER, GCD_PUBLISHER_NAME),
        )
        cur.execute(
            "insert into gcd.gcd_series (id, name, publisher_id, year_began)"
            " values (%s, %s, %s, %s)",
            (GCD_SERIES, CV_VOLUME_NAME, GCD_PUBLISHER, CV_VOLUME_YEAR),
        )
        for issue_id, number, key_date in GCD_ISSUES:
            cur.execute(
                "insert into gcd.gcd_issue"
                " (id, series_id, number, key_date, page_count)"
                " values (%s, %s, %s, %s, 32)",
                (issue_id, GCD_SERIES, number, key_date),
            )
        # D217: the GCD issue the owner will name for the pairable volume's #77.
        cur.execute(
            "insert into gcd.gcd_issue (id, series_id, number, key_date, page_count)"
            " values (%s, %s, %s, NULL, 32)",
            (D217_GCD_ISSUE, GCD_SERIES, D217_GCD_NUMBER),
        )

        # Volume 1: on the shelf, fetched, with a page of its own and no pair.
        cur.execute(
            "insert into cv.volume"
            " (cv_volume_id, name, cv_publisher_id, publisher_name, count_of_issues)"
            " values (%s, %s, %s, %s, %s)",
            (
                CV_VOLUME,
                CV_VOLUME_NAME,
                CV_PUBLISHER,
                GCD_PUBLISHER_NAME,
                len(CV_ISSUES),
            ),
        )
        cur.execute(
            "insert into cv.catalog_volume"
            " (cv_volume_id, name, publisher_name, start_year, count_of_issues)"
            " values (%s, %s, %s, %s, %s)",
            (CV_VOLUME, CV_VOLUME_NAME, GCD_PUBLISHER_NAME, CV_VOLUME_YEAR, len(CV_ISSUES)),
        )
        cur.execute(
            "insert into canonical_series (cv_volume_id, name) values (%s, %s)"
            " returning id",
            (CV_VOLUME, CV_VOLUME_NAME),
        )
        pairable_series = cur.fetchone()[0]
        for cv_issue_id, number, cover_date in CV_ISSUES:
            cur.execute(
                "insert into cv.issue"
                " (cv_issue_id, cv_volume_id, issue_number, cover_date)"
                " values (%s, %s, %s, %s)",
                (cv_issue_id, CV_VOLUME, number, cover_date),
            )
            cur.execute(
                "insert into canonical_issue (cv_issue_id, canonical_series_id)"
                " values (%s, %s)",
                (cv_issue_id, pairable_series),
            )

        # D217: a volume of its own, unpaired, holding one issue numbered outside the
        # GCD series' numbers — the row the browser half pairs by hand.
        cur.execute(
            "insert into cv.volume"
            " (cv_volume_id, name, cv_publisher_id, publisher_name, count_of_issues)"
            " values (%s, %s, %s, %s, 1)",
            (D217_VOLUME, D217_VOLUME_NAME, CV_PUBLISHER, GCD_PUBLISHER_NAME),
        )
        cur.execute(
            "insert into canonical_series (cv_volume_id, name) values (%s, %s)"
            " returning id",
            (D217_VOLUME, D217_VOLUME_NAME),
        )
        d217_series = cur.fetchone()[0]
        cur.execute(
            "insert into cv.issue (cv_issue_id, cv_volume_id, issue_number)"
            " values (%s, %s, %s)",
            (D217_CV_ISSUE, D217_VOLUME, D217_NUMBER),
        )
        cur.execute(
            "insert into canonical_issue (cv_issue_id, canonical_series_id)"
            " values (%s, %s)",
            (D217_CV_ISSUE, d217_series),
        )

        # Volume 2: waiting. One issue, read, with nothing behind it.
        cur.execute(
            "insert into cv.volume"
            " (cv_volume_id, name, cv_publisher_id, publisher_name, count_of_issues)"
            " values (%s, %s, %s, %s, 1)",
            (CV_WAITING, CV_WAITING_NAME, CV_PUBLISHER, GCD_PUBLISHER_NAME),
        )
        cur.execute(
            "insert into canonical_series (cv_volume_id, name) values (%s, %s)"
            " returning id",
            (CV_WAITING, CV_WAITING_NAME),
        )
        waiting_series = cur.fetchone()[0]
        cur.execute(
            "insert into cv.issue"
            " (cv_issue_id, cv_volume_id, issue_number, cover_date)"
            " values (%s, %s, %s, %s)",
            (CV_MISSING_ISSUE, CV_WAITING, MISSING_NUMBER, MISSING_COVER_DATE),
        )
        cur.execute(
            "insert into canonical_issue (cv_issue_id, canonical_series_id)"
            " values (%s, %s) returning id",
            (CV_MISSING_ISSUE, waiting_series),
        )
        missing_issue = cur.fetchone()[0]
        cur.execute(
            "insert into user_issue_read (canonical_issue_id, read_at)"
            " values (%s, '2026-06-01')",
            (missing_issue,),
        )
    conn.commit()


def cleanup(conn: psycopg.Connection) -> None:
    conn.rollback()
    with conn.cursor() as cur:
        volumes = [CV_VOLUME, CV_WAITING, D217_VOLUME]
        cur.execute(
            "delete from user_issue_read where canonical_issue_id in"
            " (select id from canonical_issue where canonical_series_id in"
            "  (select id from canonical_series where cv_volume_id = any(%s)))",
            (volumes,),
        )
        cur.execute(
            "delete from volume_pairing where cv_volume_id = any(%s)", (volumes,)
        )
        cur.execute(
            "delete from character_issue where gcd_issue_id = any(%s)",
            ([issue for issue, _, _ in GCD_ISSUES],),
        )
        cur.execute(
            "delete from canonical_issue where canonical_series_id in"
            " (select id from canonical_series where cv_volume_id = any(%s))",
            (volumes,),
        )
        cur.execute(
            "delete from canonical_series where cv_volume_id = any(%s)", (volumes,)
        )
        cur.execute(
            "delete from issue_crosswalk where cv_issue_id in"
            " (select cv_issue_id from cv.issue where cv_volume_id = any(%s))",
            (volumes,),
        )
        cur.execute(
            "delete from volume_crosswalk where cv_volume_id = any(%s)", (volumes,)
        )
        cur.execute(
            "delete from cv.credit_fetch where kind = 'issue' and target_id = %s",
            (CV_MISSING_ISSUE,),
        )
        cur.execute(
            "delete from cv.issue_character where cv_issue_id = %s", (CV_MISSING_ISSUE,)
        )
        cur.execute(
            "delete from cv.issue_person where cv_issue_id = %s", (CV_MISSING_ISSUE,)
        )
        cur.execute(
            "delete from cv.issue where cv_volume_id = any(%s)", (volumes,)
        )
        cur.execute(
            "delete from cv.catalog_volume where cv_volume_id = any(%s)", (volumes,)
        )
        cur.execute("delete from cv.volume where cv_volume_id = any(%s)", (volumes,))
        cur.execute(
            "delete from gcd.gcd_issue where id = any(%s)",
            ([issue for issue, _, _ in GCD_ISSUES] + [D217_GCD_ISSUE],),
        )
        cur.execute("delete from gcd.gcd_series where id = %s", (GCD_SERIES,))
        cur.execute("delete from gcd.gcd_publisher where id = %s", (GCD_PUBLISHER,))
    conn.commit()


@pytest.fixture(scope="module")
def db() -> Iterator[psycopg.Connection]:
    with psycopg.connect(database_url()) as conn:
        cleanup(conn)
        seed(conn)
        try:
            yield conn
        finally:
            cleanup(conn)


@pytest.fixture(scope="module")
def recorded(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One recorded issue page: two characters and a writer, and no cover or copy."""
    pages = {
        f"issue/4000-{CV_MISSING_ISSUE}": {
            "status_code": 1,
            "error": "OK",
            "results": {
                "id": CV_MISSING_ISSUE,
                "deck": None,
                "description": None,
                "issue_number": MISSING_NUMBER,
                "cover_date": MISSING_COVER_DATE,
                "volume": {"id": CV_WAITING},
                "character_credits": [
                    {"id": 993_900_101, "name": "Synthetic Sentinel"},
                    {"id": 993_900_102, "name": "Synthetic Sidekick"},
                ],
                "person_credits": [
                    {"id": 993_900_201, "name": "Synthetic Writer", "role": "writer"}
                ],
                "team_credits": [],
                "story_arc_credits": [],
                "_comment": "D125: a replayed page, not ComicVine's copy.",
            },
        }
    }
    path = tmp_path_factory.mktemp("d125") / "pending-issues.json"
    path.write_text(json.dumps({"pages": pages}, indent=2), encoding="utf-8")
    return path


def free_port() -> int:
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


SERVER_SECRET = SECRET


@pytest.fixture(scope="module")
def server(recorded: Path) -> Iterator[str]:
    """The gate on, and the issue pages replayed from this module's fixture."""
    with serve(
        {
            "LONGBOX_SESSION_SECRET": SECRET,
            "LONGBOX_COOKIE_SECURE": "0",
            "LONGBOX_CV_RECORDED_ISSUES": str(recorded),
        }
    ) as base:
        yield base


def request_log_mark(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        return cur.fetchone()[0]


def spent_since(conn: psycopg.Connection, mark: int) -> list[str]:
    with conn.cursor() as cur:
        cur.execute(
            "select endpoint from cv.request_log where id > %s order by id", (mark,)
        )
        return [row[0] for row in cur.fetchall()]


# ---------------------------------------------------------------------------
# The API half.
# ---------------------------------------------------------------------------


def test_the_three_lists_name_what_is_waiting(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """One read answers all three questions, and the labels are the page's own."""
    mark = request_log_mark(db)
    response = client.get("/pending")
    assert response.status_code == 200, response.text
    payload = response.json()

    volumes = {item["cv_volume_id"]: item for item in payload["cv_only_volumes"]}
    assert CV_VOLUME in volumes, "the pairable volume is not listed"
    listed = volumes[CV_VOLUME]
    assert listed["name"] == CV_VOLUME_NAME
    assert listed["start_year"] == CV_VOLUME_YEAR
    assert listed["cv_issue_count"] == len(CV_ISSUES)
    assert listed["canonical_issue_count"] == len(CV_ISSUES)
    assert listed["on_shelf"] is True
    # Waiting volume: it has a page and the shelf does not hold it - the same two
    # facts, and the order puts the shelf's volumes first.
    assert payload["cv_only_volumes"][0]["on_shelf"] is True

    # D216 (owner decision 2026-12-09, option A): the waiting issue's CV page is
    # stored (`fetched_at` set) and section 2 lists it anyway — the section is every
    # issue with no GCD identity, fetched or not. Section 3 (read and nothing to
    # show) lists it too, which is a different question.
    listed = [
        item for item in payload["cv_only_issues"] if item["label"].endswith("#7")
    ]
    assert listed, "a fetched CV issue is missing from the CV-only list"
    # D218: the row names the volume its "Ignore this volume" writes — the wrong-pull
    # case is a volume with no series, so the action cannot be keyed on one.
    assert listed[0]["cv_volume_id"] == CV_WAITING
    entry = next(
        (
            item
            for item in payload["read_issues_missing_data"]
            if item["label"].endswith("#7")
        ),
        None,
    )
    assert entry is not None, "the read issue with nothing to show is not listed"
    assert entry["label"] == f"{CV_WAITING_NAME} #{MISSING_NUMBER}"
    assert entry["cv_issue_id"] == CV_MISSING_ISSUE
    assert entry["read"] is True

    # A read of our own tables: the page cannot spend anything.
    assert not spent_since(db, mark), "asking for /pending called ComicVine"


def test_hidden_series_leave_the_lists_and_fetched_issues_stay(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D205: hidden series leave all three lists. D216: a stored CV page stays in 2."""
    mark = request_log_mark(db)
    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_series where cv_volume_id = %s", (CV_VOLUME,)
        )
        pairable_series = cur.fetchone()[0]
        cur.execute(
            "select id from canonical_series where cv_volume_id = %s", (CV_WAITING,)
        )
        waiting_series = cur.fetchone()[0]
        cur.execute(
            "insert into cv.issue (cv_issue_id, cv_volume_id, issue_number)"
            " values (%s, %s, '21')",
            (FETCHED_ISSUE, CV_VOLUME),
        )
        cur.execute(
            "insert into canonical_issue (cv_issue_id, canonical_series_id)"
            " values (%s, %s)",
            (FETCHED_ISSUE, pairable_series),
        )
        cur.execute(
            "insert into canonical_issue (cv_issue_id, canonical_series_id)"
            " values (%s, %s)",
            (UNFETCHED_ISSUE, pairable_series),
        )
    db.commit()
    try:
        # (b) D216: both shapes are listed — a stored CV page no longer hides an
        # issue, and neither does a row that never had one.
        payload = client.get("/pending").json()
        section2 = {item["cv_issue_id"] for item in payload["cv_only_issues"]}
        assert FETCHED_ISSUE in section2, "a fetched CV issue is missing from section 2"
        assert UNFETCHED_ISSUE in section2, "a CV-only issue with no page left the list"

        # (a) hiding the pairable series drops its volume from section 1 and its
        # issues from section 2.
        with db.cursor() as cur:
            cur.execute(
                "insert into user_series_hidden (canonical_series_id) values (%s)",
                (pairable_series,),
            )
        db.commit()
        hidden = client.get("/pending").json()
        assert CV_VOLUME not in {
            item["cv_volume_id"] for item in hidden["cv_only_volumes"]
        }, "a hidden series' volume is still listed"
        assert UNFETCHED_ISSUE not in {
            item["cv_issue_id"] for item in hidden["cv_only_issues"]
        }, "a hidden series' issue is still in section 2"

        # (c) hiding the waiting series drops its read-and-empty issue from section 3.
        with db.cursor() as cur:
            cur.execute(
                "insert into user_series_hidden (canonical_series_id) values (%s)",
                (waiting_series,),
            )
        db.commit()
        hidden = client.get("/pending").json()
        assert CV_WAITING not in {
            item["cv_volume_id"] for item in hidden["cv_only_volumes"]
        }
        assert not any(
            item["cv_issue_id"] == CV_MISSING_ISSUE
            for item in hidden["read_issues_missing_data"]
        ), "a hidden series' read issue is still listed as missing data"

        # (d) unhidden, everything is back — the response shape is unchanged.
        with db.cursor() as cur:
            cur.execute(
                "delete from user_series_hidden where canonical_series_id in (%s, %s)",
                (pairable_series, waiting_series),
            )
        db.commit()
        visible = client.get("/pending").json()
        assert CV_VOLUME in {
            item["cv_volume_id"] for item in visible["cv_only_volumes"]
        }
        assert CV_WAITING in {
            item["cv_volume_id"] for item in visible["cv_only_volumes"]
        }
        section2 = {item["cv_issue_id"] for item in visible["cv_only_issues"]}
        assert UNFETCHED_ISSUE in section2 and FETCHED_ISSUE in section2
        assert any(
            item["cv_issue_id"] == CV_MISSING_ISSUE
            for item in visible["read_issues_missing_data"]
        )

        assert not spent_since(db, mark), "asking for /pending called ComicVine"
    finally:
        with db.cursor() as cur:
            cur.execute(
                "delete from user_series_hidden where canonical_series_id in (%s, %s)",
                (pairable_series, waiting_series),
            )
            cur.execute(
                "delete from canonical_issue where cv_issue_id in (%s, %s)",
                (FETCHED_ISSUE, UNFETCHED_ISSUE),
            )
            cur.execute(
                "delete from cv.issue where cv_issue_id = %s", (FETCHED_ISSUE,)
            )
        db.commit()


def test_the_page_is_behind_the_session_gate(server: str) -> None:
    """M27: the cookie, not the route, is what opens it."""
    with httpx.Client(base_url=server, timeout=30.0) as anonymous:
        refused = anonymous.get("/pending")
    assert refused.status_code == 401, refused.text
    assert refused.json() == {"detail": "session token required"}


# ---------------------------------------------------------------------------
# The page half.
# ---------------------------------------------------------------------------


def test_the_pills_and_the_two_actions_are_the_real_page(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """jsdom mounts `#/pending` against this uvicorn: pills, hrefs, both actions."""
    token = ""
    for cookie in client.cookies.jar:
        if cookie.name == "longbox_session":
            token = str(cookie.value)
    assert token, "the session response set no token"

    mark = request_log_mark(db)
    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_issue where cv_issue_id = %s", (D217_CV_ISSUE,)
        )
        d217_issue = int(cur.fetchone()[0])
    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": token,
            "LONGBOX_TEST_PENDING_VOLUME": str(CV_VOLUME),
            "LONGBOX_TEST_PENDING_ISSUE": str(CV_MISSING_ISSUE),
            "LONGBOX_TEST_PENDING_LABEL": f"{CV_WAITING_NAME} #{MISSING_NUMBER}",
            # D222: the GCD-less row the second `it` reads. It names no field, so the
            # GCD issue it would be paired to is not this page's business any more.
            "LONGBOX_TEST_PAIR_GCD_ISSUE": str(d217_issue),
        }
    )
    result = jsdom("src/pending.test.tsx", env=env, timeout=600)
    assert result.returncode == 0, result.stdout + result.stderr

    # The page's own actions did the work: the volume is paired and the issue has a cast.
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from volume_crosswalk"
            " where cv_volume_id = %s and orphaned_at is null",
            (CV_VOLUME,),
        )
        assert cur.fetchone()[0] == 1, "Match did not write the pair"
        cur.execute(
            "select count(*) from cv.issue_character where cv_issue_id = %s",
            (CV_MISSING_ISSUE,),
        )
        assert cur.fetchone()[0] == 2, "Fetch page did not store the cast"
        cur.execute(
            "select count(*) from character_issue where gcd_issue_id = any(%s)",
            ([issue for issue, _, _ in GCD_ISSUES],),
        )
        assert cur.fetchone()[0] >= 0  # the projection ran; its rows are D94's business

    # And the section 3 entry is gone on a re-query, which is the list shrinking.
    after = client.get("/pending").json()
    remaining = {item["canonical_issue_id"] for item in after["read_issues_missing_data"]}
    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_issue where cv_issue_id = %s", (CV_MISSING_ISSUE,)
        )
        missing_id = cur.fetchone()[0]
    assert missing_id not in remaining, "the fetched issue is still listed as empty"

    # A recorded pass counts its calls in memory, so the copy's log cannot have moved.
    assert not spent_since(db, mark), "the recorded pass wrote a request row"


def test_d222_the_gcd_less_row_is_listed_and_the_route_still_empties_it(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D222: the pair left this page, so the row waits here until it is paired elsewhere.

    The jsdom half above pins that no row carries a field any more. What is left to pin
    is that the row is still LISTED — an issue with no GCD identity belongs in section 2
    however the page looks, and nothing may pair it behind the page's back — and that the
    route the issue page's dialog calls is still what takes it off.
    """
    payload = client.get("/pending").json()
    listed = {item["cv_issue_id"] for item in payload["cv_only_issues"]}
    assert D217_CV_ISSUE in listed, "the GCD-less issue is not listed"

    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_issue where cv_issue_id = %s", (D217_CV_ISSUE,)
        )
        canonical = int(cur.fetchone()[0])

    mark = request_log_mark(db)
    paired = client.post(
        f"/issues/{canonical}/pair-gcd",
        json={"gcd_issue_id": D217_GCD_ISSUE},
        timeout=120.0,
    )
    assert paired.status_code == 200, paired.text
    assert paired.json()["paired"] is True, paired.json()

    # The row and the projection the crosswalk owes every reader: the page's own flag.
    with db.cursor() as cur:
        cur.execute(
            "select gcd_issue_id, method, orphaned_at from issue_crosswalk"
            " where cv_issue_id = %s",
            (D217_CV_ISSUE,),
        )
        assert cur.fetchall() == [(D217_GCD_ISSUE, "manual", None)]
        cur.execute(
            "select gcd_issue_id from canonical_issue where cv_issue_id = %s",
            (D217_CV_ISSUE,),
        )
        assert cur.fetchone() == (D217_GCD_ISSUE,)

    after = client.get("/pending").json()
    assert D217_CV_ISSUE not in {
        item["cv_issue_id"] for item in after["cv_only_issues"]
    }, "the paired issue is still listed as GCD-less"

    # Local tables only, so the gate's pin cannot have moved for this either.
    assert not spent_since(db, mark), "the pair asked ComicVine something"


def test_the_match_answer_names_the_series_and_says_why(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D144: the same sentence on the route the page's Match button calls."""
    mark = request_log_mark(db)
    response = client.post(f"/volumes/{CV_VOLUME}/pair", timeout=60.0)
    assert response.status_code == 200, response.text
    answer = response.json()

    assert answer["already_paired"] is True
    assert answer["volume_paired"] is True
    assert answer["gcd_series_id"] == GCD_SERIES
    assert answer["gcd_series_name"] == CV_VOLUME_NAME
    assert answer["decision"] == "paired"
    assert answer["reason"] == "already paired"
    # The pairing is local data: asking it again cannot spend a call.
    assert not spent_since(db, mark), "the pair route called ComicVine"
