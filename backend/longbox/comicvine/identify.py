"""Name every read issue, even one no volume fetch has ever listed (D24).

One `/issue/4000-Y/` call per unidentifiable read, budgeted like any other."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import psycopg
from dotenv import load_dotenv

from longbox.comicvine.client import (
    BudgetExceeded,
    ComicVineClient,
    ComicVineError,
    ComicVineIssue,
    RecordedKeyedTransport,
    RequestBudget,
    fetch_issue,
)
from longbox.comicvine.deep import DEFAULT_INTERVAL, format_eta, spacing_seconds
from longbox.comicvine.queue import LiveVolumeSource, VolumeSource, upsert_volumes
from longbox.comicvine.store import store_issue

ROOT = Path(__file__).resolve().parents[3]

#: The reads that cannot name their own issue: a canonical issue with a read mark and
#: no `cv.issue` row. Oldest read first, so a bounded run fixes the part of the
#: History page the owner is most likely to look at.
MISSING_SQL = """
select ci.id,
       ci.cv_issue_id,
       coalesce(cs.name, ''),
       r.read_at
from user_issue_read r
join canonical_issue ci on ci.id = r.canonical_issue_id
left join canonical_series cs on cs.id = ci.canonical_series_id
where not exists (
    select 1 from cv.issue i where i.cv_issue_id = ci.cv_issue_id
)
order by r.read_at, ci.id
"""


@dataclass(frozen=True, slots=True)
class ReadTarget:
    canonical_issue_id: int
    cv_issue_id: int
    series_name: str
    read_at: date

    def as_dict(self) -> dict[str, object]:
        return {
            "canonical_issue_id": self.canonical_issue_id,
            "cv_issue_id": self.cv_issue_id,
            "series_name": self.series_name,
            "read_at": self.read_at.isoformat(),
        }


@dataclass
class IdentifyTotals:
    planned_calls: int = 0
    identified: int = 0
    linked: int = 0
    failed: int = 0
    failures: list[tuple[int, str]] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "planned_calls": self.planned_calls,
            "identified": self.identified,
            "linked": self.linked,
            "failed": self.failed,
            "failures": self.failures,
        }


def plan_identify(
    conn: psycopg.Connection, limit: int | None = None
) -> list[ReadTarget]:
    """The reads with no issue row of their own, oldest read first."""
    with conn.cursor() as cur:
        cur.execute(MISSING_SQL)
        rows = cur.fetchall()
    targets = [
        ReadTarget(
            canonical_issue_id=row[0],
            cv_issue_id=row[1],
            series_name=row[2],
            read_at=row[3],
        )
        for row in rows
    ]
    return targets[:limit] if limit is not None else targets


def pending(conn: psycopg.Connection) -> int:
    """How many reads are still unidentifiable, without planning them all."""
    with conn.cursor() as cur:
        cur.execute(f"select count(*) from ({MISSING_SQL}) t")
        return cur.fetchone()[0]


class IssueSource:
    """One issue page per call, through the one client (live or recorded)."""

    def __init__(self, client: ComicVineClient) -> None:
        self.client = client
        self.calls = 0

    def issue(self, cv_issue_id: int) -> ComicVineIssue:
        page = fetch_issue(self.client, cv_issue_id)
        self.calls += 1
        return page


def run_identify(
    conn: psycopg.Connection,
    source: IssueSource,
    targets: Sequence[ReadTarget],
    *,
    spacing: float = 0.0,
    sleep=time.sleep,
    on_step: Callable[[bool], None] | None = None,
) -> IdentifyTotals:
    """Fetch each target's own page and store it, one commit per issue.

    A failure is recorded and the run continues: one bad page should not cost the
    other nine. Each success commits on its own, so an interrupted run keeps what it
    stored and the next plan is exactly the remainder. `linked` counts the issues
    that also left "unknown series" for a name, which is the second half of the claim.

    `on_step` is called after every commit with whether the page was stored (D43's
    progress counter): the loop is the one place that knows an item is finished *and*
    committed, so it is the one place that can move a counter without lying.
    """
    totals = IdentifyTotals(planned_calls=len(targets))
    for index, target in enumerate(targets):
        stored = False
        try:
            page = source.issue(target.cv_issue_id)
        except ComicVineError as exc:
            totals.failed += 1
            totals.failures.append((target.cv_issue_id, str(exc)))
        else:
            before = _series_of(conn, target.canonical_issue_id)
            store_issue(conn, page)
            totals.identified += 1
            if before is None and _series_of(conn, target.canonical_issue_id) is not None:
                totals.linked += 1
            stored = True
        # One commit per issue, and not a savepoint: the lookups above open a
        # transaction, so without this the write would sit uncommitted until the
        # command's connection closed — the opposite of "an interrupted run keeps
        # everything it stored".
        conn.commit()
        if on_step is not None:
            on_step(stored)
        if spacing and index + 1 < len(targets):
            sleep(spacing)
    return totals


def _series_of(conn: psycopg.Connection, canonical_issue_id: int) -> int | None:
    with conn.cursor() as cur:
        cur.execute(
            "select canonical_series_id from canonical_issue where id = %s",
            (canonical_issue_id,),
        )
        row = cur.fetchone()
    return row[0] if row else None


def _print(payload: dict[str, object]) -> None:
    print(json.dumps(payload, sort_keys=True, default=str))


def read_issue_ids(conn: psycopg.Connection) -> list[int]:
    """The ComicVine ids of every issue the owner has read."""
    with conn.cursor() as cur:
        cur.execute(
            "select ci.cv_issue_id from canonical_issue ci "
            "join user_issue_read r on r.canonical_issue_id = ci.id "
            "order by ci.id"
        )
        return [row[0] for row in cur.fetchall()]


def volumes_without_rows(
    conn: psycopg.Connection, cv_issue_ids: Sequence[int]
) -> list[int]:
    """The volumes of these issues that no fetch has ever stored.

    A group is named from its volume, so an unlisted volume whose issue we just
    identified would still read "Unknown series" — one metadata call per volume,
    batched by the caller, names it.
    """
    if not cv_issue_ids:
        return []
    with conn.cursor() as cur:
        cur.execute(
            """
            select distinct i.cv_volume_id
            from cv.issue i
            where i.cv_issue_id = any(%s)
              and not exists (
                  select 1 from cv.volume v where v.cv_volume_id = i.cv_volume_id
              )
            order by i.cv_volume_id
            """,
            (list(cv_issue_ids),),
        )
        return [row[0] for row in cur.fetchall()]


def name_volumes(
    conn: psycopg.Connection, source: VolumeSource, cv_volume_ids: Sequence[int]
) -> int:
    """Store the volumes' own rows so their reads have somewhere to be named from."""
    metas = source.volumes_by_ids(list(cv_volume_ids))
    if metas:
        upsert_volumes(conn, metas)
    conn.commit()
    return len(metas)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Give every read issue its own ComicVine row, and its series."
    )
    parser.add_argument("--dry-run", action="store_true", help="plan and stop")
    parser.add_argument("--live", action="store_true", help="spend the real budget")
    parser.add_argument("--recorded", type=Path, help="replay a fixture instead")
    parser.add_argument("--limit", type=int, help="stop after this many issues")
    parser.add_argument("--gap", type=float, default=0.0, help="seconds between calls")
    parser.add_argument(
        "--no-wait",
        action="store_true",
        help="refuse rather than wait when the rolling hour is full",
    )
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    with psycopg.connect(url) as conn:
        probe = RequestBudget(conn)
        gap = spacing_seconds(interval=args.gap) if args.gap else DEFAULT_INTERVAL
        targets = plan_identify(conn, args.limit)
        unnamed = volumes_without_rows(conn, read_issue_ids(conn))
        _print(
            {
                "event": "plan",
                "queued": pending(conn),
                "targets": len(targets),
                "volumes_without_rows": len(unnamed),
                "hourly_used": probe.hourly_count(),
                "hourly_limit": probe.limit,
                "spacing_seconds": gap,
                "eta": format_eta(len(targets) * gap),
                "examples": [target.as_dict() for target in targets[:5]],
            }
        )
        if args.dry_run:
            return 0
        if not targets and not unnamed:
            return 0

        if args.live:
            api_key = os.environ.get("COMICVINE_API_KEY")
            if not api_key:
                print("COMICVINE_API_KEY is not set", file=sys.stderr)
                return 2
            budget = RequestBudget(conn, wait_on_limit=not args.no_wait)
            client = ComicVineClient(api_key, budget=budget)
            replay = False
        else:
            if not args.recorded or not args.recorded.exists():
                print(f"missing recorded file: {args.recorded}", file=sys.stderr)
                return 2
            transport = RecordedKeyedTransport.from_file(args.recorded)
            client = ComicVineClient("recorded", transport=transport)
            # A replay fetches only the pages the fixture holds: an unrecorded issue
            # answers with an empty page, and storing that would put a made-up row
            # in the catalogue.
            recorded = set(transport.pages)
            covered = [
                target
                for target in targets
                if f"issue/4000-{target.cv_issue_id}" in recorded
            ]
            _print(
                {
                    "event": "recorded",
                    "planned_calls": len(targets),
                    "recorded_calls": len(covered),
                }
            )
            targets = covered
            replay = True

        source = IssueSource(client)
        # A replay must not sit out the live pacing: its calls cost nothing.
        sleep = (lambda _seconds: None) if replay else time.sleep
        try:
            totals = run_identify(
                conn,
                source,
                targets,
                spacing=0.0 if replay else gap,
                sleep=sleep,
            )
        except BudgetExceeded as exc:
            _print({"event": "refused", "reason": str(exc)})
            return 3
        except ComicVineError as exc:
            print(exc, file=sys.stderr)
            return 2

        # D24: a group is named from its volume, so a volume nobody has fetched gets
        # its row too. One batched call for however many there are. A replay leaves
        # this alone: its fixture is about the issues, and a made-up volume name is
        # worse than none.
        named = 0
        if not replay and unnamed:
            try:
                named = name_volumes(conn, LiveVolumeSource(client), unnamed)
            except ComicVineError as exc:
                _print({"event": "volumes-failed", "reason": str(exc)})

        result = totals.as_dict()
        result["volumes_named"] = named
        result["event"] = "done"
        result["calls_made"] = source.calls
        result["still_missing"] = pending(conn)
        if isinstance(client.budget, RequestBudget):
            result["requests_this_hour"] = client.budget.hourly_count()
        _print(result)
        return 0 if totals.failed == 0 else 3


if __name__ == "__main__":
    raise SystemExit(main())
