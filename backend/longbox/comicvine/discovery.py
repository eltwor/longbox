"""Load the DC catalogue from one publisher call, then enrich it in batches.

Resumable with no cursor table: the queue is the stubs still unenriched."""

from __future__ import annotations

import argparse
import json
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
    RecordedDiscoveryTransport,
    RecordingBudget,
    RequestBudget,
)

ROOT = Path(__file__).resolve().parents[3]

DC_PUBLISHER_PATH = "publisher/4010-10/"
DC_PUBLISHER_ID = 10
STUB_FIELDS = "id,name,volumes"
VOLUME_FIELDS = (
    "id,name,count_of_issues,start_year,date_last_updated,"
    "first_issue,last_issue,image,publisher,deck,description"
)
BATCH_SIZE = 50


@dataclass(frozen=True, slots=True)
class CatalogStub:
    cv_volume_id: int
    name: str
    api_detail_url: str | None
    site_detail_url: str | None


@dataclass(frozen=True, slots=True)
class VolumeDetail:
    cv_volume_id: int
    name: str | None
    count_of_issues: int | None
    start_year: int | None
    date_last_updated: str | None
    first_issue_id: int | None
    last_issue_id: int | None
    cover_url: str | None
    deck: str | None
    #: D44: the long HTML description, one `<p>` per sentence group. The volume page
    #: prints its first paragraph; `deck` is the one-liner it printed before.
    description: str | None
    publisher_id: int | None
    publisher_name: str | None


@dataclass
class LoadTotals:
    stubs: int
    inserted: int
    existing: int
    catalogue: int
    calls: int
    #: D91: the ids this call added to the catalogue, in name order.
    #:
    #: The CLI reports counts, so `as_dict` leaves this out: 9,735 ids in a status line
    #: is not a report. The reload route is the caller that needs them — it enriches
    #: exactly these, in the same pass — and it reads the field, not the dict.
    new_ids: list[int] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "stubs": self.stubs,
            "inserted": self.inserted,
            "existing": self.existing,
            "catalogue": self.catalogue,
            "calls": self.calls,
        }


@dataclass
class EnrichTotals:
    planned_pages: int
    pages: int = 0
    volumes_enriched: int = 0
    volumes_seen: int = 0
    skipped: int = 0
    remaining: int = 0
    calls: int = 0
    stopped: str | None = None
    extra: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "planned_pages": self.planned_pages,
            "pages": self.pages,
            "volumes_enriched": self.volumes_enriched,
            "volumes_seen": self.volumes_seen,
            "skipped": self.skipped,
            "remaining": self.remaining,
            "calls": self.calls,
            "stopped": self.stopped,
            **self.extra,
        }


def _image_url(image: object) -> str | None:
    if not isinstance(image, dict):
        return None
    # The grid is 50 cards wide; the medium render is the right weight and every
    # ComicVine image carries it.
    for key in ("medium_url", "small_url", "super_url"):
        value = image.get(key)
        if isinstance(value, str) and value and "img_broken.png" not in value:
            return value
    return None


def _relation_id(value: object) -> int | None:
    if isinstance(value, dict):
        raw = value.get("id")
        if raw is not None:
            try:
                return int(raw)
            except (TypeError, ValueError):
                return None
    return None


def parse_stub(raw: dict) -> CatalogStub:
    name = raw.get("name")
    return CatalogStub(
        cv_volume_id=int(raw["id"]),
        name="" if name is None else str(name),
        api_detail_url=raw.get("api_detail_url") or None,
        site_detail_url=raw.get("site_detail_url") or None,
    )


def parse_volume_detail(raw: dict) -> VolumeDetail:
    publisher = raw.get("publisher")
    year = raw.get("start_year")
    return VolumeDetail(
        cv_volume_id=int(raw["id"]),
        name=raw.get("name") or None,
        count_of_issues=raw.get("count_of_issues"),
        start_year=int(year) if year not in (None, "") else None,
        date_last_updated=raw.get("date_last_updated") or None,
        first_issue_id=_relation_id(raw.get("first_issue")),
        last_issue_id=_relation_id(raw.get("last_issue")),
        cover_url=_image_url(raw.get("image")),
        deck=raw.get("deck") or None,
        description=raw.get("description") or None,
        publisher_id=_relation_id(publisher),
        publisher_name=(publisher or {}).get("name")
        if isinstance(publisher, dict)
        else None,
    )


def publisher_stubs(payload: dict) -> list[CatalogStub]:
    """Pull the volume stubs out of a publisher page.

    `results` is an object for this endpoint (`{id, name, volumes: [...]}`), but
    a list is accepted too so a stub-only fixture does not need the envelope.
    """
    results = payload.get("results")
    if isinstance(results, dict):
        raw = results.get("volumes") or []
    elif isinstance(results, list):
        raw = results
    else:
        raw = []
    return [parse_stub(item) for item in raw]


CATALOGUE_COUNT_SQL = "select count(*) from cv.catalog_volume"


def catalogue_size(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute(CATALOGUE_COUNT_SQL)
        return cur.fetchone()[0]


def existing_ids(conn: psycopg.Connection, ids: list[int]) -> set[int]:
    if not ids:
        return set()
    with conn.cursor() as cur:
        cur.execute(
            "select cv_volume_id from cv.catalog_volume where cv_volume_id = any(%s)",
            (ids,),
        )
        return {row[0] for row in cur.fetchall()}


def load_catalog(conn: psycopg.Connection, client: ComicVineClient) -> LoadTotals:
    payload = client.get(DC_PUBLISHER_PATH, {"field_list": STUB_FIELDS})
    stubs = publisher_stubs(payload)
    if not stubs:
        raise ComicVineError("the publisher page carried no volumes")

    known = existing_ids(conn, [stub.cv_volume_id for stub in stubs])
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            """
            insert into cv.catalog_volume
                (cv_volume_id, name, api_detail_url, site_detail_url, fetched_at)
            values (%s, %s, %s, %s, now())
            on conflict (cv_volume_id) do update
            set name = excluded.name,
                api_detail_url = excluded.api_detail_url,
                site_detail_url = excluded.site_detail_url,
                fetched_at = excluded.fetched_at
            where (cv.catalog_volume.name, cv.catalog_volume.api_detail_url,
                   cv.catalog_volume.site_detail_url)
                  is distinct from
                  (excluded.name, excluded.api_detail_url, excluded.site_detail_url)
            """,
            [
                (
                    stub.cv_volume_id,
                    stub.name,
                    stub.api_detail_url,
                    stub.site_detail_url,
                )
                for stub in stubs
            ],
        )
        cur.execute(CATALOGUE_COUNT_SQL)
        total = cur.fetchone()[0]

    fresh = [stub for stub in stubs if stub.cv_volume_id not in known]
    inserted = len(fresh)
    return LoadTotals(
        stubs=len(stubs),
        inserted=inserted,
        existing=len(stubs) - inserted,
        catalogue=total,
        # D91: name order, so the reload's enrich chunks are the same rows in the same
        # order on every click and a failure part-way through leaves a stated remainder.
        new_ids=sorted(stub.cv_volume_id for stub in fresh),
        calls=1,
    )


def pending_volume_ids(conn: psycopg.Connection, limit: int) -> list[int]:
    with conn.cursor() as cur:
        cur.execute(
            "select cv_volume_id from cv.catalog_volume "
            "where not enriched "
            "order by lower(name), cv_volume_id "
            "limit %s",
            (limit,),
        )
        return [row[0] for row in cur.fetchall()]


def remaining_unenriched(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.catalog_volume where not enriched")
        return cur.fetchone()[0]


CURRENT_SQL = """
select cv_volume_id, name, count_of_issues, start_year, date_last_updated,
       first_issue_id, last_issue_id, cover_url, deck, publisher_id,
       publisher_name, enriched, description
from cv.catalog_volume
where cv_volume_id = any(%s)
"""


def enrich_volumes(
    conn: psycopg.Connection, client: ComicVineClient, ids: list[int]
) -> tuple[int, int]:
    """Fetch one batch and store what changed. Returns (seen, updated)."""
    if not ids:
        return (0, 0)
    filter_value = "id:" + "|".join(str(value) for value in ids)
    payload = client.get(
        "volumes/",
        {
            "filter": filter_value,
            "field_list": VOLUME_FIELDS,
            "limit": BATCH_SIZE,
            "offset": 0,
        },
    )
    results = payload.get("results") or []
    details = [parse_volume_detail(raw) for raw in results if isinstance(raw, dict)]

    with conn.cursor() as cur:
        cur.execute(CURRENT_SQL, (ids,))
        current = {row[0]: row for row in cur.fetchall()}

    updates: list[tuple] = []
    for detail in details:
        row = current.get(detail.cv_volume_id)
        if row is None:
            # A volume the publisher page did not list; the catalogue is the
            # authority on what exists, so ignore rather than create a lone row.
            continue
        wanted = (
            detail.count_of_issues,
            detail.start_year,
            detail.date_last_updated,
            detail.first_issue_id,
            detail.last_issue_id,
            detail.cover_url,
            detail.deck,
            detail.publisher_id,
            detail.publisher_name,
            True,
            detail.description,
        )
        observed = (
            row[2],
            row[3],
            row[4],
            row[5],
            row[6],
            row[7],
            row[8],
            row[9],
            row[10],
            row[11],
            row[12],
        )
        if observed == wanted:
            continue
        updates.append((*wanted, detail.name or row[1], detail.cv_volume_id))

    if updates:
        with conn.transaction(), conn.cursor() as cur:
            cur.executemany(
                """
                update cv.catalog_volume
                set count_of_issues = %s,
                    start_year = %s,
                    date_last_updated = %s,
                    first_issue_id = %s,
                    last_issue_id = %s,
                    cover_url = %s,
                    deck = %s,
                    publisher_id = %s,
                    publisher_name = %s,
                    enriched = %s,
                    description = %s,
                    name = %s,
                    enriched_at = coalesce(enriched_at, now())
                where cv_volume_id = %s
                """,
                updates,
            )
    return (len(details), len(updates))


#: One volume's catalogue record. The detail endpoint, not `volumes/?filter=id:…`,
#: because a single id needs one document and the filter is the batch's shape.
VOLUME_DETAIL_PATH = "volume/4050-{}/"


def enrich_one(
    conn: psycopg.Connection, client: ComicVineClient, cv_volume_id: int
) -> bool:
    """Fetch one volume's catalogue record and store what it says.

    The owner-triggerable half of `--enrich`: one call, one row, the same columns
    the batch writes (cover, deck, counts, `enriched`), so a volume enriched this
    way is indistinguishable from one the pass reached. Returns whether a row was
    stored — a volume the catalogue does not hold is not created here, because the
    catalogue is the authority on what exists.
    """
    payload = client.get(
        VOLUME_DETAIL_PATH.format(cv_volume_id), {"field_list": VOLUME_FIELDS}
    )
    # The detail endpoint answers with "results" as one object; a list
    # endpoint's "results" is not a detail document and is refused here.
    raw = payload.get("results")
    if not isinstance(raw, dict):
        return False
    detail = parse_volume_detail(raw)
    if detail.cv_volume_id != cv_volume_id:
        return False
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            """
            update cv.catalog_volume
            set count_of_issues = %s,
                start_year = %s,
                date_last_updated = %s,
                first_issue_id = %s,
                last_issue_id = %s,
                cover_url = %s,
                deck = %s,
                -- D44: the long copy arrives with the deck, in the same document
                -- and the same call. Without it a volume page could only ever
                -- print a one-liner 36 of 9,735 catalogue rows happen to carry.
                description = %s,
                publisher_id = %s,
                publisher_name = %s,
                enriched = true,
                name = coalesce(%s, name),
                enriched_at = coalesce(enriched_at, now())
            where cv_volume_id = %s
            """,
            (
                detail.count_of_issues,
                detail.start_year,
                detail.date_last_updated,
                detail.first_issue_id,
                detail.last_issue_id,
                detail.cover_url,
                detail.deck,
                detail.description,
                detail.publisher_id,
                detail.publisher_name,
                detail.name,
                cv_volume_id,
            ),
        )
        return cur.rowcount > 0


def enrich_next(
    conn: psycopg.Connection,
    client: ComicVineClient,
    budget: RequestBudget | RecordingBudget,
    pages: int,
) -> EnrichTotals:
    totals = EnrichTotals(planned_pages=pages)
    for _ in range(pages):
        ids = pending_volume_ids(conn, BATCH_SIZE)
        if not ids:
            totals.extra["exhausted"] = True
            break
        try:
            seen, updated = enrich_volumes(conn, client, ids)
        except BudgetExceeded as exc:
            totals.stopped = str(exc)
            break
        totals.pages += 1
        totals.volumes_seen += seen
        totals.volumes_enriched += updated
        totals.skipped += len(ids) - updated
        print(
            f"page {totals.pages}: asked={len(ids)} seen={seen} updated={updated}",
            flush=True,
        )
    totals.remaining = remaining_unenriched(conn)
    totals.calls = (
        budget.logged if isinstance(budget, RequestBudget) else len(budget.requests)
    )
    return totals


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Load and enrich the DC catalogue.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--load", action="store_true", help="one publisher call")
    mode.add_argument(
        "--enrich",
        action="store_true",
        help="enrich the next unenriched volumes, 50 per page",
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--live", action="store_true", help="call the real API")
    source.add_argument("--recorded", type=Path, help="recorded pages, offline")
    parser.add_argument(
        "--pages",
        type=int,
        default=1,
        help="how many 50-volume pages to enrich this run",
    )
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    if args.pages < 0:
        print("--pages must not be negative", file=sys.stderr)
        return 2

    api_key = ""
    if args.live:
        api_key = os.environ.get("COMICVINE_API_KEY") or ""
        if not api_key:
            print("COMICVINE_API_KEY is not set", file=sys.stderr)
            return 2
    elif not args.recorded or not args.recorded.exists():
        print(f"missing recorded file: {args.recorded}", file=sys.stderr)
        return 2

    with psycopg.connect(url) as conn:
        planned = 1 if args.load else args.pages
        probe = RequestBudget(conn)
        used = probe.hourly_count()
        print(
            json.dumps(
                {
                    "event": "plan",
                    "mode": "load" if args.load else "enrich",
                    "planned_calls": planned,
                    "hourly_used": used,
                    "hourly_limit": probe.limit,
                },
                sort_keys=True,
            ),
            flush=True,
        )
        if args.live and used + planned > probe.limit:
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

        if args.live:
            budget: RequestBudget | RecordingBudget = RequestBudget(
                conn, wait_on_limit=False, max_calls=planned
            )
            client = ComicVineClient(api_key, budget=budget)
        else:
            budget = RecordingBudget()
            client = ComicVineClient(
                "recorded",
                transport=RecordedDiscoveryTransport.from_file(args.recorded),
                budget=budget,
            )

        try:
            if args.load:
                totals: LoadTotals | EnrichTotals = load_catalog(conn, client)
            else:
                totals = enrich_next(conn, client, budget, args.pages)
        except ComicVineError as exc:
            print(exc, file=sys.stderr)
            return 2

        payload = totals.as_dict()
        payload["event"] = "done"
        payload["mode"] = "load" if args.load else "enrich"
        payload["catalogue"] = catalogue_size(conn)
        if isinstance(budget, RequestBudget):
            payload["requests_this_hour"] = budget.hourly_count()
        print(json.dumps(payload, sort_keys=True))
        stopped = getattr(totals, "stopped", None)
        return 0 if stopped is None else 3


if __name__ == "__main__":
    raise SystemExit(main())
