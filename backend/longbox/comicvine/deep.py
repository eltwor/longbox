"""The deep fetch: one `/issue/4000-Y/` page per shelf issue, read-first.

Resumable and idempotent, with a plan that says what a run costs before it spends."""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import psycopg
from dotenv import load_dotenv

from longbox.comicvine.client import (
    HOURLY_LIMIT,
    BudgetExceeded,
    ComicVineClient,
    ComicVineError,
    RecordedKeyedTransport,
    RequestBudget,
)
from longbox.comicvine.credits import CreditSource, store_issue_credits

ROOT = Path(__file__).resolve().parents[3]
SCOPES = ("read", "shelf", "all")
DEFAULT_RETRY_MINUTES = 60.0
DEFAULT_INTERVAL = 3600.0 / HOURLY_LIMIT  # 18 s: 200 calls an hour, spaced evenly

# The population the deep fetch can reach. `shelf` is every canonical issue the
# live crosswalk holds; `extra` adds the `cv.issue` rows of fetched volumes that
# never became canonical rows (7 of them today). `read` is the shelf's read marks.
TARGETS_SQL = """
with shelf as (
    select ci.id as canonical_issue_id,
           ci.cv_issue_id,
           r.read_at
    from canonical_issue ci
    join issue_crosswalk ic
        on ic.cv_issue_id = ci.cv_issue_id and ic.orphaned_at is null
    left join user_issue_read r on r.canonical_issue_id = ci.id
),
extra as (
    select null::bigint as canonical_issue_id,
           i.cv_issue_id,
           null::date as read_at
    from cv.issue i
    where not exists (
        select 1 from canonical_issue ci where ci.cv_issue_id = i.cv_issue_id
    )
),
targets as (
    select * from shelf
    union all
    select * from extra
)
select t.canonical_issue_id,
       t.cv_issue_id,
       t.read_at,
       coalesce(cs.name, v.name, '') as series_name,
       coalesce(gi.number, '') as issue_number,
       (f.target_id is not null) as fetched,
       coalesce(d.attempts, 0) as failures,
       d.reason,
       (d.retry_after is not null and d.retry_after > %(now)s) as cooling
from targets t
left join canonical_issue ci on ci.id = t.canonical_issue_id
left join canonical_series cs on cs.id = ci.canonical_series_id
left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
left join cv.issue cvi on cvi.cv_issue_id = t.cv_issue_id
left join cv.volume v on v.cv_volume_id = cvi.cv_volume_id
left join cv.credit_fetch f
    on f.kind = 'issue' and f.target_id = t.cv_issue_id
left join cv.deep_failure d on d.cv_issue_id = t.cv_issue_id
"""

SCOPE_FILTER = {
    "read": "and t.read_at is not null",
    "shelf": "and t.canonical_issue_id is not null",
    "all": "",
}


@dataclass(frozen=True, slots=True)
class DeepTarget:
    cv_issue_id: int
    canonical_issue_id: int | None
    series_name: str
    issue_number: str
    read_at: date | None
    failures: int

    def as_dict(self) -> dict[str, object]:
        return {
            "cv_issue_id": self.cv_issue_id,
            "canonical_issue_id": self.canonical_issue_id,
            "series_name": self.series_name,
            "issue_number": self.issue_number,
            "read_at": self.read_at.isoformat() if self.read_at else None,
            "previous_failures": self.failures,
        }


def spacing_seconds(
    limit: int = HOURLY_LIMIT, interval: float = DEFAULT_INTERVAL
) -> float:
    """Seconds between calls: never faster than the budget allows.

    `interval` can slow a run down; it cannot speed one past `3600 / limit`, which
    is 18 s at the 200-an-hour ceiling.
    """
    if limit <= 0:
        raise ValueError("limit must be positive")
    return max(float(interval), 3600.0 / limit)


def eta_seconds(calls: int, spacing: float) -> float:
    """How long `calls` take at `spacing`, in seconds."""
    return max(0, int(calls)) * float(spacing)


def format_eta(seconds: float) -> str:
    """`3h 46m`, `18m 6s`, `4d 2h` — a number a person can act on."""
    total = int(round(seconds))
    if total <= 0:
        return "0s"
    days, rest = divmod(total, 86_400)
    hours, rest = divmod(rest, 3_600)
    minutes, secs = divmod(rest, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


@dataclass
class DeepPlan:
    scope: str
    queued: int
    targets: list[DeepTarget] = field(default_factory=list)
    read_total: int = 0
    read_done: int = 0
    shelf_total: int = 0
    shelf_done: int = 0
    all_total: int = 0
    all_done: int = 0
    cooling: int = 0
    limit: int | None = None
    hourly_used: int = 0
    hourly_limit: int = HOURLY_LIMIT
    spacing: float = DEFAULT_INTERVAL
    retry_minutes: float = DEFAULT_RETRY_MINUTES

    @property
    def planned_calls(self) -> int:
        return len(self.targets)

    @property
    def eta(self) -> float:
        return eta_seconds(self.planned_calls, self.spacing)

    def as_dict(self) -> dict[str, object]:
        return {
            "scope": self.scope,
            "queued": self.queued,
            "planned_calls": self.planned_calls,
            "limit": self.limit,
            "eta_seconds": int(self.eta),
            "eta": format_eta(self.eta),
            "seconds_between_calls": round(self.spacing, 1),
            "hourly_limit": self.hourly_limit,
            "hourly_used": self.hourly_used,
            "read_issues": self.read_total,
            "read_issues_fetched": self.read_done,
            "shelf_issues": self.shelf_total,
            "shelf_issues_fetched": self.shelf_done,
            "known_issues": self.all_total,
            "known_issues_fetched": self.all_done,
            "cooling_down": self.cooling,
            "retry_after_minutes": self.retry_minutes,
        }


def plan_deep(
    conn: psycopg.Connection,
    scope: str,
    limit: int | None = None,
    *,
    now: datetime | None = None,
    spacing: float = DEFAULT_INTERVAL,
    hourly_used: int = 0,
    hourly_limit: int = HOURLY_LIMIT,
    retry_minutes: float = DEFAULT_RETRY_MINUTES,
) -> DeepPlan:
    """What the deep fetch would do: the counts, then the rows up to `limit`."""
    if scope not in SCOPES:
        raise ValueError(f"scope must be one of {', '.join(SCOPES)}")
    moment = now or datetime.now(UTC)
    params = {"now": moment}
    with conn.cursor() as cur:
        cur.execute(
            f"""
            with counted as (
                {TARGETS_SQL}
            )
            select
                count(*) filter (where read_at is not null) as read_total,
                count(*) filter (
                    where read_at is not null and fetched
                ) as read_done,
                count(*) filter (
                    where canonical_issue_id is not null
                ) as shelf_total,
                count(*) filter (
                    where canonical_issue_id is not null and fetched
                ) as shelf_done,
                count(*) as all_total,
                count(*) filter (where fetched) as all_done,
                count(*) filter (
                    where not fetched and cooling
                ) as cooling,
                count(*) filter (
                    where not fetched and not cooling {SCOPE_FILTER[scope]}
                ) as queued
            from counted t
            """,
            params,
        )
        row = cur.fetchone()

        cur.execute(
            f"""
            select t.cv_issue_id,
                   t.canonical_issue_id,
                   t.series_name,
                   t.issue_number,
                   t.read_at,
                   t.failures
            from ({TARGETS_SQL}) t
            where not t.fetched
              and not t.cooling
              {SCOPE_FILTER[scope]}
            order by (t.read_at is null), t.read_at,
                     t.canonical_issue_id nulls last, t.cv_issue_id
            {"limit %(limit)s" if limit is not None else ""}
            """,
            {**params, "limit": limit},
        )
        targets = [
            DeepTarget(
                cv_issue_id=item[0],
                canonical_issue_id=item[1],
                series_name=item[2],
                issue_number=item[3],
                read_at=item[4],
                failures=item[5],
            )
            for item in cur.fetchall()
        ]

    return DeepPlan(
        scope=scope,
        queued=row[7],
        targets=targets,
        read_total=row[0],
        read_done=row[1],
        shelf_total=row[2],
        shelf_done=row[3],
        all_total=row[4],
        all_done=row[5],
        cooling=row[6],
        limit=limit,
        hourly_used=hourly_used,
        hourly_limit=hourly_limit,
        spacing=spacing,
        retry_minutes=retry_minutes,
    )


@dataclass
class DeepTotals:
    planned_calls: int = 0
    fetched: int = 0
    failed: int = 0
    not_attempted: int = 0
    characters_seen: int = 0
    issue_character_rows: int = 0
    people_seen: int = 0
    issue_person_rows: int = 0
    calls_made: int = 0
    stopped: str | None = None
    failures: list[tuple[int, str]] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "planned_calls": self.planned_calls,
            "issues_fetched": self.fetched,
            "issues_failed": self.failed,
            "issues_not_attempted": self.not_attempted,
            "characters_seen": self.characters_seen,
            "issue_character_rows": self.issue_character_rows,
            "people_seen": self.people_seen,
            "issue_person_rows": self.issue_person_rows,
            "calls_made": self.calls_made,
            "stopped": self.stopped,
            "failures": [
                {"cv_issue_id": issue_id, "reason": reason}
                for issue_id, reason in self.failures
            ],
        }


def record_failure(
    conn: psycopg.Connection,
    cv_issue_id: int,
    reason: str,
    retry_minutes: float = DEFAULT_RETRY_MINUTES,
    now: datetime | None = None,
) -> None:
    """Remember why an issue failed and when to try it again."""
    moment = now or datetime.now(UTC)
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "insert into cv.deep_failure "
            "(cv_issue_id, attempts, reason, retry_after) "
            "values (%s, 1, %s, %s) "
            "on conflict (cv_issue_id) do update set "
            "attempts = cv.deep_failure.attempts + 1, "
            "reason = excluded.reason, "
            "last_failed_at = now(), "
            "retry_after = excluded.retry_after",
            (cv_issue_id, reason, moment + timedelta(minutes=retry_minutes)),
        )


def clear_failure(conn: psycopg.Connection, cv_issue_id: int) -> None:
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "delete from cv.deep_failure where cv_issue_id = %s", (cv_issue_id,)
        )


def run_deep(
    conn: psycopg.Connection,
    source: CreditSource,
    plan: DeepPlan,
    *,
    spacing: float | None = None,
    sleep=None,
    progress=print,
) -> DeepTotals:
    """Fetch the plan's pages, one at a time, keeping what arrived.

    A failure is recorded and the run moves on; only the budget stops the run,
    because that is the one thing waiting will not fix. Everything already stored
    stays stored: each page commits on its own and `store_issue_credits` marks the
    issue in the same transaction that writes its credits.
    """
    import time as _time

    pause = sleep or _time.sleep
    gap = spacing if spacing is not None else plan.spacing
    totals = DeepTotals(planned_calls=len(plan.targets))
    processed = 0
    for index, target in enumerate(plan.targets):
        processed = index
        if gap:
            pause(gap)
        try:
            page = source.issue_credits(target.cv_issue_id)
        except BudgetExceeded as exc:
            totals.stopped = str(exc)
            processed = index
            break
        except ComicVineError as exc:
            reason = str(exc)
            record_failure(
                conn, target.cv_issue_id, reason, retry_minutes=plan.retry_minutes
            )
            totals.failed += 1
            totals.failures.append((target.cv_issue_id, reason))
            progress(
                f"issue {target.cv_issue_id}: failed ({reason})",
                file=sys.stderr,
                flush=True,
            )
            processed = index + 1
            continue
        written = store_issue_credits(conn, page)
        clear_failure(conn, target.cv_issue_id)
        conn.commit()
        totals.fetched += 1
        totals.calls_made += 1
        totals.characters_seen += len(page.characters)
        totals.people_seen += len(page.people)
        totals.issue_character_rows += written["rows_inserted"]
        totals.issue_person_rows += written["person_rows_inserted"]
        processed = index + 1
        if totals.fetched % 25 == 0:
            progress(
                f"{totals.fetched} fetched of {totals.planned_calls} planned",
                file=sys.stderr,
                flush=True,
            )
    totals.not_attempted = max(0, len(plan.targets) - processed)
    return totals


def read_coverage(conn: psycopg.Connection) -> dict[str, int]:
    """How much of the read collection the deep fetch has reached.

    Counted over the read marks in `user_issue_read` (794), split by whether the
    issue is on the shelf at all: one read mark points at an issue the live
    crosswalk does not hold, and the queue cannot plan it.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            with reads as (
                select ci.cv_issue_id,
                       exists (
                           select 1 from issue_crosswalk ic
                           where ic.cv_issue_id = ci.cv_issue_id
                             and ic.orphaned_at is null
                       ) as on_shelf,
                       exists (
                           select 1 from cv.credit_fetch f
                           where f.kind = 'issue' and f.target_id = ci.cv_issue_id
                       ) as deep_fetched,
                       exists (
                           select 1 from cv.issue_character x
                           where x.cv_issue_id = ci.cv_issue_id
                       ) as has_characters,
                       exists (
                           select 1 from cv.issue_person x
                           where x.cv_issue_id = ci.cv_issue_id
                       ) as has_creators
                from user_issue_read r
                join canonical_issue ci on ci.id = r.canonical_issue_id
            )
            select
                count(*) as read_marks,
                count(*) filter (where on_shelf) as read_issues_on_shelf,
                count(*) filter (where on_shelf and deep_fetched) as deep_fetched,
                count(*) filter (
                    where on_shelf and has_characters
                ) as with_character_credits,
                count(*) filter (
                    where on_shelf and has_creators
                ) as with_creator_roles,
                count(*) filter (where on_shelf and not deep_fetched) as still_queued
            from reads
            """
        )
        keys = [description.name for description in cur.description]
        return dict(zip(keys, cur.fetchone(), strict=True))


def _print(payload: dict[str, object]) -> None:
    print(json.dumps(payload, sort_keys=True), flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Deep-fetch ComicVine credit pages, read issues first."
    )
    parser.add_argument("--scope", choices=SCOPES, default="read")
    parser.add_argument(
        "--limit", type=int, default=None, help="only plan the first N issues"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the queue, the limit and the ETA; make no request",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true", help="call the real API")
    mode.add_argument("--recorded", type=Path, help="recorded pages, offline")
    parser.add_argument(
        "--interval",
        type=float,
        default=DEFAULT_INTERVAL,
        help="seconds between calls (never below 3600 / the hourly limit)",
    )
    parser.add_argument(
        "--no-pace",
        action="store_true",
        help="do not space calls; the rolling-hour budget still applies",
    )
    parser.add_argument(
        "--no-wait",
        action="store_true",
        help="stop when the rolling hour is full instead of sleeping",
    )
    parser.add_argument(
        "--retry-after-minutes",
        type=float,
        default=DEFAULT_RETRY_MINUTES,
        help="how long a failed issue waits before it is planned again",
    )
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    if not args.dry_run and not args.live and not args.recorded:
        print("pass --dry-run, --live or --recorded", file=sys.stderr)
        return 2

    gap = 0.0 if args.no_pace else spacing_seconds(HOURLY_LIMIT, args.interval)

    with psycopg.connect(url) as conn:
        probe = RequestBudget(conn)
        plan = plan_deep(
            conn,
            args.scope,
            args.limit,
            spacing=gap or DEFAULT_INTERVAL,
            hourly_used=probe.hourly_count(),
            hourly_limit=probe.limit,
            retry_minutes=args.retry_after_minutes,
        )
        _print({"event": "plan", **plan.as_dict()})

        if args.dry_run:
            _print({"event": "dry-run", **read_coverage(conn)})
            return 0

        if args.live:
            api_key = os.environ.get("COMICVINE_API_KEY")
            if not api_key:
                print("COMICVINE_API_KEY is not set", file=sys.stderr)
                return 2
            budget = RequestBudget(conn, wait_on_limit=not args.no_wait)
            client = ComicVineClient(api_key, budget=budget)
        else:
            if not args.recorded or not args.recorded.exists():
                print(f"missing recorded file: {args.recorded}", file=sys.stderr)
                return 2
            transport = RecordedKeyedTransport.from_file(args.recorded)
            client = ComicVineClient("recorded", transport=transport)
            # A replay fetches only the pages the fixture holds: an unrecorded
            # resource answers with an empty page, and storing that would mark an
            # issue as fetched with no credits at all.
            recorded = set(transport.pages)
            covered = [
                target
                for target in plan.targets
                if f"issue/4000-{target.cv_issue_id}" in recorded
            ]
            _print(
                {
                    "event": "recorded",
                    "planned_calls": len(plan.targets),
                    "recorded_calls": len(covered),
                }
            )
            plan.targets = covered

        source = CreditSource(client)
        try:
            totals = run_deep(
                conn, source, plan, spacing=gap, sleep=None if gap else (lambda _s: None)
            )
        except KeyboardInterrupt:
            # Everything stored so far is committed page by page, so there is
            # nothing to clean up: the next run plans the remainder.
            _print({"event": "interrupted", **read_coverage(conn)})
            return 130
        except ComicVineError as exc:
            print(exc, file=sys.stderr)
            return 2

        result = totals.as_dict()
        result["event"] = "done"
        result["plan"] = plan.as_dict()
        result["coverage"] = read_coverage(conn)
        after = plan_deep(conn, args.scope, retry_minutes=args.retry_after_minutes)
        result["still_queued"] = after.queued
        result["cooling_down"] = after.cooling
        if isinstance(client.budget, RequestBudget):
            result["requests_this_hour"] = client.budget.hourly_count()
        _print(result)
        return 0 if totals.stopped is None else 3


if __name__ == "__main__":
    raise SystemExit(main())
