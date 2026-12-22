"""R4: Up next dashboard, against a real uvicorn on the local test copy.

The pure half runs `frontend/src/lib/upNext.test.ts` (cap, tie order, first
unread by stored position, read+unread releases, mono issue numbers). The page
half runs `frontend/src/up_next.test.tsx` against a real uvicorn and synthetic
rows seeded only in local ``longbox_test``: eight reading lists (the first six
shown; one unfinished in a carefully wrong number order, one fully read, the
rest empty) and four notification events (newest dismissed, read and unread
visible). Everything synthetic is removed in teardown, the pre-existing user
rows are only read, and ``cv.request_log`` (rows and max id) is asserted
unchanged around every test.

Local-only guard: before any database connection the host must be localhost and
the database name exactly ``longbox_test``; anything else is refused and no DSN
is ever printed.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import httpx
import psycopg
import pytest

from support import database_url, jsdom

SERVER_ENV = {"COMICVINE_API_KEY": None}
SERVER_DEADLINE = 60.0

LIST_PREFIX = "00 Up Next Synthetic "
LIST_NAMES = tuple(f"{LIST_PREFIX}{index:02d}" for index in range(1, 9))

NAME_DISMISSED = "Synthetic Up Next Dismissed"
NAME_NEWEST = "Synthetic Up Next Newest"
NAME_READ = "Synthetic Up Next Read"
NAME_OLDEST = "Synthetic Up Next Oldest"

VOLUME_DISMISSED = 993_962_001
VOLUME_NEWEST = 993_962_002
VOLUME_READ = 993_962_003
VOLUME_OLDEST = 993_962_004
SYNTH_VOLUMES = (
    VOLUME_DISMISSED,
    VOLUME_NEWEST,
    VOLUME_READ,
    VOLUME_OLDEST,
)


def local_test_url() -> str:
    """The one database these tests may touch: localhost, name longbox_test."""
    url = database_url()
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    name = parts.path.lstrip("/")
    if host not in {"localhost", "127.0.0.1", "::1"} or name != "longbox_test":
        raise AssertionError(
            "R4 tests refuse any database other than local longbox_test"
        )
    return url


def connect_local() -> psycopg.Connection:
    conn = psycopg.connect(local_test_url())
    with conn.cursor() as cur:
        cur.execute("select current_database()")
        name = cur.fetchone()[0]
    if name != "longbox_test":
        conn.close()
        raise AssertionError("R4 tests refuse a connection not on longbox_test")
    return conn


def request_log_mark(conn: psycopg.Connection) -> tuple[int, int]:
    with conn.cursor() as cur:
        cur.execute("select count(*), coalesce(max(id), 0) from cv.request_log")
        rows, newest = cur.fetchone()
        return int(rows), int(newest)


@pytest.fixture(autouse=True)
def zero_comicvine_calls() -> Iterator[None]:
    """cv.request_log count and max id must not move for any test here."""
    with connect_local() as conn:
        before = request_log_mark(conn)
    yield
    with connect_local() as conn:
        after = request_log_mark(conn)
    assert after == before, "Up next moved cv.request_log"


def reads_mark(conn: psycopg.Connection) -> tuple[int, str]:
    with conn.cursor() as cur:
        cur.execute(
            "select count(*), md5(coalesce(string_agg("
            "canonical_issue_id::text || ':' || "
            "coalesce(read_at::text, ''), '|' order by canonical_issue_id), '')) "
            "from user_issue_read"
        )
        count, digest = cur.fetchone()
        return int(count), str(digest)


def cleanup_lists(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "select id from user_reading_list where name = any(%s)",
            (list(LIST_NAMES),),
        )
        ids = [int(row[0]) for row in cur.fetchall()]
        if ids:
            cur.execute(
                "delete from user_reading_list_issue where list_id = any(%s)",
                (ids,),
            )
            cur.execute(
                "delete from user_reading_list where id = any(%s)",
                (ids,),
            )
    conn.commit()


def cleanup_events(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "delete from notification_event where cv_volume_id = any(%s)",
            (list(SYNTH_VOLUMES),),
        )
    conn.commit()


def pre_existing_state(conn: psycopg.Connection) -> dict[str, object]:
    """Everything outside our synthetic rows, to prove it stayed untouched."""
    with conn.cursor() as cur:
        cur.execute(
            "select id, name from user_reading_list "
            "where not (name = any(%s)) order by id",
            (list(LIST_NAMES),),
        )
        lists = cur.fetchall()
        cur.execute(
            "select count(*) from user_reading_list_issue li "
            "join user_reading_list l on l.id = li.list_id "
            "where not (l.name = any(%s))",
            (list(LIST_NAMES),),
        )
        list_issues = int(cur.fetchone()[0])
        cur.execute(
            "select count(*) from notification_event "
            "where not (cv_volume_id = any(%s))",
            (list(SYNTH_VOLUMES),),
        )
        events = int(cur.fetchone()[0])
        cur.execute("select count(*) from user_reading_list")
        total_lists = int(cur.fetchone()[0])
    return {
        "lists": lists,
        "list_issues": list_issues,
        "other_events": events,
        "reads": reads_mark(conn),
        "total_lists": total_lists,
    }


def seed_lists(conn: psycopg.Connection) -> dict[str, object]:
    with conn.cursor() as cur:
        cur.execute(
            "select ci.id from canonical_issue ci "
            "join user_issue_read r on r.canonical_issue_id = ci.id "
            "order by ci.id limit 2"
        )
        read_ids = [int(row[0]) for row in cur.fetchall()]
    assert len(read_ids) == 2, "the test copy needs two existing read issues"

    def unread_extreme(direction: str) -> tuple[int, str]:
        with conn.cursor() as cur:
            cur.execute(
                "select ci.id, coalesce(gi.number, cvi.issue_number) as num "
                "from canonical_issue ci "
                "left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id "
                "left join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id "
                "left join user_issue_read r on r.canonical_issue_id = ci.id "
                "where r.canonical_issue_id is null "
                "and coalesce(gi.number, cvi.issue_number) ~ '^[0-9]+$' "
                f"order by cast(coalesce(gi.number, cvi.issue_number) as int) {direction} "
                "limit 1"
            )
            row = cur.fetchone()
        assert row is not None, "the test copy needs unread numbered issues"
        return int(row[0]), str(row[1])

    hi_id, hi_num = unread_extreme("desc")
    lo_id, lo_num = unread_extreme("asc")
    assert hi_id != lo_id and int(hi_num) > int(lo_num), (
        "need two distinct unread issues whose number order differs from position"
    )

    ids: dict[str, int] = {}
    with conn.cursor() as cur:
        for name in LIST_NAMES:
            cur.execute(
                "insert into user_reading_list (name) values (%s) returning id",
                (name,),
            )
            ids[name] = int(cur.fetchone()[0])

    position_id = ids[LIST_NAMES[0]]
    done_id = ids[LIST_NAMES[1]]
    with conn.cursor() as cur:
        cur.executemany(
            "insert into user_reading_list_issue "
            "(list_id, canonical_issue_id, position) values (%s, %s, %s)",
            [
                # Position order puts the larger-numbered unread issue first, so
                # a number-sorted page would pick the wrong one.
                (position_id, read_ids[0], 1),
                (position_id, hi_id, 2),
                (position_id, lo_id, 3),
                (done_id, read_ids[0], 1),
                (done_id, read_ids[1], 2),
            ],
        )
    conn.commit()
    return {
        "position_id": position_id,
        "done_id": done_id,
        "first_issue": hi_id,
        "first_number": hi_num,
        "later_issue": lo_id,
        "later_number": lo_num,
    }


def insert_event(
    conn: psycopg.Connection,
    *,
    volume: int,
    name: str,
    issues: list[dict[str, object]],
    created_at: datetime,
    read_at: datetime | None = None,
    dismissed_at: datetime | None = None,
) -> int:
    payload = {
        "cv_volume_id": volume,
        "volume_name": name,
        "canonical_series_id": None,
        "new_issues": issues,
    }
    newest = max(int(item["cv_issue_id"]) for item in issues)
    with conn.cursor() as cur:
        cur.execute(
            "insert into notification_event "
            "(kind, cv_volume_id, canonical_series_id, newest_cv_issue_id, "
            " payload, created_at, read_at, dismissed_at) "
            "values ('new_issues', %s, null, %s, %s::jsonb, %s, %s, %s) "
            "returning id",
            (
                volume,
                newest,
                json.dumps(payload),
                created_at,
                read_at,
                dismissed_at,
            ),
        )
        return int(cur.fetchone()[0])


def seed_events(conn: psycopg.Connection) -> dict[str, object]:
    base = datetime.now(UTC)
    dismissed_at = base
    read_at = base - timedelta(seconds=90)
    dismissed_id = insert_event(
        conn,
        volume=VOLUME_DISMISSED,
        name=NAME_DISMISSED,
        issues=[{"cv_issue_id": 993_962_101, "issue_number": "9"}],
        created_at=base,
        dismissed_at=dismissed_at,
    )
    newest_id = insert_event(
        conn,
        volume=VOLUME_NEWEST,
        name=NAME_NEWEST,
        issues=[
            {"cv_issue_id": 993_962_102, "issue_number": "1"},
            {"cv_issue_id": 993_962_103, "issue_number": "2"},
        ],
        created_at=base - timedelta(minutes=1),
    )
    read_id = insert_event(
        conn,
        volume=VOLUME_READ,
        name=NAME_READ,
        issues=[{"cv_issue_id": 993_962_104, "issue_number": "3"}],
        created_at=base - timedelta(minutes=2),
        read_at=read_at,
    )
    oldest_id = insert_event(
        conn,
        volume=VOLUME_OLDEST,
        name=NAME_OLDEST,
        issues=[{"cv_issue_id": 993_962_105, "issue_number": "4"}],
        created_at=base - timedelta(minutes=3),
    )
    conn.commit()
    return {
        "dismissed_id": dismissed_id,
        "newest_id": newest_id,
        "read_id": read_id,
        "oldest_id": oldest_id,
        "dismissed_at": dismissed_at,
        "read_at": read_at,
    }


def release_rows(events: list[dict[str, object]]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for event in events:
        payload = event["payload"]
        assert isinstance(payload, dict)
        name = payload.get("volume_name") or "Untitled volume"
        issues = payload.get("new_issues") or []
        numbers = ", ".join(
            f"#{issue['issue_number']}" for issue in issues
        )
        rows.append(
            {
                "id": int(event["id"]),
                "cv_volume_id": int(event["cv_volume_id"]),
                "name": str(name),
                "issues": numbers,
            }
        )
    return rows


def page_env(
    server: str,
    *,
    expected_lists: list[dict[str, object]],
    expected_releases: list[dict[str, object]],
    seed_info: dict[str, object],
    unread_count: int,
    read_event_id: int,
) -> dict[str, str]:
    return {
        "LONGBOX_API_BASE": server.rstrip("/"),
        "LONGBOX_TEST_UPNEXT_LISTS": json.dumps(expected_lists),
        "LONGBOX_TEST_UPNEXT_RELEASES": json.dumps(expected_releases),
        "LONGBOX_TEST_UPNEXT_LIST_POSITION": str(seed_info["position_id"]),
        "LONGBOX_TEST_UPNEXT_LIST_FIRST_ISSUE": str(seed_info["first_issue"]),
        "LONGBOX_TEST_UPNEXT_LIST_FIRST_NUMBER": str(seed_info["first_number"]),
        "LONGBOX_TEST_UPNEXT_LIST_DONE": str(seed_info["done_id"]),
        "LONGBOX_TEST_UPNEXT_DISMISSED_VOLUME": str(VOLUME_DISMISSED),
        "LONGBOX_TEST_UPNEXT_DISMISSED_NAME": NAME_DISMISSED,
        "LONGBOX_TEST_UPNEXT_RELEASE_READ": str(read_event_id),
        "LONGBOX_TEST_UPNEXT_UNREAD": str(unread_count),
    }


def test_up_next_pure_rules() -> None:
    result = jsdom("src/lib/upNext.test.ts", timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "10 passed" in result.stdout, result.stdout


def test_up_next_page_against_real_server(server: str) -> None:
    with connect_local() as conn:
        cleanup_lists(conn)
        cleanup_events(conn)
        before = pre_existing_state(conn)
        try:
            seed_info = seed_lists(conn)
            seeded = seed_events(conn)

            lists_response = httpx.get(f"{server}/lists", timeout=30)
            assert lists_response.status_code == 200, lists_response.text
            all_lists = lists_response.json()
            assert [row["name"] for row in all_lists[:6]] == list(LIST_NAMES[:6]), (
                "the synthetic lists did not sort into the first six"
            )
            expected_lists = [
                {"id": int(row["id"]), "name": str(row["name"])}
                for row in all_lists[:6]
            ]
            shown_ids = {row["id"] for row in expected_lists}
            assert seed_info["position_id"] in shown_ids
            assert seed_info["done_id"] in shown_ids

            notification_response = httpx.get(
                f"{server}/notifications",
                params={"limit": 50},
                timeout=30,
            )
            assert notification_response.status_code == 200, notification_response.text
            page_payload = notification_response.json()
            events = page_payload["events"]
            event_ids = [int(event["id"]) for event in events]
            assert int(seeded["read_id"]) in event_ids, "the read event must stay visible"
            assert all(
                int(event["cv_volume_id"]) != VOLUME_DISMISSED for event in events
            ), "the dismissed event must stay hidden"
            assert any(bool(event["unread"]) for event in events)
            assert any(not bool(event["unread"]) for event in events)
            # Server order is created_at desc, id desc; the page must preserve it.
            for left, right in zip(events, events[1:]):
                left_key = (str(left["created_at"]), int(left["id"]))
                right_key = (str(right["created_at"]), int(right["id"]))
                assert left_key >= right_key, "the server order was not newest first"

            env = page_env(
                server,
                expected_lists=expected_lists,
                expected_releases=release_rows(events),
                seed_info=seed_info,
                unread_count=int(page_payload["unread_count"]),
                read_event_id=int(seeded["read_id"]),
            )
            result = jsdom("src/up_next.test.tsx", env=env, timeout=900)
            assert result.returncode == 0, result.stdout + result.stderr
            assert "6 passed" in result.stdout, result.stdout

            # No read or notification write happened while opening Up next items.
            with conn.cursor() as cur:
                cur.execute(
                    "select id, read_at, dismissed_at from notification_event "
                    "where cv_volume_id = any(%s) order by id",
                    (list(SYNTH_VOLUMES),),
                )
                after_events = {
                    int(row[0]): (row[1], row[2]) for row in cur.fetchall()
                }
                cur.execute(
                    "select count(*), "
                    "(select count(*) from user_reading_list_issue li "
                    " join user_reading_list l on l.id = li.list_id "
                    " where l.name = any(%s)) from user_reading_list "
                    "where name = any(%s)",
                    (list(LIST_NAMES), list(LIST_NAMES)),
                )
                list_count, issue_count = cur.fetchone()
            assert int(list_count) == len(LIST_NAMES)
            assert int(issue_count) == 5
            assert set(after_events) == {
                int(seeded["dismissed_id"]),
                int(seeded["newest_id"]),
                int(seeded["read_id"]),
                int(seeded["oldest_id"]),
            }
            # Every seeded timestamp is exactly as inserted: nothing was stamped.
            assert after_events[int(seeded["read_id"])] == (seeded["read_at"], None)
            assert after_events[int(seeded["dismissed_id"])] == (
                None,
                seeded["dismissed_at"],
            )
            assert after_events[int(seeded["newest_id"])] == (None, None)
            assert after_events[int(seeded["oldest_id"])] == (None, None)
        finally:
            cleanup_events(conn)
            cleanup_lists(conn)

        with conn.cursor() as cur:
            cur.execute(
                "select count(*) from user_reading_list where name = any(%s)",
                (list(LIST_NAMES),),
            )
            leftover_lists = int(cur.fetchone()[0])
            cur.execute(
                "select count(*) from notification_event "
                "where cv_volume_id = any(%s)",
                (list(SYNTH_VOLUMES),),
            )
            leftover_events = int(cur.fetchone()[0])
        assert leftover_lists == 0 and leftover_events == 0, (
            "synthetic Up next rows were not cleaned up"
        )
        after = pre_existing_state(conn)
        assert after == before, "pre-existing user rows moved or synthetic rows leaked"
        # Explicitly pin the read-mark table too.
        assert after["reads"] == before["reads"]
