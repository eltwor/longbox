"""R2: new-issue notification events — one row per volume fetch that adds issues.

The event is recorded inside `store_issues`' transaction using its exact new-id
set. A no-op re-pull, a metadata-only volume refresh, and a single-issue detail
store record nothing. The API lists visible events with a server-side unread
count, marks read idempotently, and dismisses idempotently without erasing rows.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import psycopg
import pytest
from support import SECRET, database_url

import longbox.comicvine.store as store_module
from longbox.api import session
from longbox.comicvine.client import (
    ComicVineClient,
    ComicVineIssue,
    RecordedKeyedTransport,
    RecordedTransport,
    RecordingBudget,
)
from longbox.comicvine.discovery import enrich_one
from longbox.comicvine.fetch import fetch_series
from longbox.comicvine.store import store_issue, store_issues
from longbox.notifications import (
    DEFAULT_LIMIT,
    KIND_NEW_ISSUES,
    MAX_LIMIT,
    record_new_issue_event,
)

#: The conftest server fixture reads this to turn the gate on.
SERVER_SECRET = SECRET

VOLUME_WITH_SERIES = 993_980
VOLUME_CATALOG_ONLY = 993_981
VOLUME_METADATA = 993_982

SYNTH_VOLUMES = (VOLUME_WITH_SERIES, VOLUME_CATALOG_ONLY, VOLUME_METADATA)
SERIES_NAME = "Synthetic Notification Weekly"
CATALOG_ONLY_NAME = "Synthetic Catalog Only Weekly"
METADATA_NAME = "Synthetic Metadata Quarterly"

ISSUE_A = 993_980_001
ISSUE_B = 993_980_002
ISSUE_C = 993_980_003
ISSUE_SINGLE = 993_980_004

EVENT_ISSUE_A = 993_980_101
EVENT_ISSUE_B = 993_980_102
EVENT_ISSUE_C = 993_980_103
EVENT_ISSUE_D = 993_980_104

FAKE_GCD_SERIES = 993_970


def cleanup_all(conn: psycopg.Connection) -> None:
    """Remove every synthetic row this module owns."""
    volumes = list(SYNTH_VOLUMES)
    with conn.cursor() as cur:
        cur.execute(
            "delete from notification_event where cv_volume_id = any(%s)", (volumes,)
        )
        cur.execute(
            "delete from cv.issue_status where cv_volume_id = any(%s)", (volumes,)
        )
        cur.execute("delete from cv.issue where cv_volume_id = any(%s)", (volumes,))
        cur.execute(
            "delete from canonical_series where cv_volume_id = any(%s)", (volumes,)
        )
        cur.execute("delete from cv.volume where cv_volume_id = any(%s)", (volumes,))
        cur.execute(
            "delete from cv.catalog_volume where cv_volume_id = any(%s)", (volumes,)
        )
    conn.commit()


def cleanup_dynamic(conn: psycopg.Connection) -> None:
    """Remove the per-test issues and events while keeping the seeded volumes."""
    volumes = list(SYNTH_VOLUMES)
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute(
            "delete from notification_event where cv_volume_id = any(%s)", (volumes,)
        )
        cur.execute(
            "delete from cv.issue_status where cv_volume_id = any(%s)", (volumes,)
        )
        cur.execute("delete from cv.issue where cv_volume_id = any(%s)", (volumes,))
    conn.commit()


def seed_volumes(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "insert into cv.volume "
            "(cv_volume_id, name, cv_publisher_id, publisher_name, count_of_issues) "
            "values (%s, %s, %s, %s, 3)",
            (VOLUME_WITH_SERIES, SERIES_NAME, 993_900, "Synthetic House"),
        )
        cur.execute(
            "insert into canonical_series (cv_volume_id, name) values (%s, %s)",
            (VOLUME_WITH_SERIES, SERIES_NAME),
        )
        cur.execute(
            "insert into cv.catalog_volume "
            "(cv_volume_id, name, enriched, count_of_issues, start_year) "
            "values (%s, %s, false, 2, 2027)",
            (VOLUME_CATALOG_ONLY, CATALOG_ONLY_NAME),
        )
        cur.execute(
            "insert into cv.catalog_volume "
            "(cv_volume_id, name, enriched, count_of_issues, start_year) "
            "values (%s, %s, false, 10, 2027)",
            (VOLUME_METADATA, METADATA_NAME),
        )
    conn.commit()


@pytest.fixture(scope="module")
def db() -> Iterator[psycopg.Connection]:
    with psycopg.connect(database_url()) as conn:
        cleanup_all(conn)
        seed_volumes(conn)
        try:
            yield conn
        finally:
            cleanup_all(conn)


@pytest.fixture(autouse=True)
def reset_synthetic_state(db: psycopg.Connection) -> Iterator[None]:
    cleanup_dynamic(db)
    yield
    cleanup_dynamic(db)


@pytest.fixture(autouse=True)
def zero_comicvine_calls() -> Iterator[None]:
    """Recorded transports and fakes only: cv.request_log never moves."""
    with psycopg.connect(database_url()) as check, check.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        before = int(cur.fetchone()[0])
    yield
    with psycopg.connect(database_url()) as check, check.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        after = int(cur.fetchone()[0])
    assert after == before, "a notification test moved cv.request_log"


def cv_issue(
    issue_id: int, volume: int, number: str, name: str | None = None
) -> ComicVineIssue:
    return ComicVineIssue(
        cv_issue_id=issue_id,
        cv_volume_id=volume,
        issue_number=number,
        cover_date="2027-01-01",
        store_date="2026-12-01",
        issue_name=name or f"Synthetic {number}",
        cover_url=None,
    )


def issue_page(volume: int, rows: list[tuple[int, str]]) -> dict[str, Any]:
    return {
        "status_code": 1,
        "error": "OK",
        "limit": 100,
        "offset": 0,
        "number_of_page_results": len(rows),
        "number_of_total_results": len(rows),
        "results": [
            {
                "id": issue_id,
                "issue_number": number,
                "cover_date": "2027-01-01",
                "store_date": "2026-12-01",
                "name": f"Synthetic {number}",
                "image": {"super_url": f"https://example.test/{issue_id}.jpg"},
            }
            for issue_id, number in rows
        ],
    }


def recorded_client(page: dict[str, Any]) -> ComicVineClient:
    return ComicVineClient(
        "recorded",
        transport=RecordedTransport([page]),
        budget=RecordingBudget(),
    )


def event_rows(conn: psycopg.Connection, volume: int) -> list[tuple[Any, ...]]:
    with conn.cursor() as cur:
        cur.execute(
            "select id, kind, cv_volume_id, canonical_series_id, "
            "newest_cv_issue_id, payload, created_at, read_at, dismissed_at "
            "from notification_event where cv_volume_id = %s order by id",
            (volume,),
        )
        return list(cur.fetchall())


def insert_event(
    conn: psycopg.Connection,
    *,
    volume: int,
    newest: int,
    created_at: datetime,
    read_at: datetime | None = None,
    dismissed_at: datetime | None = None,
) -> int:
    payload = {
        "cv_volume_id": volume,
        "volume_name": "Synthetic event volume",
        "canonical_series_id": None,
        "new_issues": [{"cv_issue_id": newest, "issue_number": "1"}],
    }
    with conn.cursor() as cur:
        cur.execute(
            "insert into notification_event "
            "(kind, cv_volume_id, canonical_series_id, newest_cv_issue_id, "
            " payload, created_at, read_at, dismissed_at) "
            "values (%s, %s, null, %s, %s::jsonb, %s, %s, %s) returning id",
            (
                KIND_NEW_ISSUES,
                volume,
                newest,
                json.dumps(payload),
                created_at,
                read_at,
                dismissed_at,
            ),
        )
        event_id = int(cur.fetchone()[0])
    conn.commit()
    return event_id


def test_the_migration_adds_the_event_columns_and_dedup_key(
    db: psycopg.Connection,
) -> None:
    with db.cursor() as cur:
        cur.execute(
            "select column_name, is_nullable, data_type "
            "from information_schema.columns "
            "where table_schema = 'public' and table_name = 'notification_event'"
        )
        columns = {row[0]: (row[1], row[2]) for row in cur.fetchall()}
    assert set(columns) == {
        "id",
        "kind",
        "cv_volume_id",
        "canonical_series_id",
        "newest_cv_issue_id",
        "payload",
        "created_at",
        "read_at",
        "dismissed_at",
    }
    assert columns["kind"] == ("NO", "text")
    assert columns["cv_volume_id"] == ("NO", "bigint")
    assert columns["canonical_series_id"] == ("YES", "bigint")
    assert columns["newest_cv_issue_id"] == ("NO", "bigint")
    assert columns["payload"] == ("NO", "jsonb")
    assert columns["created_at"][0] == "NO"
    assert columns["read_at"][0] == "YES"
    assert columns["dismissed_at"][0] == "YES"

    with db.cursor() as cur:
        cur.execute(
            "select a.attname "
            "from pg_constraint c "
            "cross join lateral unnest(c.conkey) with ordinality as k(attnum, ord) "
            "join pg_attribute a on a.attrelid = c.conrelid and a.attnum = k.attnum "
            "where c.conrelid = 'notification_event'::regclass and c.contype = 'u' "
            "order by k.ord"
        )
        unique = [row[0] for row in cur.fetchall()]
    assert unique == ["kind", "cv_volume_id", "newest_cv_issue_id"]


def test_a_recorded_fetch_records_one_event_with_payload_and_context(
    db: psycopg.Connection,
) -> None:
    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_series where cv_volume_id = %s",
            (VOLUME_WITH_SERIES,),
        )
        series_id = int(cur.fetchone()[0])

    client = recorded_client(
        issue_page(VOLUME_WITH_SERIES, [(ISSUE_A, "1"), (ISSUE_B, "2")])
    )
    summary = fetch_series(db, client, VOLUME_WITH_SERIES, FAKE_GCD_SERIES)
    assert summary.fetched == 2
    assert summary.new_issues == 2
    assert summary.updated_issues == 0
    assert len(client.budget.requests) == 1  # type: ignore[union-attr]

    rows = event_rows(db, VOLUME_WITH_SERIES)
    assert len(rows) == 1
    (
        _event_id,
        kind,
        volume,
        canonical_series_id,
        newest,
        payload,
        created_at,
        read_at,
        dismissed_at,
    ) = rows[0]
    assert kind == KIND_NEW_ISSUES
    assert volume == VOLUME_WITH_SERIES
    assert canonical_series_id == series_id
    assert newest == ISSUE_B
    assert isinstance(created_at, datetime)
    assert read_at is None and dismissed_at is None
    assert payload == {
        "cv_volume_id": VOLUME_WITH_SERIES,
        "volume_name": SERIES_NAME,
        "canonical_series_id": series_id,
        "new_issues": [
            {"cv_issue_id": ISSUE_A, "issue_number": "1"},
            {"cv_issue_id": ISSUE_B, "issue_number": "2"},
        ],
    }


def test_a_single_issue_detail_store_records_no_event(db: psycopg.Connection) -> None:
    store_issue(db, cv_issue(ISSUE_SINGLE, VOLUME_WITH_SERIES, "4"))
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.issue where cv_issue_id = %s", (ISSUE_SINGLE,)
        )
        assert cur.fetchone()[0] == 1
    assert event_rows(db, VOLUME_WITH_SERIES) == []


def test_a_later_volume_fetch_announces_only_the_ids_it_added(
    db: psycopg.Connection,
) -> None:
    store_issue(db, cv_issue(ISSUE_A, VOLUME_WITH_SERIES, "1"))
    client = recorded_client(
        issue_page(
            VOLUME_WITH_SERIES,
            [(ISSUE_A, "1"), (ISSUE_B, "2"), (ISSUE_C, "3")],
        )
    )
    summary = fetch_series(db, client, VOLUME_WITH_SERIES, FAKE_GCD_SERIES)
    assert summary.new_issues == 2
    assert summary.updated_issues == 1

    rows = event_rows(db, VOLUME_WITH_SERIES)
    assert len(rows) == 1
    newest = rows[0][4]
    payload = rows[0][5]
    assert newest == ISSUE_C
    assert payload["new_issues"] == [
        {"cv_issue_id": ISSUE_B, "issue_number": "2"},
        {"cv_issue_id": ISSUE_C, "issue_number": "3"},
    ]


def test_a_noop_repull_records_no_new_event(db: psycopg.Connection) -> None:
    issues = [
        cv_issue(ISSUE_A, VOLUME_WITH_SERIES, "1"),
        cv_issue(ISSUE_B, VOLUME_WITH_SERIES, "2"),
    ]
    first = store_issues(db, issues, FAKE_GCD_SERIES)
    assert first.new_issues == 2
    assert len(event_rows(db, VOLUME_WITH_SERIES)) == 1

    second = store_issues(db, issues, FAKE_GCD_SERIES)
    assert second.new_issues == 0
    assert second.updated_issues == 2
    assert len(event_rows(db, VOLUME_WITH_SERIES)) == 1


def test_a_metadata_only_volume_refresh_records_no_event(
    db: psycopg.Connection,
) -> None:
    detail = {
        "id": VOLUME_METADATA,
        "name": METADATA_NAME,
        "count_of_issues": 11,
        "start_year": 2027,
        "date_last_updated": "2026-12-01 00:00:00",
        "first_issue": None,
        "last_issue": None,
        "image": {"medium_url": "https://example.test/metadata.jpg"},
        "publisher": {"id": 993_900, "name": "Synthetic House"},
        "deck": "Synthetic deck",
        "description": "<p>Synthetic description</p>",
    }
    transport = RecordedKeyedTransport(
        {
            f"volume/4050-{VOLUME_METADATA}": {
                "status_code": 1,
                "error": "OK",
                "results": detail,
            }
        }
    )
    client = ComicVineClient(
        "recorded", transport=transport, budget=RecordingBudget()
    )
    assert enrich_one(db, client, VOLUME_METADATA) is True
    assert transport.requested == [f"volume/4050-{VOLUME_METADATA}"]
    assert event_rows(db, VOLUME_METADATA) == []
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.issue where cv_volume_id = %s",
            (VOLUME_METADATA,),
        )
        assert cur.fetchone()[0] == 0


def test_the_event_insert_rolls_back_with_the_issue_rows(
    db: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = store_module.record_new_issue_event

    def failing_after_write(*args: Any, **kwargs: Any) -> None:
        original(*args, **kwargs)
        raise RuntimeError("event write failed")

    monkeypatch.setattr(store_module, "record_new_issue_event", failing_after_write)
    issues = [
        cv_issue(ISSUE_A, VOLUME_WITH_SERIES, "1"),
        cv_issue(ISSUE_B, VOLUME_WITH_SERIES, "2"),
    ]
    with pytest.raises(RuntimeError, match="event write failed"):
        store_issues(db, issues, FAKE_GCD_SERIES)

    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.issue where cv_volume_id = %s",
            (VOLUME_WITH_SERIES,),
        )
        assert cur.fetchone()[0] == 0
    assert event_rows(db, VOLUME_WITH_SERIES) == []


def test_the_event_dedup_key_is_volume_and_newest_issue(
    db: psycopg.Connection,
) -> None:
    with db.transaction(), db.cursor() as cur:
        first = record_new_issue_event(
            cur,
            cv_volume_id=VOLUME_WITH_SERIES,
            new_issues=[(ISSUE_A, "1"), (ISSUE_B, "2")],
        )
        duplicate = record_new_issue_event(
            cur, cv_volume_id=VOLUME_WITH_SERIES, new_issues=[(ISSUE_B, "2")]
        )
        off_shelf = record_new_issue_event(
            cur, cv_volume_id=VOLUME_CATALOG_ONLY, new_issues=[(ISSUE_B, "2")]
        )
    assert first is not None
    assert duplicate is None
    assert off_shelf is not None

    with db.cursor() as cur:
        cur.execute(
            "select cv_volume_id, newest_cv_issue_id "
            "from notification_event where cv_volume_id = any(%s) order by id",
            (list(SYNTH_VOLUMES),),
        )
        assert cur.fetchall() == [
            (VOLUME_WITH_SERIES, ISSUE_B),
            (VOLUME_CATALOG_ONLY, ISSUE_B),
        ]
        cur.execute(
            "select canonical_series_id, payload from notification_event "
            "where id = %s",
            (off_shelf,),
        )
        canonical_series_id, payload = cur.fetchone()
    assert canonical_series_id is None
    assert payload["volume_name"] == CATALOG_ONLY_NAME
    assert payload["canonical_series_id"] is None


def test_listing_returns_visible_events_newest_first_and_does_not_mark_read(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    before_unread = client.get("/notifications").json()["unread_count"]
    base = datetime.now(UTC)
    old = insert_event(
        db,
        volume=VOLUME_WITH_SERIES,
        newest=EVENT_ISSUE_A,
        created_at=base - timedelta(hours=3),
    )
    middle_read = insert_event(
        db,
        volume=VOLUME_CATALOG_ONLY,
        newest=EVENT_ISSUE_B,
        created_at=base - timedelta(hours=1),
        read_at=base - timedelta(minutes=30),
    )
    middle_unread = insert_event(
        db,
        volume=VOLUME_WITH_SERIES,
        newest=EVENT_ISSUE_C,
        created_at=base - timedelta(hours=2),
    )
    dismissed = insert_event(
        db,
        volume=VOLUME_CATALOG_ONLY,
        newest=EVENT_ISSUE_D,
        created_at=base - timedelta(hours=4),
        dismissed_at=base - timedelta(minutes=10),
    )
    ours = {old, middle_read, middle_unread, dismissed}

    payload = client.get("/notifications", params={"limit": MAX_LIMIT}).json()
    found = {event["id"]: event for event in payload["events"]}
    assert dismissed not in found
    assert [event["id"] for event in payload["events"] if event["id"] in ours] == [
        middle_read,
        middle_unread,
        old,
    ]
    assert payload["unread_count"] == before_unread + 2

    assert found[old]["unread"] is True
    assert found[old]["read_at"] is None
    assert found[old]["dismissed_at"] is None
    assert found[middle_unread]["unread"] is True
    assert found[middle_read]["unread"] is False
    assert found[middle_read]["read_at"] is not None
    assert found[middle_read]["dismissed_at"] is None
    assert found[middle_read]["kind"] == KIND_NEW_ISSUES
    assert found[middle_read]["payload"] == {
        "cv_volume_id": VOLUME_CATALOG_ONLY,
        "volume_name": "Synthetic event volume",
        "canonical_series_id": None,
        "new_issues": [{"cv_issue_id": EVENT_ISSUE_B, "issue_number": "1"}],
    }

    # Viewing the list marks nothing read, even across a second read.
    assert client.get("/notifications").json()["unread_count"] == before_unread + 2
    with db.cursor() as cur:
        cur.execute("select read_at from notification_event where id = %s", (old,))
        assert cur.fetchone()[0] is None


def test_list_limits_are_bounded(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    base = datetime.now(UTC)
    insert_event(
        db,
        volume=VOLUME_WITH_SERIES,
        newest=EVENT_ISSUE_A,
        created_at=base - timedelta(hours=1),
    )
    insert_event(
        db,
        volume=VOLUME_CATALOG_ONLY,
        newest=EVENT_ISSUE_B,
        created_at=base - timedelta(minutes=2),
    )

    full = client.get("/notifications", params={"limit": MAX_LIMIT})
    assert full.status_code == 200
    full_body = full.json()
    assert len(full_body["events"]) <= MAX_LIMIT

    one = client.get("/notifications", params={"limit": 1})
    assert one.status_code == 200
    one_body = one.json()
    assert one_body["events"] == full_body["events"][:1]
    assert one_body["unread_count"] == full_body["unread_count"]

    for invalid in (0, -1, MAX_LIMIT + 1):
        refused = client.get("/notifications", params={"limit": invalid})
        assert refused.status_code == 422, (invalid, refused.text)


def test_read_and_dismiss_are_idempotent_and_follow_visibility_rules(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    before_unread = client.get("/notifications").json()["unread_count"]
    base = datetime.now(UTC)
    event_a = insert_event(
        db, volume=VOLUME_WITH_SERIES, newest=EVENT_ISSUE_A, created_at=base
    )
    event_b = insert_event(
        db,
        volume=VOLUME_CATALOG_ONLY,
        newest=EVENT_ISSUE_B,
        created_at=base - timedelta(seconds=1),
    )
    listed = client.get("/notifications", params={"limit": MAX_LIMIT}).json()
    assert listed["unread_count"] == before_unread + 2
    assert {event_a, event_b} <= {event["id"] for event in listed["events"]}

    opened = client.post(f"/notifications/{event_a}/read")
    assert opened.status_code == 200
    first = opened.json()
    assert first["id"] == event_a
    assert first["read_at"] is not None
    assert first["dismissed_at"] is None
    assert first["unread"] is False
    read_at = first["read_at"]

    again = client.post(f"/notifications/{event_a}/read")
    assert again.status_code == 200
    assert again.json()["read_at"] == read_at
    assert again.json()["dismissed_at"] is None

    visible = client.get("/notifications", params={"limit": MAX_LIMIT}).json()
    found = {event["id"]: event for event in visible["events"]}
    assert event_a in found and found[event_a]["read_at"] == read_at
    assert found[event_a]["unread"] is False
    assert found[event_b]["unread"] is True
    assert visible["unread_count"] == before_unread + 1

    dismissed = client.post(f"/notifications/{event_a}/dismiss")
    assert dismissed.status_code == 200
    dismissed_time = dismissed.json()["dismissed_at"]
    assert dismissed_time is not None
    assert dismissed.json()["read_at"] == read_at
    assert dismissed.json()["unread"] is False

    dismissed_again = client.post(f"/notifications/{event_a}/dismiss")
    assert dismissed_again.status_code == 200
    assert dismissed_again.json()["dismissed_at"] == dismissed_time

    visible = client.get("/notifications", params={"limit": MAX_LIMIT}).json()
    assert event_a not in {event["id"] for event in visible["events"]}
    assert event_b in {event["id"] for event in visible["events"]}
    assert visible["unread_count"] == before_unread + 1

    dismissed_unread = client.post(f"/notifications/{event_b}/dismiss")
    assert dismissed_unread.status_code == 200
    assert dismissed_unread.json()["read_at"] is None
    assert dismissed_unread.json()["dismissed_at"] is not None
    assert dismissed_unread.json()["unread"] is False

    visible = client.get("/notifications", params={"limit": MAX_LIMIT}).json()
    assert event_b not in {event["id"] for event in visible["events"]}
    assert visible["unread_count"] == before_unread


def test_unknown_notification_ids_are_404(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    with db.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from notification_event")
        missing = int(cur.fetchone()[0]) + 1_000_000
    for action in ("read", "dismiss"):
        response = client.post(f"/notifications/{missing}/{action}")
        assert response.status_code == 404, (action, response.text)
        assert response.json() == {"detail": "notification not found"}


def test_notification_routes_are_behind_the_session_gate(server: str) -> None:
    """No OPEN_PATHS exception: all four routes answer 401 without a token."""
    assert "/notifications" not in session.OPEN_PATHS
    assert not session.is_open_path("/notifications")
    assert not session.is_open_path("/notifications/unread-count")
    with httpx.Client(base_url=server, timeout=30.0) as anonymous:
        for method, path in (
            ("GET", "/notifications"),
            ("GET", "/notifications/unread-count"),
            ("POST", f"/notifications/{EVENT_ISSUE_A}/read"),
            ("POST", f"/notifications/{EVENT_ISSUE_A}/dismiss"),
        ):
            refused = anonymous.request(method, path)
            assert refused.status_code == 401, f"{method} {path}: {refused.text}"
            assert refused.json() == {"detail": "session token required"}


def test_the_unread_count_endpoint_matches_the_stream_in_every_state(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """P3: GET /notifications/unread-count answers just `unread_count`.

    Parity with the stream's own server-side count in every state — empty,
    unread, read, dismissed, both stamps — including more events than one
    stream page holds: the count covers the whole table, never capped by the
    stream's limit, and the read and dismiss routes move both answers together.
    """
    # Empty: no unread rows anywhere, so both answers are zero. (Read or
    # dismissed leftovers from another module cannot move either answer.)
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from notification_event "
            "where read_at is null and dismissed_at is null"
        )
        unread_before = int(cur.fetchone()[0])
        cur.execute(
            "select count(*) from notification_event where dismissed_at is null"
        )
        visible_before = int(cur.fetchone()[0])
    assert unread_before == 0, (
        "the copy holds unread notification rows; the empty case cannot be pinned here"
    )
    empty = client.get("/notifications/unread-count")
    assert empty.status_code == 200, empty.text
    assert set(empty.json().keys()) == {"unread_count"}, empty.json()
    assert empty.json()["unread_count"] == 0
    assert client.get("/notifications").json()["unread_count"] == 0

    base = datetime.now(UTC)
    # 60 unread — more than the stream's default page — on one volume, plus a
    # read event, a dismissed event and one with both stamps, each on its own
    # volume so no dedup key collides.
    unread_ids = [
        insert_event(
            db,
            volume=VOLUME_WITH_SERIES,
            newest=993_980_900 + index,
            created_at=base - timedelta(minutes=index),
        )
        for index in range(60)
    ]
    insert_event(
        db,
        volume=VOLUME_CATALOG_ONLY,
        newest=993_980_970,
        created_at=base - timedelta(hours=2),
        read_at=base - timedelta(hours=1),
    )
    insert_event(
        db,
        volume=VOLUME_METADATA,
        newest=993_980_971,
        created_at=base - timedelta(hours=3),
        dismissed_at=base - timedelta(hours=1),
    )
    insert_event(
        db,
        volume=VOLUME_WITH_SERIES,
        newest=993_980_972,
        created_at=base - timedelta(hours=4),
        read_at=base - timedelta(hours=2),
        dismissed_at=base - timedelta(hours=1),
    )

    counted = client.get("/notifications/unread-count")
    assert counted.status_code == 200, counted.text
    body = counted.json()
    assert set(body.keys()) == {"unread_count"}, body
    assert body["unread_count"] == 60, body

    # Parity with the stream at both page sizes: the default page holds 50
    # events, yet the count still covers all 60 unread rows.
    for limit in (DEFAULT_LIMIT, MAX_LIMIT):
        stream = client.get("/notifications", params={"limit": limit}).json()
        assert stream["unread_count"] == body["unread_count"], (
            limit,
            stream["unread_count"],
        )
    page = client.get("/notifications", params={"limit": DEFAULT_LIMIT}).json()
    assert len(page["events"]) == DEFAULT_LIMIT
    full = client.get("/notifications", params={"limit": MAX_LIMIT}).json()
    # Visible means not dismissed: the 60 unread plus the read event on top of
    # whatever the copy already held; the dismissed and both-stamped events
    # stay hidden.
    assert len(full["events"]) == visible_before + 61

    # The read route moves the count and the stream together.
    assert client.post(f"/notifications/{unread_ids[0]}/read").status_code == 200
    after_read = client.get("/notifications/unread-count").json()["unread_count"]
    assert after_read == 59
    assert (
        client.get("/notifications", params={"limit": MAX_LIMIT}).json()["unread_count"]
        == after_read
    )

    # Dismissing an unread event moves both answers too.
    assert client.post(f"/notifications/{unread_ids[1]}/dismiss").status_code == 200
    after_dismiss = client.get("/notifications/unread-count").json()["unread_count"]
    assert after_dismiss == 58
    assert (
        client.get("/notifications", params={"limit": MAX_LIMIT}).json()["unread_count"]
        == after_dismiss
    )


def test_the_unread_count_handler_runs_one_count_query_and_shares_the_streams_rule(
    db: psycopg.Connection,
) -> None:
    """P3: the count handler runs exactly one SQL statement — the count — and
    its unread rule is the same clause the stream's own count runs."""
    from longbox.notifications import load_notifications, load_unread_count

    class CountingCursor:
        """A cursor proxy that records every statement it executes."""

        def __init__(self, inner: Any, log: list[str]) -> None:
            self._inner = inner
            self._log = log

        def __enter__(self) -> "CountingCursor":
            return self

        def __exit__(self, *_exc: object) -> bool:
            self._inner.close()
            return False

        def execute(self, sql: str, params: tuple[Any, ...] | None = None) -> None:
            self._log.append(str(sql))
            if params is None:
                self._inner.execute(sql)
            else:
                self._inner.execute(sql, params)

        def fetchone(self) -> Any:
            return self._inner.fetchone()

        def fetchall(self) -> Any:
            return self._inner.fetchall()

    class CountingConnection:
        """A connection proxy whose cursors record their SQL."""

        def __init__(self, inner: psycopg.Connection) -> None:
            self._inner = inner
            self.log: list[str] = []

        def cursor(self) -> CountingCursor:
            return CountingCursor(self._inner.cursor(), self.log)

    counting = CountingConnection(db)
    page = load_notifications(counting, DEFAULT_LIMIT)  # type: ignore[arg-type]
    stream_sql = list(counting.log)
    assert len(stream_sql) == 2, stream_sql  # the event select and its count

    counting.log.clear()
    counted = load_unread_count(counting)  # type: ignore[arg-type]
    assert len(counting.log) == 1, counting.log
    count_sql = counting.log[0]
    lowered = count_sql.lower()
    assert "count(*)" in lowered
    assert "from notification_event" in lowered
    assert "limit" not in lowered
    # No event selection: the select list is the count alone, and the rule
    # names both timestamps and nothing else.
    select_list = lowered.split(" where ")[0]
    for column in (
        "payload",
        "created_at",
        "kind",
        "cv_volume_id",
        "canonical_series_id",
        "newest_cv_issue_id",
    ):
        assert column not in select_list, column
    assert "read_at is null" in lowered
    assert "dismissed_at is null" in lowered

    # The rule is shared: the count's WHERE clause is the stream count's own.
    def where_clause(sql: str) -> str:
        return " ".join(sql.lower().split(" where ", 1)[1].split())

    assert where_clause(count_sql) == where_clause(stream_sql[1])
    assert counted.unread_count == page.unread_count
