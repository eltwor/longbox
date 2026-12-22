"""Fetch queue: an id-batch refresh of owned volumes, then an issue diff.

ComicVine ignores `filter=publisher`, so tier 1 asks for owned volume ids directly."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

import psycopg
from dotenv import load_dotenv

from longbox.comicvine.client import ComicVineClient, ComicVineError, RequestBudget

ROOT = Path(__file__).resolve().parents[3]
STALENESS_WINDOW = timedelta(hours=24)
VOLUME_FIELDS = "id,name,publisher,count_of_issues,last_issue,date_last_updated"
ID_BATCH = 50


@dataclass(frozen=True, slots=True)
class VolumeMeta:
    cv_volume_id: int
    name: str
    cv_publisher_id: int
    publisher_name: str
    count_of_issues: int
    last_issue_id: int | None
    date_last_updated: datetime | None


@dataclass(frozen=True, slots=True)
class OwnedVolume:
    cv_volume_id: int
    gcd_series_id: int
    name: str


@dataclass(frozen=True, slots=True)
class QueueItem:
    cv_volume_id: int
    gcd_series_id: int
    name: str
    reasons: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "cv_volume_id": self.cv_volume_id,
            "gcd_series_id": self.gcd_series_id,
            "name": self.name,
            "reasons": list(self.reasons),
        }


@dataclass(slots=True)
class QueueReport:
    staleness_hours: float
    registered: int
    unbootstrapped: int
    refreshed: bool
    queue: list[QueueItem]

    def as_dict(self) -> dict[str, object]:
        return {
            "staleness_hours": self.staleness_hours,
            "registered": self.registered,
            "unbootstrapped": self.unbootstrapped,
            "refreshed": self.refreshed,
            "queue_size": len(self.queue),
            "queue": [item.as_dict() for item in self.queue],
        }


class VolumeSource(Protocol):
    def volumes_by_ids(self, ids: Sequence[int]) -> list[VolumeMeta]: ...


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def parse_volume(raw: dict) -> VolumeMeta:
    publisher = raw.get("publisher") or {}
    last_issue = raw.get("last_issue") or {}
    last_id = last_issue.get("id")
    return VolumeMeta(
        cv_volume_id=int(raw["id"]),
        name=str(raw.get("name") or ""),
        cv_publisher_id=int(publisher.get("id") or 0),
        publisher_name=str(publisher.get("name") or ""),
        count_of_issues=int(raw.get("count_of_issues") or 0),
        last_issue_id=int(last_id) if last_id else None,
        date_last_updated=_parse_time(raw.get("date_last_updated")),
    )


class LiveVolumeSource:
    """Owned volume metadata in id batches; never a publisher query."""

    def __init__(self, client: ComicVineClient, page_size: int = 100) -> None:
        self.client = client
        self.page_size = page_size

    def volumes_by_ids(self, ids: Sequence[int]) -> list[VolumeMeta]:
        results: list[VolumeMeta] = []
        ordered = sorted(set(ids))
        for start in range(0, len(ordered), ID_BATCH):
            chunk = ordered[start : start + ID_BATCH]
            payload = self.client.get(
                "volumes/",
                {
                    "filter": "id:" + "|".join(str(item) for item in chunk),
                    "field_list": VOLUME_FIELDS,
                    "limit": self.page_size,
                    "offset": 0,
                },
            )
            results.extend(parse_volume(raw) for raw in payload.get("results") or [])
        return results


class RecordedVolumeSource:
    """Serve a recorded volume snapshot; never touches the network."""

    def __init__(self, volumes: Sequence[dict]) -> None:
        self.volumes = [parse_volume(raw) for raw in volumes]
        self.calls: list[tuple] = []

    @classmethod
    def from_file(cls, path: Path) -> RecordedVolumeSource:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return cls(payload.get("volumes") or [])

    def volumes_by_ids(self, ids: Sequence[int]) -> list[VolumeMeta]:
        wanted = set(ids)
        self.calls.append(("ids", tuple(sorted(wanted))))
        return sorted(
            (meta for meta in self.volumes if meta.cv_volume_id in wanted),
            key=lambda meta: meta.cv_volume_id,
        )


def load_owned(
    conn: psycopg.Connection, override: Sequence[OwnedVolume] | None = None
) -> list[OwnedVolume]:
    if override is not None:
        return sorted(override, key=lambda item: item.cv_volume_id)
    with conn.cursor() as cur:
        cur.execute(
            "select vc.cv_volume_id, min(vc.gcd_series_id), coalesce(v.name, '') "
            "from volume_crosswalk vc "
            "left join cv.volume v on v.cv_volume_id = vc.cv_volume_id "
            "where vc.orphaned_at is null "
            "group by vc.cv_volume_id, v.name order by vc.cv_volume_id"
        )
        rows = cur.fetchall()
    return [
        OwnedVolume(row[0], row[1], row[2] or f"CV volume {row[0]}") for row in rows
    ]


def load_owned_current(conn: psycopg.Connection) -> list[OwnedVolume]:
    """The owned volumes GCD still calls current, in the same shape as `load_owned`.

    `is_current` is GCD's editorial flag and exists only for linked series, so an
    unlinked volume is not in this list: the refresh is a claim that these series
    are still being published, and only the flag can make it.
    """
    with conn.cursor() as cur:
        cur.execute(
            "select vc.cv_volume_id, min(vc.gcd_series_id), coalesce(v.name, '') "
            "from volume_crosswalk vc "
            "join gcd.gcd_series gs on gs.id = vc.gcd_series_id "
            "left join cv.volume v on v.cv_volume_id = vc.cv_volume_id "
            "where vc.orphaned_at is null and coalesce(gs.is_current, 0) = 1 "
            "group by vc.cv_volume_id, v.name order by vc.cv_volume_id"
        )
        rows = cur.fetchall()
    return [
        OwnedVolume(row[0], row[1], row[2] or f"CV volume {row[0]}") for row in rows
    ]


def load_volumes(conn: psycopg.Connection, ids: Sequence[int]) -> dict[int, VolumeMeta]:
    if not ids:
        return {}
    with conn.cursor() as cur:
        cur.execute(
            "select cv_volume_id, name, cv_publisher_id, publisher_name, "
            "count_of_issues, last_issue_id, date_last_updated "
            "from cv.volume where cv_volume_id = any(%s)",
            (list(ids),),
        )
        rows = cur.fetchall()
    return {
        row[0]: VolumeMeta(
            cv_volume_id=row[0],
            name=row[1],
            cv_publisher_id=row[2],
            publisher_name=row[3],
            count_of_issues=row[4],
            last_issue_id=row[5],
            date_last_updated=row[6],
        )
        for row in rows
    }


def upsert_volumes(conn: psycopg.Connection, metas: Sequence[VolumeMeta]) -> None:
    with conn.transaction(), conn.cursor() as cur:
        for meta in sorted(metas, key=lambda item: item.cv_volume_id):
            cur.execute(
                "insert into cv.volume "
                "(cv_volume_id, name, cv_publisher_id, publisher_name, "
                " count_of_issues, last_issue_id, date_last_updated) "
                "values (%s, %s, %s, %s, %s, %s, %s) "
                "on conflict (cv_volume_id) do update set "
                "name = excluded.name, cv_publisher_id = excluded.cv_publisher_id, "
                "publisher_name = excluded.publisher_name, "
                "count_of_issues = excluded.count_of_issues, "
                "last_issue_id = excluded.last_issue_id, "
                "date_last_updated = excluded.date_last_updated",
                (
                    meta.cv_volume_id,
                    meta.name,
                    meta.cv_publisher_id,
                    meta.publisher_name,
                    meta.count_of_issues,
                    meta.last_issue_id,
                    meta.date_last_updated,
                ),
            )


def load_stored_issue_ids(
    conn: psycopg.Connection, volume_ids: Sequence[int]
) -> dict[int, set[int]]:
    if not volume_ids:
        return {}
    with conn.cursor() as cur:
        cur.execute(
            "select cv_volume_id, cv_issue_id from cv.issue where cv_volume_id = any(%s)",
            (list(volume_ids),),
        )
        rows = cur.fetchall()
    indexed: dict[int, set[int]] = {}
    for volume_id, issue_id in rows:
        indexed.setdefault(volume_id, set()).add(issue_id)
    return indexed


def queue_reasons(meta: VolumeMeta, issue_ids: set[int]) -> tuple[str, ...]:
    return reasons_for(meta.count_of_issues, meta.last_issue_id, issue_ids)


def reasons_for(
    count_of_issues: int, last_issue_id: int | None, issue_ids: set[int]
) -> tuple[str, ...]:
    """Why a volume's stored list is short of ComicVine's, stated two ways.

    One definition, two readers (D123): the refresh measures it against the metadata
    it just pulled, and the drain measures it against the metadata the refresh stored.
    """
    reasons = []
    if count_of_issues != len(issue_ids):
        reasons.append(f"count {len(issue_ids)}->{count_of_issues}")
    if last_issue_id is not None and last_issue_id not in issue_ids:
        reasons.append(f"last_issue {last_issue_id} not stored")
    return tuple(reasons)


def load_queue_state(conn: psycopg.Connection) -> datetime | None:
    with conn.cursor() as cur:
        cur.execute("select last_checked_at from cv.queue_state where singleton")
        row = cur.fetchone()
    return row[0] if row else None


def mark_checked(conn: psycopg.Connection, now: datetime) -> None:
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "update cv.queue_state set last_checked_at = %s where singleton",
            (now,),
        )


# Two credit entry kinds share the queue's memory, `cv.credit_fetch`: one row per
# volume or issue whose page was actually fetched. The queue is the plan; the row
# is the proof, so a later run resumes where this one stopped instead of
# re-spending budget on pages already stored.

CREDIT_VOLUME = "volume"
CREDIT_ISSUE = "issue"


@dataclass(frozen=True, slots=True)
class VolumeCharacterCall:
    cv_volume_id: int
    name: str

    def as_dict(self) -> dict[str, object]:
        return {"cv_volume_id": self.cv_volume_id, "name": self.name}


@dataclass(frozen=True, slots=True)
class IssueCreditCall:
    cv_issue_id: int
    canonical_issue_id: int
    series_name: str
    issue_number: str
    gcd_covered: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "cv_issue_id": self.cv_issue_id,
            "canonical_issue_id": self.canonical_issue_id,
            "series_name": self.series_name,
            "issue_number": self.issue_number,
            "gcd_covered": self.gcd_covered,
        }


@dataclass(slots=True)
class CharacterPlan:
    volume_calls: list[VolumeCharacterCall] = field(default_factory=list)
    issue_calls: list[IssueCreditCall] = field(default_factory=list)
    volumes_done: int = 0
    issues_done: int = 0

    @property
    def calls(self) -> int:
        return len(self.volume_calls) + len(self.issue_calls)

    def as_dict(self) -> dict[str, object]:
        after_gcd = sum(1 for call in self.issue_calls if call.gcd_covered)
        return {
            "volume_calls": len(self.volume_calls),
            "issue_calls": len(self.issue_calls),
            "issue_calls_without_gcd_coverage": len(self.issue_calls) - after_gcd,
            "issue_calls_with_gcd_coverage": after_gcd,
            "volumes_already_fetched": self.volumes_done,
            "issues_already_fetched": self.issues_done,
            "planned_calls": self.calls,
        }


def mark_credit_fetched(
    conn: psycopg.Connection, kind: str, target_id: int, credits: int
) -> None:
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "insert into cv.credit_fetch (kind, target_id, credits) "
            "values (%s, %s, %s) "
            "on conflict (kind, target_id) do update set "
            "credits = excluded.credits, fetched_at = now()",
            (kind, target_id, credits),
        )


def plan_volume_details(
    conn: psycopg.Connection, cv_volume_id: int
) -> list[int]:
    """One queue entry per issue of this volume whose detail page is not stored.

    D14's plan, in the same vocabulary as the rest of this module: the queue *is*
    the set of issues without a `cv.credit_fetch` row, so planning writes nothing and
    a second click plans only what the first one left. The order is the volume's own
    reading order, so a partial pass covers the front of the run.

    D118: the run is the same two populations the volume page lists — the canonical
    rows of the volume's series, plus its `cv.issue` rows that no canonical row covers
    — because a shelf issue's ComicVine id comes from the crosswalk as well as from a
    fetched page. A page is fetched by id (that is what `cv.deep_failure` is keyed on),
    so the run a page shows and the run a click plans are one set. The API's
    `volumes.RUN_IDS_SQL` states the same set; this module cannot import it.
    """
    with conn.cursor() as cur:
        cur.execute(
            "with run as ("
            "    select ci.cv_issue_id as cv_issue_id,"
            "           coalesce(i.issue_number, gi.number, '') as issue_number "
            "    from canonical_issue ci "
            "    join canonical_series cs on cs.id = ci.canonical_series_id "
            "    left join cv.issue i on i.cv_issue_id = ci.cv_issue_id "
            "    left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id "
            "    where cs.cv_volume_id = %s and ci.cv_issue_id is not null "
            "    union "
            "    select i.cv_issue_id, i.issue_number "
            "    from cv.issue i "
            "    where i.cv_volume_id = %s "
            "      and not exists ("
            "          select 1 from canonical_issue inrun "
            "          join canonical_series cs on cs.id = inrun.canonical_series_id "
            "          where inrun.cv_issue_id = i.cv_issue_id "
            "            and cs.cv_volume_id = %s"
            "      )"
            ") "
            "select r.cv_issue_id "
            "from run r "
            "where not exists ("
            "    select 1 from cv.credit_fetch f "
            "    where f.kind = %s and f.target_id = r.cv_issue_id"
            ") "
            "order by "
            "    case when r.issue_number ~ '^[0-9]' then 0 else 1 end, "
            "    nullif(substring(r.issue_number from '^[0-9]+'), '')::numeric, "
            "    lower(r.issue_number), r.cv_issue_id",
            (cv_volume_id, cv_volume_id, cv_volume_id, CREDIT_ISSUE),
        )
        return [row[0] for row in cur.fetchall()]


def plan_character_backfill(
    conn: psycopg.Connection,
    volume_ids: Sequence[int] | None = None,
    issue_ids: Sequence[int] | None = None,
) -> CharacterPlan:
    """What still needs a ComicVine call, and in which order.

    Volumes first: one call each. Issues follow, and issues with no GCD character
    coverage come before the ones GCD already describes, because those are the
    rows that gain something from the call.
    """
    plan = CharacterPlan()
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from cv.credit_fetch where kind = %s", (CREDIT_VOLUME,)
        )
        plan.volumes_done = cur.fetchone()[0]
        cur.execute(
            "select count(*) from cv.credit_fetch where kind = %s", (CREDIT_ISSUE,)
        )
        plan.issues_done = cur.fetchone()[0]

        cur.execute(
            """
            select vc.cv_volume_id, coalesce(max(v.name), '') as name
            from volume_crosswalk vc
            left join cv.volume v on v.cv_volume_id = vc.cv_volume_id
            where vc.orphaned_at is null
              and (%s::bigint[] is null or vc.cv_volume_id = any(%s::bigint[]))
              and not exists (
                  select 1 from cv.credit_fetch f
                  where f.kind = %s and f.target_id = vc.cv_volume_id
              )
            group by vc.cv_volume_id
            order by vc.cv_volume_id
            """,
            (
                list(volume_ids) if volume_ids is not None else None,
                list(volume_ids) if volume_ids is not None else None,
                CREDIT_VOLUME,
            ),
        )
        plan.volume_calls = [
            VolumeCharacterCall(
                cv_volume_id=row[0], name=row[1] or f"CV volume {row[0]}"
            )
            for row in cur.fetchall()
        ]

        cur.execute(
            """
            select ci.cv_issue_id,
                   ci.id,
                   coalesce(cs.name, ''),
                   coalesce(gi.number, ''),
                   exists (
                       select 1 from character_issue chi
                       where chi.gcd_issue_id = ci.gcd_issue_id
                   ) as gcd_covered
            from issue_crosswalk ic
            join canonical_issue ci on ci.cv_issue_id = ic.cv_issue_id
            left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
            left join canonical_series cs on cs.id = ci.canonical_series_id
            where ic.orphaned_at is null
              and (%s::bigint[] is null or ci.cv_issue_id = any(%s::bigint[]))
              and not exists (
                  select 1 from cv.credit_fetch f
                  where f.kind = %s and f.target_id = ci.cv_issue_id
              )
            order by gcd_covered, cs.name, ci.id
            """,
            (
                list(issue_ids) if issue_ids is not None else None,
                list(issue_ids) if issue_ids is not None else None,
                CREDIT_ISSUE,
            ),
        )
        plan.issue_calls = [
            IssueCreditCall(
                cv_issue_id=row[0],
                canonical_issue_id=row[1],
                series_name=row[2],
                issue_number=row[3],
                gcd_covered=row[4],
            )
            for row in cur.fetchall()
        ]
    return plan


def run_queue(
    conn: psycopg.Connection,
    source: VolumeSource,
    now: datetime,
    staleness: timedelta = STALENESS_WINDOW,
    owned: Sequence[OwnedVolume] | None = None,
) -> QueueReport:
    now = now.astimezone(UTC)
    owned_list = load_owned(conn, owned)
    owned_ids = {item.cv_volume_id for item in owned_list}
    last_checked = load_queue_state(conn)
    if last_checked is not None and now - last_checked < staleness:
        return QueueReport(
            staleness_hours=staleness.total_seconds() / 3600,
            registered=0,
            unbootstrapped=0,
            refreshed=False,
            queue=[],
        )

    stored = load_volumes(conn, sorted(owned_ids))
    issue_ids = load_stored_issue_ids(conn, sorted(owned_ids))
    fetched = {
        meta.cv_volume_id: meta for meta in source.volumes_by_ids(sorted(owned_ids))
    }
    upsert_volumes(conn, list(fetched.values()))
    mark_checked(conn, now)

    owner_by_id = {item.cv_volume_id: item for item in owned_list}
    queue: list[QueueItem] = []
    for volume_id in sorted(fetched):
        meta = fetched[volume_id]
        rows = issue_ids.get(volume_id, set())
        if meta.count_of_issues > 0 and not rows:
            reasons: tuple[str, ...] = ("never fetched",)
        else:
            reasons = queue_reasons(meta, rows)
        if not reasons:
            continue
        stored_meta = stored.get(volume_id)
        name = meta.name or (stored_meta.name if stored_meta else "")
        queue.append(
            QueueItem(
                cv_volume_id=volume_id,
                gcd_series_id=owner_by_id[volume_id].gcd_series_id,
                name=name or f"CV volume {volume_id}",
                reasons=reasons,
            )
        )

    return QueueReport(
        staleness_hours=staleness.total_seconds() / 3600,
        registered=len(set(fetched) - set(stored)),
        unbootstrapped=len(owned_ids - set(fetched)),
        refreshed=True,
        queue=queue,
    )


def queued_from_stored_metadata(
    conn: psycopg.Connection, only: str = "current"
) -> list[QueueItem]:
    """D123: the queue as the *stored* metadata states it — no ComicVine call.

    The refresh pulls volume metadata and leaves it in `cv.volume`; this reads that
    back and asks the same question tier 2 asks (`reasons_for`), so the rows the page
    was told about and the rows the drain will pull cannot disagree — and the button
    costs nothing to ask. It is a re-read, never a re-fetch: nothing here opens a
    socket, so `cv.request_log` cannot move.

    `only` is the refresh's own scope (`current` for the ongoing shelf, `all` for
    everything owned), so a drain of the chips the page showed pulls those chips and
    not a wider set the reader never saw.
    """
    owned = load_owned_current(conn) if only == "current" else load_owned(conn)
    owner = {item.cv_volume_id: item for item in owned}
    ids = sorted(owner)
    metas = load_volumes(conn, ids)
    stored = load_stored_issue_ids(conn, ids)
    queue: list[QueueItem] = []
    for volume_id in sorted(metas):
        meta = metas[volume_id]
        rows = stored.get(volume_id, set())
        if meta.count_of_issues > 0 and not rows:
            reasons: tuple[str, ...] = ("never fetched",)
        else:
            reasons = queue_reasons(meta, rows)
        if not reasons:
            continue
        queue.append(
            QueueItem(
                cv_volume_id=volume_id,
                gcd_series_id=owner[volume_id].gcd_series_id,
                name=meta.name or f"CV volume {volume_id}",
                reasons=reasons,
            )
        )
    return queue


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compute the ComicVine fetch queue.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true", help="call the real API")
    mode.add_argument("--recorded", type=Path, help="recorded volume fixture, offline")
    parser.add_argument("--now", help="ISO timestamp for a deterministic run")
    parser.add_argument("--staleness-hours", type=float, default=24.0)
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    now = datetime.fromisoformat(args.now) if args.now else datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    staleness = timedelta(hours=args.staleness_hours)

    with psycopg.connect(url) as conn:
        if args.live:
            api_key = os.environ.get("COMICVINE_API_KEY")
            if not api_key:
                print("COMICVINE_API_KEY is not set", file=sys.stderr)
                return 2
            budget = RequestBudget(conn)
            source: VolumeSource = LiveVolumeSource(
                ComicVineClient(api_key, budget=budget)
            )

            def request_count() -> int:
                return budget.logged

        else:
            if not args.recorded or not args.recorded.exists():
                print(f"missing recorded file: {args.recorded}", file=sys.stderr)
                return 2
            recorded = RecordedVolumeSource.from_file(args.recorded)
            source = recorded

            def request_count() -> int:
                return len(recorded.calls)

        try:
            report = run_queue(conn, source, now, staleness=staleness)
        except ComicVineError as exc:
            print(exc, file=sys.stderr)
            return 2
        payload = report.as_dict()
        payload["requests"] = request_count()
        print(json.dumps(payload, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
