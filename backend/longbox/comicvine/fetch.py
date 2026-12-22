"""Fetch ComicVine issues for one series or the whole owned shelf.

    python -m longbox.comicvine.fetch --cv-volume-id 166619 --live
    python -m longbox.comicvine.fetch --owned --live
    python -m longbox.comicvine.fetch --cv-volume-id 166619 --recorded fixtures/comicvine/demo.json

The live path is explicit. The owned path uses the same `/issues` call, prints
the planned call count first, and stops if the rolling hour cannot hold it.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

import psycopg
from dotenv import load_dotenv

from longbox.comicvine.client import (
    BudgetExceeded,
    ComicVineClient,
    ComicVineError,
    RecordedTransport,
    RecordingBudget,
    RequestBudget,
    fetch_volume_issues,
)
from longbox.comicvine.store import FetchSummary, store_issues

ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True, slots=True)
class OwnedFetch:
    cv_volume_id: int
    gcd_series_id: int
    count_of_issues: int


@dataclass
class BatchTotals:
    owned_volumes: int
    planned_calls: int
    volumes_fetched: int = 0
    issues_fetched: int = 0
    new_issues: int = 0
    updated_issues: int = 0
    new_statuses: int = 0
    covers: int = 0
    cover_sentinels: int = 0
    titles: int = 0
    requests: int = 0
    requests_this_hour: int = 0
    stopped: str | None = None
    extra: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "owned_volumes": self.owned_volumes,
            "planned_calls": self.planned_calls,
            "volumes_fetched": self.volumes_fetched,
            "issues_fetched": self.issues_fetched,
            "new_issues": self.new_issues,
            "updated_issues": self.updated_issues,
            "new_statuses": self.new_statuses,
            "covers": self.covers,
            "cover_sentinels": self.cover_sentinels,
            "titles": self.titles,
            "requests": self.requests,
            "requests_this_hour": self.requests_this_hour,
            "stopped": self.stopped,
            **self.extra,
        }


def resolve_gcd_series(conn: psycopg.Connection, cv_volume_id: int) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_series_id from volume_crosswalk "
            "where cv_volume_id = %s and orphaned_at is null "
            "order by gcd_series_id",
            (cv_volume_id,),
        )
        rows = cur.fetchall()
    if not rows:
        raise ComicVineError(
            f"CV volume {cv_volume_id} has no live volume crosswalk row"
        )
    if len(rows) > 1:
        raise ComicVineError(
            f"CV volume {cv_volume_id} maps to several GCD series; pass one explicitly"
        )
    return rows[0][0]


def fetch_series(
    conn: psycopg.Connection,
    client: ComicVineClient,
    cv_volume_id: int,
    gcd_series_id: int | None = None,
    page_size: int = 100,
    *,
    notify: bool = True,
) -> FetchSummary:
    resolved = gcd_series_id or resolve_gcd_series(conn, cv_volume_id)
    issues = fetch_volume_issues(client, cv_volume_id, page_size=page_size)
    return store_issues(conn, issues, resolved, notify=notify)


def owned_fetch_plan(conn: psycopg.Connection) -> list[OwnedFetch]:
    with conn.cursor() as cur:
        cur.execute("select count(*) from volume_crosswalk where orphaned_at is null")
        owned = cur.fetchone()[0]
        cur.execute(
            "select vc.cv_volume_id, min(vc.gcd_series_id), max(v.count_of_issues) "
            "from volume_crosswalk vc "
            "join cv.volume v on v.cv_volume_id = vc.cv_volume_id "
            "where vc.orphaned_at is null "
            "group by vc.cv_volume_id order by vc.cv_volume_id"
        )
        rows = cur.fetchall()
    if len(rows) != owned:
        raise ComicVineError(
            f"{owned - len(rows)} owned volumes have no cv.volume metadata; "
            "run the queue registration first"
        )
    return [OwnedFetch(row[0], row[1], row[2]) for row in rows]


def planned_calls(plan: list[OwnedFetch], page_size: int = 100) -> int:
    return sum(max(1, math.ceil(item.count_of_issues / page_size)) for item in plan)


def fetch_owned(
    conn: psycopg.Connection,
    client: ComicVineClient,
    budget: RequestBudget,
    plan: list[OwnedFetch],
    page_size: int = 100,
) -> BatchTotals:
    totals = BatchTotals(
        owned_volumes=len(plan), planned_calls=planned_calls(plan, page_size)
    )
    for item in plan:
        try:
            summary = fetch_series(
                conn,
                client,
                item.cv_volume_id,
                item.gcd_series_id,
                page_size=page_size,
            )
        except BudgetExceeded as exc:
            totals.stopped = str(exc)
            break
        totals.volumes_fetched += 1
        totals.issues_fetched += summary.fetched
        totals.new_issues += summary.new_issues
        totals.updated_issues += summary.updated_issues
        totals.new_statuses += summary.new_statuses
        totals.covers += summary.covers
        totals.cover_sentinels += summary.cover_sentinels
        totals.titles += summary.titles
        print(
            f"volume {item.cv_volume_id}: fetched={summary.fetched} "
            f"new={summary.new_issues} titles={summary.titles} "
            f"covers={summary.covers} sentinels={summary.cover_sentinels}",
            file=sys.stderr,
            flush=True,
        )
    totals.requests = budget.logged
    totals.requests_this_hour = budget.hourly_count()
    return totals


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch ComicVine issues.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--cv-volume-id", type=int)
    source.add_argument(
        "--owned",
        action="store_true",
        help="fetch every owned volume; one-off backfill",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true", help="call the real API")
    mode.add_argument("--recorded", type=Path, help="recorded page list, offline")
    parser.add_argument("--page-size", type=int, default=100)
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    with psycopg.connect(url) as conn:
        if args.live:
            api_key = os.environ.get("COMICVINE_API_KEY")
            if not api_key:
                print("COMICVINE_API_KEY is not set", file=sys.stderr)
                return 2
        else:
            if args.owned:
                print("--owned requires --live", file=sys.stderr)
                return 2
            if not args.recorded or not args.recorded.exists():
                print(f"missing recorded file: {args.recorded}", file=sys.stderr)
                return 2

        if args.owned:
            plan = owned_fetch_plan(conn)
            planned = planned_calls(plan, args.page_size)
            probe = RequestBudget(conn)
            used = probe.hourly_count()
            print(
                json.dumps(
                    {
                        "event": "plan",
                        "owned_volumes": len(plan),
                        "planned_calls": planned,
                        "hourly_used": used,
                        "hourly_limit": probe.limit,
                    },
                    sort_keys=True,
                ),
                flush=True,
            )
            if used + planned > probe.limit:
                print(
                    json.dumps(
                        {
                            "event": "stopped",
                            "reason": "planned calls exceed the hourly budget",
                            "planned_calls": planned,
                            "hourly_used": used,
                            "hourly_limit": probe.limit,
                        },
                        sort_keys=True,
                    ),
                    flush=True,
                )
                return 3
            budget = RequestBudget(conn, wait_on_limit=False, max_calls=planned)
            client = ComicVineClient(api_key, budget=budget)
            try:
                totals = fetch_owned(conn, client, budget, plan, args.page_size)
            except ComicVineError as exc:
                print(exc, file=sys.stderr)
                return 2
            payload = totals.as_dict()
            payload["event"] = "done"
            print(json.dumps(payload, sort_keys=True))
            return 0 if totals.stopped is None else 3

        if args.live:
            budget = RequestBudget(conn)
            client = ComicVineClient(api_key, budget=budget)
        else:
            budget = RecordingBudget()
            client = ComicVineClient(
                "recorded",
                transport=RecordedTransport.from_file(args.recorded),
                budget=budget,
            )

        try:
            summary = fetch_series(
                conn, client, args.cv_volume_id, page_size=args.page_size
            )
        except ComicVineError as exc:
            print(exc, file=sys.stderr)
            return 2

        requests_made = (
            budget.logged if isinstance(budget, RequestBudget) else len(budget.requests)
        )
        payload = summary.as_dict()
        payload["requests"] = requests_made
        if isinstance(budget, RequestBudget):
            payload["requests_this_hour"] = budget.hourly_count()
        print(json.dumps(payload, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
