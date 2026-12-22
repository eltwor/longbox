"""R2: notification events — recording, listing, read and dismiss.

One event is recorded when a volume's issue-list fetch actually inserts new
`cv.issue` rows. The same stream later feeds the in-app bell, Discord, Web Push,
and Android; Pending stays separate. `record_new_issue_event` takes the cursor
of its caller's transaction so the event commits or rolls back with the issue
rows themselves.

Events start unread. `mark_read` stamps `read_at` and the event stays visible;
`dismiss` stamps `dismissed_at` and the event is hidden. Unread means both
timestamps are null. Single-owner timestamps need no user dimension.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any

import psycopg
from pydantic import BaseModel

TABLE = "notification_event"
KIND_NEW_ISSUES = "new_issues"
DEFAULT_LIMIT = 50
MAX_LIMIT = 200

#: P3: the unread rule, shared by the stream's own count and the bell's
#: count-only read so the two can never drift apart. Unread means both
#: timestamps are null.
UNREAD_WHERE = "read_at is null and dismissed_at is null"

EVENT_COLUMNS = (
    "id, kind, cv_volume_id, canonical_series_id, payload, "
    "created_at, read_at, dismissed_at"
)


class NotificationEvent(BaseModel):
    """One event as the bell reads it: payload plus its read/dismiss state."""

    id: int
    kind: str
    cv_volume_id: int
    canonical_series_id: int | None
    payload: dict[str, Any]
    created_at: datetime
    read_at: datetime | None
    dismissed_at: datetime | None
    #: True only while read_at and dismissed_at are both null.
    unread: bool


class NotificationPage(BaseModel):
    """Visible events in newest-first order, with the server-side unread count."""

    events: list[NotificationEvent]
    unread_count: int


class UnreadCount(BaseModel):
    """P3: just the server-side unread count — no event rows."""

    unread_count: int


def _event(row: tuple[Any, ...]) -> NotificationEvent:
    read_at = row[6]
    dismissed_at = row[7]
    return NotificationEvent(
        id=int(row[0]),
        kind=str(row[1]),
        cv_volume_id=int(row[2]),
        canonical_series_id=int(row[3]) if row[3] is not None else None,
        payload=row[4],
        created_at=row[5],
        read_at=read_at,
        dismissed_at=dismissed_at,
        unread=read_at is None and dismissed_at is None,
    )


def record_new_issue_event(
    cur: psycopg.Cursor,
    *,
    cv_volume_id: int,
    new_issues: Sequence[tuple[int, str]],
) -> int | None:
    """Record one event for the exact new issue set, on the caller's cursor.

    `new_issues` holds `(cv_issue_id, issue_number)` pairs for the rows this
    fetch actually inserted. Nothing is written when the set is empty. The
    insert uses `on conflict do nothing` against the kind + volume + newest
    issue dedup key, so a repeated record returns `None` rather than a second
    event.
    """
    if not new_issues:
        return None
    items = sorted((int(issue_id), str(number)) for issue_id, number in new_issues)
    newest = max(issue_id for issue_id, _ in items)

    cur.execute(
        "select coalesce("
        "  (select name from cv.catalog_volume where cv_volume_id = %s),"
        "  (select name from cv.volume where cv_volume_id = %s)"
        ")",
        (cv_volume_id, cv_volume_id),
    )
    row = cur.fetchone()
    volume_name = row[0] if row is not None else None

    cur.execute(
        "select id from canonical_series where cv_volume_id = %s order by id limit 1",
        (cv_volume_id,),
    )
    row = cur.fetchone()
    canonical_series_id = int(row[0]) if row is not None else None

    payload = {
        "cv_volume_id": cv_volume_id,
        "volume_name": volume_name,
        "canonical_series_id": canonical_series_id,
        "new_issues": [
            {"cv_issue_id": issue_id, "issue_number": number}
            for issue_id, number in items
        ],
    }
    cur.execute(
        "insert into notification_event "
        "(kind, cv_volume_id, canonical_series_id, newest_cv_issue_id, payload) "
        "values (%s, %s, %s, %s, %s::jsonb) "
        "on conflict (kind, cv_volume_id, newest_cv_issue_id) do nothing "
        "returning id",
        (
            KIND_NEW_ISSUES,
            cv_volume_id,
            canonical_series_id,
            newest,
            json.dumps(payload),
        ),
    )
    row = cur.fetchone()
    return int(row[0]) if row is not None else None


def load_notifications(
    conn: psycopg.Connection, limit: int = DEFAULT_LIMIT
) -> NotificationPage:
    """Visible events, newest first, plus the server-side unread count."""
    limit = max(1, min(int(limit), MAX_LIMIT))
    with conn.cursor() as cur:
        cur.execute(
            f"select {EVENT_COLUMNS} from {TABLE} "
            "where dismissed_at is null "
            "order by created_at desc, id desc limit %s",
            (limit,),
        )
        events = [_event(row) for row in cur.fetchall()]
        cur.execute(f"select count(*) from {TABLE} where {UNREAD_WHERE}")
        unread_count = int(cur.fetchone()[0])
    return NotificationPage(events=events, unread_count=unread_count)


def load_unread_count(conn: psycopg.Connection) -> UnreadCount:
    """P3: the bell's fresh count — one count query, no event selection.

    Shares `UNREAD_WHERE` with the stream's own count, so the badge and the
    inbox can never disagree about what unread means.
    """
    with conn.cursor() as cur:
        cur.execute(f"select count(*) from {TABLE} where {UNREAD_WHERE}")
        row = cur.fetchone()
    return UnreadCount(unread_count=int(row[0]))


def mark_read(
    conn: psycopg.Connection, event_id: int
) -> NotificationEvent | None:
    """Stamp read_at once; a second call keeps the first timestamp."""
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            f"update {TABLE} set read_at = coalesce(read_at, now()) "
            f"where id = %s returning {EVENT_COLUMNS}",
            (event_id,),
        )
        row = cur.fetchone()
    return _event(row) if row is not None else None


def dismiss(conn: psycopg.Connection, event_id: int) -> NotificationEvent | None:
    """Stamp dismissed_at once and hide the event; a second call is a no-op."""
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            f"update {TABLE} set dismissed_at = coalesce(dismissed_at, now()) "
            f"where id = %s returning {EVENT_COLUMNS}",
            (event_id,),
        )
        row = cur.fetchone()
    return _event(row) if row is not None else None
