"""Seed provisional notification_event rows for bell and push testing.

Developer-only tooling: populate the ``#/notifications`` bell (and Up next's New
releases) on demand with a few realistic synthetic events, without waiting for a
Wednesday fetch, then remove exactly those rows again.

    python scripts/seed_notifications.py             # preview only; writes nothing
    python scripts/seed_notifications.py --yes       # insert 3 seed events
    python scripts/seed_notifications.py --list      # visible/unread counts + seed ids
    python scripts/seed_notifications.py --clear --yes

Seed rows use the real ``new_issues`` payload shape from
``longbox.notifications.record_new_issue_event`` and prefer real volumes with a
``canonical_series`` row plus their real newest ``cv.issue``. Their
``newest_cv_issue_id`` is synthetic (base ``900000000 + n``, never a real
ComicVine id), so they cannot collide with a real event's dedup key and
``--clear`` deletes only ``newest_cv_issue_id >= 900000000``. Real events and
volumes are never modified or deleted.

Every write requires ``--yes``. Without it the script prints the target host and
what it would insert or delete, writes nothing, and exits non-zero. Output names
only ``scheme://host:port/db`` (never the DSN, user, password, or secret).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import urlparse

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent

TABLE = "notification_event"
KIND_NEW_ISSUES = "new_issues"

#: Reserved synthetic range for seed rows; real ComicVine ids are far below this.
SEED_ID_BASE = 900_000_000

DEFAULT_COUNT = 3
DEFAULT_DAYS = 3

#: How many candidate rows to ask for per wanted event, leaving room to skip junk.
CANDIDATE_FACTOR = 4

BELL_URL = "https://longbox.example.com/#/notifications"

MAX_SEED_SQL = (
    "select coalesce(max(newest_cv_issue_id), %s) "
    "from notification_event where newest_cv_issue_id >= %s"
)

CANDIDATE_SQL = (
    "select cs.cv_volume_id, "
    "coalesce(cat.name, vol.name) as volume_name, "
    "cs.id as canonical_series_id, "
    "issue.cv_issue_id, issue.issue_number "
    "from canonical_series cs "
    "left join cv.catalog_volume cat on cat.cv_volume_id = cs.cv_volume_id "
    "left join cv.volume vol on vol.cv_volume_id = cs.cv_volume_id "
    "join lateral ("
    "  select i.cv_issue_id, i.issue_number "
    "  from cv.issue i where i.cv_volume_id = cs.cv_volume_id "
    "  order by i.cv_issue_id desc limit 1"
    ") issue on true "
    "where coalesce(cat.name, vol.name) is not null "
    "order by cs.cv_volume_id "
    "limit %s"
)

INSERT_SQL = (
    "insert into notification_event "
    "(kind, cv_volume_id, canonical_series_id, newest_cv_issue_id, "
    " payload, created_at) "
    "values (%s, %s, %s, %s, %s::jsonb, %s) "
    "on conflict (kind, cv_volume_id, newest_cv_issue_id) do nothing "
    "returning id"
)

CLEAR_SQL = (
    "delete from notification_event "
    "where newest_cv_issue_id >= %s "
    "returning id"
)

SEED_IDS_SQL = (
    "select id from notification_event "
    "where newest_cv_issue_id >= %s order by id"
)

VISIBLE_COUNT_SQL = (
    "select count(*) from notification_event where dismissed_at is null"
)

UNREAD_COUNT_SQL = (
    "select count(*) from notification_event "
    "where read_at is null and dismissed_at is null"
)


def target_host(dsn: str) -> str:
    """The safe target label: scheme://host:port/db, never user/password."""
    parsed = urlparse(dsn)
    host = parsed.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    try:
        port = parsed.port
    except ValueError:
        port = None
    if port is not None:
        host = f"{host}:{port}"
    scheme = parsed.scheme or "postgresql"
    database = parsed.path.lstrip("/")
    return f"{scheme}://{host}/{database}"


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _candidate(raw: Any) -> dict[str, Any] | None:
    """One candidate row, or None when malformed and should be skipped."""
    if not isinstance(raw, (tuple, list)) or len(raw) != 5:
        return None
    volume_id, volume_name, series_id, issue_id, issue_number = raw
    volume_id_ok = _positive_int(volume_id)
    series_id_ok = _positive_int(series_id)
    issue_id_ok = _positive_int(issue_id)
    if volume_id_ok is None or series_id_ok is None or issue_id_ok is None:
        return None
    if not isinstance(volume_name, str) or not volume_name.strip():
        return None
    if not isinstance(issue_number, str) or not issue_number.strip():
        return None
    return {
        "cv_volume_id": volume_id_ok,
        "volume_name": volume_name,
        "canonical_series_id": series_id_ok,
        "cv_issue_id": issue_id_ok,
        "issue_number": issue_number,
    }


def _spread_time(
    now: datetime, days: int, position: int, count: int
) -> datetime:
    """Spread created_at from now back across the requested recent days."""
    if count <= 1:
        return now
    return now - timedelta(days=days) * (position / (count - 1))


def _payload(candidate: Mapping[str, Any]) -> dict[str, Any]:
    """The exact key set record_new_issue_event writes."""
    return {
        "cv_volume_id": candidate["cv_volume_id"],
        "volume_name": candidate["volume_name"],
        "canonical_series_id": candidate["canonical_series_id"],
        "new_issues": [
            {
                "cv_issue_id": candidate["cv_issue_id"],
                "issue_number": candidate["issue_number"],
            }
        ],
    }


def _plan(
    cur: Any, *, count: int, days: int, now: datetime
) -> list[dict[str, Any]]:
    cur.execute(MAX_SEED_SQL, (SEED_ID_BASE, SEED_ID_BASE))
    row = cur.fetchone()
    highest = SEED_ID_BASE
    if row is not None and row[0] is not None and not isinstance(row[0], bool):
        highest = int(row[0])
    next_index = max(0, highest - SEED_ID_BASE) + 1

    cur.execute(CANDIDATE_SQL, (count * CANDIDATE_FACTOR,))
    planned: list[dict[str, Any]] = []
    for raw in cur.fetchall():
        if len(planned) >= count:
            break
        candidate = _candidate(raw)
        if candidate is None:
            continue
        synthetic_id = SEED_ID_BASE + next_index
        next_index += 1
        payload = _payload(candidate)
        created_at = _spread_time(now, days, len(planned), count)
        planned.append(
            {
                "kind": KIND_NEW_ISSUES,
                "cv_volume_id": candidate["cv_volume_id"],
                "canonical_series_id": candidate["canonical_series_id"],
                "newest_cv_issue_id": synthetic_id,
                "payload": payload,
                "created_at": created_at,
            }
        )
    return planned


def plan_seed_events(
    conn: Any,
    *,
    count: int = DEFAULT_COUNT,
    days: int = DEFAULT_DAYS,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Read-only plan of what seed_events would insert right now."""
    if count < 1:
        raise ValueError("count must be at least 1")
    if days < 1:
        raise ValueError("days must be at least 1")
    moment = datetime.now(UTC) if now is None else now
    with conn.cursor() as cur:
        return _plan(cur, count=count, days=days, now=moment)


def seed_events(
    conn: Any,
    *,
    count: int = DEFAULT_COUNT,
    days: int = DEFAULT_DAYS,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Insert ``count`` synthetic new_issues events and return the created rows."""
    if count < 1:
        raise ValueError("count must be at least 1")
    if days < 1:
        raise ValueError("days must be at least 1")
    moment = datetime.now(UTC) if now is None else now
    created: list[dict[str, Any]] = []
    with conn.cursor() as cur:
        planned = _plan(cur, count=count, days=days, now=moment)
        for item in planned:
            cur.execute(
                INSERT_SQL,
                (
                    item["kind"],
                    item["cv_volume_id"],
                    item["canonical_series_id"],
                    item["newest_cv_issue_id"],
                    json.dumps(item["payload"]),
                    item["created_at"],
                ),
            )
            row = cur.fetchone()
            if row is None:
                continue
            created.append({**item, "id": int(row[0])})
    conn.commit()
    return created


def clear_seed_events(conn: Any) -> list[int]:
    """Delete only synthetic seed rows and return the deleted ids."""
    with conn.cursor() as cur:
        cur.execute(CLEAR_SQL, (SEED_ID_BASE,))
        deleted = sorted(int(row[0]) for row in cur.fetchall())
    conn.commit()
    return deleted


def seed_event_ids(conn: Any) -> list[int]:
    """Ids of current synthetic seed rows, oldest first."""
    with conn.cursor() as cur:
        cur.execute(SEED_IDS_SQL, (SEED_ID_BASE,))
        return sorted(int(row[0]) for row in cur.fetchall())


def visible_unread_counts(conn: Any) -> tuple[int, int]:
    """Visible (not dismissed) and unread (read_at and dismissed_at null) counts."""
    with conn.cursor() as cur:
        cur.execute(VISIBLE_COUNT_SQL)
        visible = int(cur.fetchone()[0])
        cur.execute(UNREAD_COUNT_SQL)
        unread = int(cur.fetchone()[0])
    return visible, unread


def _ids_text(ids: list[int]) -> str:
    return ", ".join(str(item) for item in ids) if ids else "none"


def _print_plan(rows: list[dict[str, Any]], *, verb: str, out: TextIO) -> None:
    print(f"{verb} {len(rows)} seed event(s):", file=out)
    for item in rows:
        payload = item["payload"]
        issues = ", ".join(
            f"#{issue['issue_number']}" for issue in payload["new_issues"]
        )
        label = f"id={item['id']} " if "id" in item else ""
        print(
            f"  {label}newest_cv_issue_id={item['newest_cv_issue_id']} "
            f"cv_volume_id={item['cv_volume_id']} "
            f"volume={payload['volume_name']!r} issues={issues}",
            file=out,
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="seed_notifications",
        description=(
            "Seed provisional notification events for bell and push testing. "
            "Writes only with --yes; without it, previews and exits non-zero."
        ),
    )
    parser.add_argument(
        "--count",
        type=int,
        default=DEFAULT_COUNT,
        help=f"how many seed events to insert (default {DEFAULT_COUNT})",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=DEFAULT_DAYS,
        help=f"spread created_at over this many recent days (default {DEFAULT_DAYS})",
    )
    parser.add_argument(
        "--clear",
        action="store_true",
        help="delete only seed rows (newest_cv_issue_id >= 900000000)",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="print visible/unread counts and seed ids; writes nothing",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="confirm the write; required for --clear and seeding",
    )
    parser.add_argument(
        "--dsn",
        default=None,
        help="database URL override (default $DATABASE_URL from env or .env)",
    )
    return parser


def resolve_dsn(args: argparse.Namespace, env: Mapping[str, str]) -> str:
    return (args.dsn or env.get("DATABASE_URL") or "").strip()


def main(
    argv: list[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    connect: Callable[[str], Any] | None = None,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
    now: datetime | None = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.clear and args.list:
        print("--clear and --list cannot be combined", file=err)
        return 2
    if env is None:
        load_dotenv(ROOT / ".env")
        env = os.environ
    dsn = resolve_dsn(args, env)
    if not dsn:
        print(
            "DATABASE_URL is not set (pass --dsn or set DATABASE_URL)",
            file=err,
        )
        return 2

    print(f"target: {target_host(dsn)}", file=out)
    print(f"bell: {BELL_URL}", file=out)

    opener = psycopg.connect if connect is None else connect
    moment = datetime.now(UTC) if now is None else now

    if args.list:
        with opener(dsn) as conn:
            visible, unread = visible_unread_counts(conn)
            ids = seed_event_ids(conn)
        print(f"visible: {visible}", file=out)
        print(f"unread: {unread}", file=out)
        print(f"seed ids: {_ids_text(ids)}", file=out)
        return 0

    if args.clear:
        with opener(dsn) as conn:
            if not args.yes:
                ids = seed_event_ids(conn)
                print(
                    f"would delete {len(ids)} seed event(s): ids {_ids_text(ids)}",
                    file=out,
                )
                print("refusing to write without --yes", file=err)
                return 2
            deleted = clear_seed_events(conn)
        print(
            f"deleted {len(deleted)} seed event(s): ids {_ids_text(deleted)}",
            file=out,
        )
        return 0

    if args.count < 1:
        print("--count must be at least 1", file=err)
        return 2
    if args.days < 1:
        print("--days must be at least 1", file=err)
        return 2

    with opener(dsn) as conn:
        if not args.yes:
            planned = plan_seed_events(
                conn, count=args.count, days=args.days, now=moment
            )
            _print_plan(planned, verb="would insert", out=out)
            print("refusing to write without --yes", file=err)
            return 2
        rows = seed_events(conn, count=args.count, days=args.days, now=moment)
    _print_plan(rows, verb="inserted", out=out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
