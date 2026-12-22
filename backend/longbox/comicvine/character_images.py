"""Portraits for the characters, from the same API that names them (D40).

One pass over `cv.character`, budgeted like every other ComicVine call."""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
import urllib.parse
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import psycopg
from dotenv import load_dotenv

from longbox.comicvine.client import (
    BudgetExceeded,
    ComicVineClient,
    ComicVineError,
    RecordedListTransport,
    RequestBudget,
)
from longbox.comicvine.deep import DEFAULT_INTERVAL, format_eta, spacing_seconds

ROOT = Path(__file__).resolve().parents[3]

#: A hundred ids per call: ComicVine's own default page size, and the number the
#: whole plan divides by (2,996 characters is 30 calls, the last one 96 ids long).
BATCH_SIZE = 100

#: The three fields the call needs and nothing else. `image` carries every render
#: size; the list answers `super_url` for each row the same way a detail page does.
CHARACTER_FIELDS = "id,name,image"

LIST_PATH = "characters/"
DETAIL_PATH = "character/4005-{cv_character_id}/"

#: Characters with a ComicVine id and no portrait, the ones the owner is most likely
#: to see first. `v_character_issue` counts appearances across the whole catalogue;
#: `on_shelf` is the half that matters here, because those are the pages he opens.
PLAN_SQL = """
select cc.cv_character_id,
       max(coalesce(c.name, cc.name)) as name,
       count(*) filter (where vi.on_shelf) as shelf_appearances
from canonical_character cc
join cv.character c on c.cv_character_id = cc.cv_character_id
left join v_character_issue vi on vi.canonical_id = cc.id
where c.image_url is null
  and cc.cv_character_id is not null
group by cc.cv_character_id
order by shelf_appearances desc, cc.cv_character_id
"""

#: D158: the same plan over **every** `cv.character` row with no portrait, linked to a
#: canonical row or not. The linked-only plan is what the owner's own pull and the D41
#: button kept current, and it is a fraction of the catalogue: on 2026-11-28 the linked
#: plan held 59 of the 2,184 rows with a null `image_url`, so a character nobody had
#: linked yet stayed a monogram for good — including the three this milestone links
#: (cv 41952, 6270, 9052), which are exactly the rows a link is *about* to make visible.
#:
#: It cannot be the default: `tests/test_character_images.py` pins the linked plan as
#: "the hundred this file emptied", and D48 was filed when the owner's pull moved that
#: set. So the widening is a flag (`--every`), and this run is the one that makes every
#: row it touches answer a `fetch_one` without a call.
#:
#: `left join` throughout: an unlinked row has no canonical entry and no appearances,
#: and it still needs a portrait. `max(cc.name)` keeps the shelf name where there is
#: one, so a linked character sorts and prints exactly as the linked plan prints it.
#:
#: The appearances come from `character_issue` with the view's own `on_shelf` test
#: (`issue_crosswalk` holds an un-orphaned pair for the issue), not from
#: `v_character_issue`: joining that view is a correlated pass over the whole credit
#: table — minutes on this database — and this plan runs before every call of the
#: widened backfill. Narrowed to the rows that need a portrait, it measures 0.01 s.
PLAN_EVERY_SQL = """
with candidates as (
    select c.cv_character_id, c.name
    from cv.character c
    where c.image_url is null
),
shelf as (
    select cc.cv_character_id,
           max(cc.name) as name,
           count(distinct chi.gcd_issue_id) filter (
               where exists (
                   select 1 from issue_crosswalk ic
                   where ic.gcd_issue_id = chi.gcd_issue_id
                     and ic.orphaned_at is null
               )
           ) as shelf_appearances
    from canonical_character cc
    join candidates cand on cand.cv_character_id = cc.cv_character_id
    left join character_issue chi on chi.canonical_character_id = cc.id
    group by cc.cv_character_id
)
select cand.cv_character_id,
       coalesce(shelf.name, cand.name, '') as name,
       coalesce(shelf.shelf_appearances, 0) as shelf_appearances
from candidates cand
left join shelf on shelf.cv_character_id = cand.cv_character_id
order by shelf_appearances desc, cand.cv_character_id
"""


@dataclass(frozen=True, slots=True)
class CharacterTarget:
    """One character whose portrait nobody has fetched yet."""

    cv_character_id: int
    name: str
    shelf_appearances: int

    def as_dict(self) -> dict[str, object]:
        return {
            "cv_character_id": self.cv_character_id,
            "name": self.name,
            "shelf_appearances": self.shelf_appearances,
        }


@dataclass
class ImageTotals:
    planned_characters: int = 0
    planned_calls: int = 0
    filled: int = 0
    broken: int = 0
    missing: int = 0
    failed: int = 0
    calls: int = 0
    failures: list[tuple[int, str]] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "planned_characters": self.planned_characters,
            "planned_calls": self.planned_calls,
            "filled": self.filled,
            "broken": self.broken,
            "missing": self.missing,
            "failed": self.failed,
            "calls": self.calls,
            "failures": self.failures,
        }


def plan_targets(
    conn: psycopg.Connection, limit: int | None = None, *, every: bool = False
) -> list[CharacterTarget]:
    """The characters with no portrait, the ones the owner can see first.

    `every` widens the plan from the linked shelf to every `cv.character` row with a
    null `image_url` (D158); see `PLAN_EVERY_SQL` for why that is not the default.
    """
    with conn.cursor() as cur:
        cur.execute(PLAN_EVERY_SQL if every else PLAN_SQL)
        rows = cur.fetchall()
    targets = [
        CharacterTarget(
            cv_character_id=row[0],
            name=row[1] or "",
            shelf_appearances=row[2],
        )
        for row in rows
    ]
    return targets[:limit] if limit is not None else targets


def pending(conn: psycopg.Connection, *, every: bool = False) -> int:
    """How many characters still have no portrait, without planning them all."""
    if every:
        sql = "select count(*) from cv.character where image_url is null"
    else:
        sql = (
            "select count(distinct cc.cv_character_id)"
            " from canonical_character cc"
            " join cv.character c on c.cv_character_id = cc.cv_character_id"
            " where c.image_url is null"
        )
    with conn.cursor() as cur:
        cur.execute(sql)
        return cur.fetchone()[0]


def chunks(ids: Sequence[int], size: int = BATCH_SIZE) -> list[list[int]]:
    """The ids in list-call-sized pieces. A `--limit` run is one or two of them."""
    return [list(ids[index : index + size]) for index in range(0, len(ids), size)]


def calls_for(characters: int, size: int = BATCH_SIZE) -> int:
    """How many list calls a plan of this size costs — the number the run prints."""
    return math.ceil(characters / size) if characters else 0


def list_params(ids: Sequence[int]) -> dict[str, object]:
    """The query a chunk is asked with, in one place so its key can be predicted."""
    return {
        "filter": "id:" + "|".join(str(value) for value in ids),
        "field_list": CHARACTER_FIELDS,
        "limit": BATCH_SIZE,
        "offset": 0,
    }


def list_key(ids: Sequence[int]) -> str:
    """The endpoint a chunk is served by, exactly as `RecordedListTransport` keys it.

    A chunk's identity is its query: two chunks of the same size ask for different
    pages, and a recorded run has to answer the one it was given.
    """
    return f"{LIST_PATH.strip('/')}?{urllib.parse.urlencode(sorted(list_params(ids).items()))}"


def detail_params() -> dict[str, object]:
    """The query one character's own page is asked with."""
    return {"field_list": CHARACTER_FIELDS}


def detail_key(cv_character_id: int) -> str:
    """The endpoint one character's own page is keyed by (the fallback's shape)."""
    path = DETAIL_PATH.format(cv_character_id=cv_character_id).strip("/")
    query = urllib.parse.urlencode(sorted(detail_params().items()))
    return f"{path}?{query}"


def _image_url(image: object) -> str | None:
    """The portrait, or nothing when ComicVine has no picture for the character.

    A missing image comes back as `img_broken.png` rather than as an absent field,
    which would put a broken picture on the page; the sentinel is stored as null so
    the monogram draws instead (pattern 11).
    """
    if not isinstance(image, dict):
        return None
    for key in ("super_url", "medium_url", "small_url"):
        value = image.get(key)
        if isinstance(value, str) and value and "img_broken.png" not in value:
            return value
    return None


def parse_portrait(raw: dict) -> tuple[int, str | None] | None:
    """`(cv_character_id, image_url)` from one list or detail row."""
    try:
        cv_character_id = int(raw["id"])
    except (KeyError, TypeError, ValueError):
        return None
    return cv_character_id, _image_url(raw.get("image"))


class CharacterSource:
    """The batched list calls, through the one client (live or recorded)."""

    def __init__(self, client: ComicVineClient) -> None:
        self.client = client
        self.calls = 0
        self.requested: list[int] = []

    def portraits(self, ids: Sequence[int]) -> dict[int, str | None]:
        """One call for the whole chunk, keyed by character id."""
        payload = self.client.get(LIST_PATH, list_params(ids))
        self.calls += 1
        self.requested.extend(ids)
        results = payload.get("results") or []
        found: dict[int, str | None] = {}
        for raw in results:
            parsed = parse_portrait(raw) if isinstance(raw, dict) else None
            if parsed is None:
                continue
            found[parsed[0]] = parsed[1]
        return found

    def portrait(self, cv_character_id: int) -> str | None:
        """The single-resource fallback, for an id the list did not answer."""
        payload = self.client.get(
            DETAIL_PATH.format(cv_character_id=cv_character_id),
            detail_params(),
        )
        self.calls += 1
        results = payload.get("results")
        raw = results if isinstance(results, dict) else {}
        parsed = parse_portrait(raw) if raw else None
        if parsed is None:
            raise ComicVineError(f"character {cv_character_id} came back empty")
        return parsed[1]


def store_images(conn: psycopg.Connection, portraits: dict[int, str | None]) -> tuple[int, int]:
    """Write one chunk's portraits. Returns (filled, broken).

    A null portrait leaves the column null, which is the state the monogram handles,
    and keeps the character in the next plan. Only a null column is written: a URL
    already stored is somebody's fetch, not this run's to overwrite.
    """
    filled = 0
    broken = 0
    with conn.cursor() as cur:
        for cv_character_id, url in portraits.items():
            if url is None:
                broken += 1
                continue
            cur.execute(
                "update cv.character set image_url = %s"
                " where cv_character_id = %s and image_url is null",
                (url, cv_character_id),
            )
            filled += cur.rowcount
    return filled, broken


def fetch_one(
    conn: psycopg.Connection, client: ComicVineClient, cv_character_id: int
) -> str | None:
    """One character's portrait, in one call — the page in front of you (D41).

    The bulk pull batches a hundred ids per *list* call because two thousand
    individual pages is most of a day of budget. This is the other case: a
    character whose page is open and whose portrait the bulk run has not reached,
    so one `character/4005-<id>/` page is the right size. The parse, the sentinel
    and the store are the bulk path's own, so `img_broken.png` becomes null here
    too and a URL already stored is never overwritten.
    """
    url = CharacterSource(client).portrait(cv_character_id)
    store_images(conn, {cv_character_id: url})
    return url


def run_images(
    conn: psycopg.Connection,
    source: CharacterSource,
    targets: Sequence[CharacterTarget],
    *,
    size: int = BATCH_SIZE,
    spacing: float = 0.0,
    sleep=time.sleep,
) -> ImageTotals:
    """Fill the portraits a chunk at a time, committing per chunk.

    A failed chunk is recorded and the run continues: one bad page should not cost
    the other twenty-nine. A chunk commits on its own, so an interrupted run keeps
    what it stored and the next plan is exactly the remainder.
    """
    totals = ImageTotals(
        planned_characters=len(targets),
        planned_calls=calls_for(len(targets), size),
    )
    pieces = chunks([target.cv_character_id for target in targets], size)
    for index, ids in enumerate(pieces):
        try:
            portraits = source.portraits(ids)
        except ComicVineError as exc:
            totals.failed += len(ids)
            totals.failures.append((ids[0], str(exc)))
            continue
        # An id the list omitted is asked for on its own page: quietly leaving it
        # blank would mean a character with no portrait and no reason why.
        for cv_character_id in ids:
            if cv_character_id in portraits:
                continue
            try:
                portraits[cv_character_id] = source.portrait(cv_character_id)
            except ComicVineError as exc:
                totals.missing += 1
                totals.failures.append((cv_character_id, str(exc)))
        filled, broken = store_images(conn, portraits)
        totals.filled += filled
        totals.broken += broken
        conn.commit()
        if spacing and index + 1 < len(pieces):
            sleep(spacing)
    totals.calls = source.calls
    return totals


def _print(payload: dict[str, object]) -> None:
    print(json.dumps(payload, sort_keys=True, default=str))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Give the characters their portraits, a hundred per call."
    )
    parser.add_argument("--dry-run", action="store_true", help="plan and stop")
    parser.add_argument("--live", action="store_true", help="spend the real budget")
    parser.add_argument("--recorded", type=Path, help="replay a fixture instead")
    parser.add_argument(
        "--limit", type=int, help="stop after this many characters (not calls)"
    )
    parser.add_argument("--gap", type=float, default=0.0, help="seconds between calls")
    parser.add_argument(
        "--no-wait",
        action="store_true",
        help="refuse rather than wait when the rolling hour is full",
    )
    parser.add_argument(
        "--every",
        action="store_true",
        help=(
            "plan every cv.character with no portrait, linked to a canonical row or"
            " not (D158); the default plans only the linked shelf"
        ),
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
        targets = plan_targets(conn, args.limit, every=args.every)
        planned_calls = calls_for(len(targets))
        _print(
            {
                "event": "plan",
                "characters": pending(conn, every=args.every),
                "targets": len(targets),
                "calls": planned_calls,
                "batch_size": BATCH_SIZE,
                "hourly_used": probe.hourly_count(),
                "hourly_limit": probe.limit,
                "spacing_seconds": gap,
                "eta": format_eta(planned_calls * gap),
                "examples": [target.as_dict() for target in targets[:5]],
            }
        )
        if args.dry_run:
            return 0
        if not targets:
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
            transport = RecordedListTransport.from_file(args.recorded)
            client = ComicVineClient("recorded", transport=transport)
            # A replay fetches only the chunks the fixture holds: an unrecorded chunk
            # answers with an empty page, and storing that would make a character
            # look permanently image-less for a reason that is not ComicVine's.
            recorded = set(transport.pages)
            wanted = [
                ids
                for ids in chunks([target.cv_character_id for target in targets])
                if list_key(ids) in recorded
            ]
            kept = {cv_id for ids in wanted for cv_id in ids}
            targets = [
                target for target in targets if target.cv_character_id in kept
            ]
            _print(
                {
                    "event": "recorded",
                    "planned_calls": planned_calls,
                    "recorded_calls": len(wanted),
                }
            )
            replay = True

        source = CharacterSource(client)
        # A replay must not sit out the live pacing: its calls cost nothing.
        sleep = (lambda _seconds: None) if replay else time.sleep
        try:
            totals = run_images(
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

        result = totals.as_dict()
        result["event"] = "done"
        result["still_missing"] = pending(conn, every=args.every)
        if isinstance(client.budget, RequestBudget):
            result["requests_this_hour"] = client.budget.hourly_count()
        _print(result)
        return 0 if totals.failed == 0 and totals.missing == 0 else 3


if __name__ == "__main__":
    raise SystemExit(main())
