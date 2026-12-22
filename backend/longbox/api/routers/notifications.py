"""R2: the notification stream — list visible events, mark read, dismiss."""

from __future__ import annotations

from fastapi import (
    APIRouter,
    HTTPException,
    Query,
)

from longbox.api.deps import Connection
from longbox.notifications import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    NotificationEvent,
    NotificationPage,
    UnreadCount,
    dismiss,
    load_notifications,
    load_unread_count,
    mark_read,
)

router = APIRouter()


@router.get("/notifications", response_model=NotificationPage)
def get_notifications(
    conn: Connection,
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
) -> NotificationPage:
    """Visible events newest first, and the server-side unread count.

    Merely reading the list marks nothing read; only the explicit read route
    stamps `read_at`. Dismissed events are hidden. No ComicVine call.
    """
    return load_notifications(conn, limit)


@router.get("/notifications/unread-count", response_model=UnreadCount)
def get_unread_count(conn: Connection) -> UnreadCount:
    """P3: just the unread count for the bell — one count query, no events.

    Behind the same session gate as every other route; the stream API above is
    unchanged. No ComicVine call.
    """
    return load_unread_count(conn)


@router.post("/notifications/{notification_id}/read", response_model=NotificationEvent)
def read_notification(notification_id: int, conn: Connection) -> NotificationEvent:
    """Mark one event read, idempotently; it stays visible."""
    event = mark_read(conn, notification_id)
    if event is None:
        raise HTTPException(status_code=404, detail="notification not found")
    return event


@router.post(
    "/notifications/{notification_id}/dismiss", response_model=NotificationEvent
)
def dismiss_notification(notification_id: int, conn: Connection) -> NotificationEvent:
    """Dismiss one event, idempotently; it leaves the visible list."""
    event = dismiss(conn, notification_id)
    if event is None:
        raise HTTPException(status_code=404, detail="notification not found")
    return event
