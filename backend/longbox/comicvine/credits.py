"""Fetch ComicVine character credits for owned volumes and issues.

Two entry kinds, both budgeted through `RequestBudget` and `cv.request_log`."""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path

import psycopg
from dotenv import load_dotenv

from longbox.comicvine.characters import (
    merge_issue_credits,
    sync_comicvine_characters,
)
from longbox.comicvine.client import (
    BudgetExceeded,
    ComicVineClient,
    ComicVineError,
    RecordedKeyedTransport,
    RecordingBudget,
    RequestBudget,
    parse_issue,
)
from longbox.comicvine.queue import (
    CREDIT_ISSUE,
    CREDIT_VOLUME,
    CharacterPlan,
    mark_credit_fetched,
    plan_character_backfill,
)

ROOT = Path(__file__).resolve().parents[3]
VOLUME_FIELDS = "id,name,characters"
ISSUE_FIELDS = (
    "id,deck,description,character_credits,person_credits,team_credits,"
    "story_arc_credits"
)
#: D87: the per-issue fetch asks for the credits *and* the issue's own identity and
#: picture, because one call from an issue page has to be able to put a cover on a
#: page that has no `cv.issue` row at all. The deep fetch keeps `ISSUE_FIELDS`: its
#: queue only reaches rows that already exist, so it has nothing to identify.
ISSUE_PAGE_FIELDS = (
    ISSUE_FIELDS + ",image,issue_number,cover_date,store_date,name,volume"
)


@dataclass(frozen=True, slots=True)
class VolumeCharacters:
    cv_volume_id: int
    characters: tuple[tuple[int, str, int], ...]


@dataclass(frozen=True, slots=True)
class IssueCredits:
    cv_issue_id: int
    characters: tuple[tuple[int, str], ...]
    people: tuple[tuple[int, str, str | None], ...]
    #: D14: the issue's own copy, from the same page. `deck` is the one-line
    #: subtitle ComicVine writes and is what a page would rather print;
    #: `description` is the long HTML blurb and the fallback.
    deck: str | None = None
    description: str | None = None
    #: D87: the issue's identity and picture, from the same page. `None` on the deep
    #: fetch's parse — its field list is the credits' own — so the row that path
    #: writes is unchanged; the per-issue fetch fills them and the store can then
    #: create the `cv.issue` row the page had none of.
    cv_volume_id: int | None = None
    issue_number: str | None = None
    issue_name: str | None = None
    cover_date: str | None = None
    store_date: str | None = None
    cover_url: str | None = None


def _text(value: object) -> str | None:
    """Strip an optional text field; empty means "not stated", not ""."""
    if not isinstance(value, str):
        return None
    return value.strip() or None


def parse_volume_characters(raw: dict, cv_volume_id: int) -> VolumeCharacters:
    results = raw.get("results")
    payload = results if isinstance(results, dict) else {}
    characters: list[tuple[int, str, int]] = []
    for entry in payload.get("characters") or []:
        character_id = entry.get("id")
        if not character_id:
            continue
        characters.append(
            (
                int(character_id),
                str(entry.get("name") or ""),
                int(entry.get("count") or 0),
            )
        )
    return VolumeCharacters(cv_volume_id=cv_volume_id, characters=tuple(characters))


def parse_issue_credits(raw: dict, cv_issue_id: int) -> IssueCredits:
    results = raw.get("results")
    payload = results if isinstance(results, dict) else {}
    characters: list[tuple[int, str]] = []
    for entry in payload.get("character_credits") or []:
        character_id = entry.get("id")
        if not character_id:
            continue
        characters.append((int(character_id), str(entry.get("name") or "")))
    people: list[tuple[int, str, str | None]] = []
    for entry in payload.get("person_credits") or []:
        person_id = entry.get("id")
        if not person_id:
            continue
        role = entry.get("role")
        people.append((int(person_id), str(entry.get("name") or ""), role or None))
    return IssueCredits(
        cv_issue_id=cv_issue_id,
        characters=tuple(characters),
        people=tuple(people),
        deck=_text(payload.get("deck")),
        description=_text(payload.get("description")),
    )


def parse_issue_page(raw: dict, cv_issue_id: int) -> IssueCredits:
    """D87: the credits' own parse, plus the identity and picture the page carries.

    The copy, the cast and the people are `parse_issue_credits`' — one page, one
    reading of it. What is added is what the deep fetch never asks for: the issue's
    number, dates, volume and cover, which is everything a page whose `cv.issue` row
    does not exist yet needs. The cover goes through `parse_issue`, which is where
    the broken-image sentinel is decided, so a placeholder never becomes artwork.
    """
    credits = parse_issue_credits(raw, cv_issue_id)
    results = raw.get("results")
    payload = results if isinstance(results, dict) else {}
    volume = payload.get("volume")
    volume_id = volume.get("id") if isinstance(volume, dict) else None
    if volume_id in (None, ""):
        return credits
    issue = parse_issue(payload, int(volume_id))
    return replace(
        credits,
        cv_volume_id=issue.cv_volume_id,
        issue_number=issue.issue_number,
        issue_name=issue.issue_name,
        cover_date=issue.cover_date,
        store_date=issue.store_date,
        cover_url=issue.cover_url,
    )


class CreditSource:
    """The two credit pages, replayed through a client (live or recorded)."""

    def __init__(self, client: ComicVineClient) -> None:
        self.client = client
        self.calls = 0

    def volume_characters(self, cv_volume_id: int) -> VolumeCharacters:
        payload = self.client.get(
            f"volume/4050-{cv_volume_id}/", {"field_list": VOLUME_FIELDS}
        )
        self.calls += 1
        return parse_volume_characters(payload, cv_volume_id)

    def issue_credits(self, cv_issue_id: int) -> IssueCredits:
        payload = self.client.get(
            f"issue/4000-{cv_issue_id}/", {"field_list": ISSUE_FIELDS}
        )
        self.calls += 1
        return parse_issue_credits(payload, cv_issue_id)

    def issue_page(self, cv_issue_id: int) -> IssueCredits:
        """D87: the same issue page, asked for the identity and picture as well."""
        payload = self.client.get(
            f"issue/4000-{cv_issue_id}/", {"field_list": ISSUE_PAGE_FIELDS}
        )
        self.calls += 1
        return parse_issue_page(payload, cv_issue_id)


def _upsert_characters(cur, entries: list[tuple[int, str]]) -> int:
    """Insert characters we have not seen, keep names current, count the new ones."""
    if not entries:
        return 0
    unique: dict[int, str] = {}
    for character_id, name in entries:
        unique.setdefault(character_id, name)
    cur.execute(
        "select cv_character_id from cv.character where cv_character_id = any(%s)",
        (list(unique),),
    )
    known = {row[0] for row in cur.fetchall()}
    for character_id, name in unique.items():
        cur.execute(
            "insert into cv.character (cv_character_id, name) values (%s, %s) "
            "on conflict (cv_character_id) do update set name = excluded.name",
            (character_id, name),
        )
    return len(set(unique) - known)


def _upsert_people(cur, entries: list[tuple[int, str]]) -> int:
    if not entries:
        return 0
    unique: dict[int, str] = {}
    for person_id, name in entries:
        unique.setdefault(person_id, name)
    cur.execute(
        "select cv_person_id from cv.person where cv_person_id = any(%s)",
        (list(unique),),
    )
    known = {row[0] for row in cur.fetchall()}
    for person_id, name in unique.items():
        cur.execute(
            "insert into cv.person (cv_person_id, name) values (%s, %s) "
            "on conflict (cv_person_id) do update set name = excluded.name",
            (person_id, name),
        )
    return len(set(unique) - known)


def store_volume_characters(
    conn: psycopg.Connection, page: VolumeCharacters
) -> dict[str, int]:
    with conn.transaction(), conn.cursor() as cur:
        created = _upsert_characters(
            cur, [(character_id, name) for character_id, name, _ in page.characters]
        )
        cur.execute(
            "select cv_character_id from cv.volume_character where cv_volume_id = %s",
            (page.cv_volume_id,),
        )
        known = {row[0] for row in cur.fetchall()}
        inserted = 0
        for character_id, _, count in page.characters:
            cur.execute(
                "insert into cv.volume_character "
                "(cv_volume_id, cv_character_id, appearance_count) "
                "values (%s, %s, %s) "
                "on conflict (cv_volume_id, cv_character_id) do update set "
                "appearance_count = excluded.appearance_count",
                (page.cv_volume_id, character_id, count),
            )
            if character_id not in known:
                inserted += 1
        mark_credit_fetched(
            conn, CREDIT_VOLUME, page.cv_volume_id, len(page.characters)
        )
    return {"characters_created": created, "rows_inserted": inserted}


def _store_issue_row(cur, page: IssueCredits, *, overwrite: bool) -> None:
    """D87: the issue's own row, then its copy — one transaction with the credits.

    A page fetched from an issue page carries the issue's identity, so the row can be
    created when it does not exist: that is the case the button was built for — a
    canonical issue ComicVine knows and no `cv.issue` row ever wrote, which is why it
    had no cover. Identity is only written when the page states it, so the deep
    fetch's narrower page leaves the row exactly as it found it; `coalesce` on the
    way in keeps a stored cover and dates when a later page omits them.

    The copy follows D14's rule unless `overwrite` says otherwise: a **refetch** from
    an issue page replaces the deck and description outright, because a half-filled
    first pass is precisely what the owner wants corrected, and a stored sentence the
    source has withdrawn is not a fact any more.
    """
    if page.cv_volume_id is not None and page.issue_number is not None:
        cur.execute(
            "insert into cv.issue ("
            "cv_issue_id, cv_volume_id, issue_number, cover_date, store_date, "
            "issue_name, cover_url) values (%s, %s, %s, %s, %s, %s, %s) "
            "on conflict (cv_issue_id) do update set "
            "cover_url = coalesce(cv.issue.cover_url, excluded.cover_url), "
            "cover_date = coalesce(cv.issue.cover_date, excluded.cover_date), "
            "store_date = coalesce(cv.issue.store_date, excluded.store_date), "
            "issue_name = coalesce("
            "nullif(cv.issue.issue_name, ''), excluded.issue_name)",
            (
                page.cv_issue_id,
                page.cv_volume_id,
                page.issue_number,
                page.cover_date,
                page.store_date,
                page.issue_name,
                page.cover_url,
            ),
        )
    if overwrite:
        cur.execute(
            "update cv.issue set deck = %s, description = %s "
            "where cv_issue_id = %s",
            (page.deck, page.description, page.cv_issue_id),
        )
        return
    cur.execute(
        "update cv.issue set deck = coalesce(%s, deck), "
        "description = coalesce(%s, description) "
        "where cv_issue_id = %s",
        (page.deck, page.description, page.cv_issue_id),
    )


def store_issue_credits(
    conn: psycopg.Connection, page: IssueCredits, *, overwrite: bool = False
) -> dict[str, int]:
    """Store one issue page: its cast, its people, its copy, and the marker.

    `overwrite` is D87's refetch: the issue's credit rows are deleted and re-inserted
    from the page in this same transaction, so a cast the source has since changed
    (or a first pass that half-filled it) is replaced rather than merged. Every other
    caller keeps the additive merge D14 wrote.
    """
    with conn.transaction(), conn.cursor() as cur:
        created = _upsert_characters(cur, list(page.characters))
        people_created = _upsert_people(
            cur, [(person_id, name) for person_id, name, _ in page.people]
        )
        if overwrite:
            cur.execute(
                "delete from cv.issue_character where cv_issue_id = %s",
                (page.cv_issue_id,),
            )
            cur.execute(
                "delete from cv.issue_person where cv_issue_id = %s",
                (page.cv_issue_id,),
            )
        cur.execute(
            "select cv_character_id from cv.issue_character where cv_issue_id = %s",
            (page.cv_issue_id,),
        )
        known_characters = {row[0] for row in cur.fetchall()}
        inserted = 0
        for character_id, _ in page.characters:
            cur.execute(
                "insert into cv.issue_character (cv_issue_id, cv_character_id) "
                "values (%s, %s) on conflict do nothing",
                (page.cv_issue_id, character_id),
            )
            if character_id not in known_characters:
                inserted += 1
        cur.execute(
            "select cv_person_id from cv.issue_person where cv_issue_id = %s",
            (page.cv_issue_id,),
        )
        known_people = {row[0] for row in cur.fetchall()}
        people_inserted = 0
        for person_id, _, role in page.people:
            cur.execute(
                "insert into cv.issue_person (cv_issue_id, cv_person_id, role) "
                "values (%s, %s, %s) "
                "on conflict (cv_issue_id, cv_person_id) do update set "
                "role = excluded.role",
                (page.cv_issue_id, person_id, role),
            )
            if person_id not in known_people:
                people_inserted += 1
        # D14: the same page carries the issue's copy. Written in the transaction
        # that marks the page fetched, so a stored row and a stored sentence cannot
        # disagree.
        _store_issue_row(cur, page, overwrite=overwrite)
        mark_credit_fetched(conn, CREDIT_ISSUE, page.cv_issue_id, len(page.characters))
        # D94: the page reads `v_character_issue`, so the cast just written to
        # `cv.issue_character` has to be projected into `character_issue` here — in
        # this transaction, the way D86 re-runs the editions projection after a
        # pairing write. Without it a fetched cast sat in `cv.*` and the issue printed
        # nothing from it until a whole-library merge ran by hand. Local only: no
        # ComicVine call, and `cv.request_log` cannot move.
        projected = merge_issue_credits(conn, page.cv_issue_id)
    return {
        "characters_created": created,
        "rows_inserted": inserted,
        "people_created": people_created,
        "person_rows_inserted": people_inserted,
        "character_issues_inserted": projected["comicvine_rows_inserted"],
        "character_issues_cleared": projected["comicvine_rows_cleared"],
    }


def split_run(
    volume_calls: int, issue_calls: int, used: int, limit: int
) -> tuple[int, int, str | None]:
    """How many volume and issue calls this run may make, or why it must not run.

    The volume calls go first and as a block: a partially filled volume list is
    worse than none. Issue calls then take whatever the rolling hour has left.
    """
    if volume_calls and used + volume_calls > limit:
        return (
            0,
            0,
            "the rolling hour cannot hold the volume calls",
        )
    remaining = max(0, limit - used - volume_calls)
    return volume_calls, min(issue_calls, remaining), None


@dataclass
class BackfillTotals:
    planned_volume_calls: int = 0
    planned_issue_calls: int = 0
    volume_calls_made: int = 0
    issue_calls_made: int = 0
    characters_created: int = 0
    volume_character_rows: int = 0
    issue_character_rows: int = 0
    people_created: int = 0
    issue_person_rows: int = 0
    volume_characters_seen: int = 0
    issue_characters_seen: int = 0
    stopped: str | None = None
    extra: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "planned_volume_calls": self.planned_volume_calls,
            "planned_issue_calls": self.planned_issue_calls,
            "volume_calls_made": self.volume_calls_made,
            "issue_calls_made": self.issue_calls_made,
            "characters_created": self.characters_created,
            "volume_character_rows": self.volume_character_rows,
            "issue_character_rows": self.issue_character_rows,
            "people_created": self.people_created,
            "issue_person_rows": self.issue_person_rows,
            "volume_characters_seen": self.volume_characters_seen,
            "issue_characters_seen": self.issue_characters_seen,
            "stopped": self.stopped,
            **self.extra,
        }


def run_backfill(
    conn: psycopg.Connection,
    source: CreditSource,
    plan: CharacterPlan,
    volume_limit: int,
    issue_limit: int,
    progress=print,
) -> BackfillTotals:
    totals = BackfillTotals(
        planned_volume_calls=len(plan.volume_calls),
        planned_issue_calls=len(plan.issue_calls),
    )
    for call in plan.volume_calls[:volume_limit]:
        try:
            page = source.volume_characters(call.cv_volume_id)
        except BudgetExceeded as exc:
            totals.stopped = str(exc)
            break
        written = store_volume_characters(conn, page)
        # Commit per page: a run killed at call 150 should keep 150 pages, not 0.
        conn.commit()
        totals.volume_calls_made += 1
        totals.characters_created += written["characters_created"]
        totals.volume_character_rows += written["rows_inserted"]
        totals.volume_characters_seen += len(page.characters)
        progress(
            f"volume {call.cv_volume_id}: characters={len(page.characters)}",
            file=sys.stderr,
            flush=True,
        )
    if totals.stopped is None:
        for call in plan.issue_calls[:issue_limit]:
            try:
                page = source.issue_credits(call.cv_issue_id)
            except BudgetExceeded as exc:
                totals.stopped = str(exc)
                break
            written = store_issue_credits(conn, page)
            conn.commit()
            totals.issue_calls_made += 1
            totals.characters_created += written["characters_created"]
            totals.issue_character_rows += written["rows_inserted"]
            totals.people_created += written["people_created"]
            totals.issue_person_rows += written["person_rows_inserted"]
            totals.issue_characters_seen += len(page.characters)
            if totals.issue_calls_made % 25 == 0:
                progress(
                    f"issue {call.cv_issue_id}: {totals.issue_calls_made} done",
                    file=sys.stderr,
                    flush=True,
                )
    return totals


def report_counts(conn: psycopg.Connection) -> dict[str, int]:
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.character")
        characters = cur.fetchone()[0]
        cur.execute("select count(*) from cv.issue_character")
        issue_characters = cur.fetchone()[0]
        cur.execute("select count(*) from cv.volume_character")
        volume_characters = cur.fetchone()[0]
        cur.execute("select count(*) from cv.person")
        people = cur.fetchone()[0]
        cur.execute("select count(*) from cv.issue_person")
        issue_people = cur.fetchone()[0]
        cur.execute(
            "select count(distinct ci.gcd_issue_id) "
            "from character_issue chi "
            "join canonical_issue ci on ci.gcd_issue_id = chi.gcd_issue_id "
            "where chi.source = 'comicvine'"
        )
        shelf_covered = cur.fetchone()[0]
        cur.execute(
            "select count(*) from cv.credit_fetch where kind = %s", (CREDIT_VOLUME,)
        )
        volumes_fetched = cur.fetchone()[0]
        cur.execute(
            "select count(*) from cv.credit_fetch where kind = %s", (CREDIT_ISSUE,)
        )
        issues_fetched = cur.fetchone()[0]
    return {
        "cv_character": characters,
        "cv_issue_character": issue_characters,
        "cv_volume_character": volume_characters,
        "cv_person": people,
        "cv_issue_person": issue_people,
        "shelf_issues_with_comicvine_characters": shelf_covered,
        "volumes_fetched": volumes_fetched,
        "issues_fetched": issues_fetched,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Backfill ComicVine character credits."
    )
    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument(
        "--owned", action="store_true", help="every owned volume and issue"
    )
    source_group.add_argument(
        "--merge-only",
        action="store_true",
        help="rebuild the crosswalk and merge from what is already stored",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true", help="call the real API")
    mode.add_argument("--recorded", type=Path, help="recorded pages, offline")
    parser.add_argument(
        "--issue-calls",
        type=int,
        default=None,
        help="cap the issue calls this run even if the hour has room",
    )
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    with psycopg.connect(url) as conn:
        if args.merge_only:
            merged = sync_comicvine_characters(conn)
            print(json.dumps({"event": "merged", **merged}, sort_keys=True))
            return 0

        if args.live:
            api_key = os.environ.get("COMICVINE_API_KEY")
            if not api_key:
                print("COMICVINE_API_KEY is not set", file=sys.stderr)
                return 2
        else:
            if not args.recorded or not args.recorded.exists():
                print(f"missing recorded file: {args.recorded}", file=sys.stderr)
                return 2

        plan = plan_character_backfill(conn)
        payload = plan.as_dict()
        payload["event"] = "plan"
        print(json.dumps(payload, sort_keys=True), flush=True)

        if args.live:
            probe = RequestBudget(conn)
            used = probe.hourly_count()
            volume_limit, issue_limit, stop = split_run(
                len(plan.volume_calls), len(plan.issue_calls), used, probe.limit
            )
            if args.issue_calls is not None:
                issue_limit = min(issue_limit, args.issue_calls)
            print(
                json.dumps(
                    {
                        "event": "capacity",
                        "hourly_used": used,
                        "hourly_limit": probe.limit,
                        "volume_calls_this_run": volume_limit,
                        "issue_calls_this_run": issue_limit,
                    },
                    sort_keys=True,
                ),
                flush=True,
            )
            if stop:
                print(
                    json.dumps({"event": "stopped", "reason": stop}, sort_keys=True),
                    flush=True,
                )
                return 3
            budget = RequestBudget(
                conn, wait_on_limit=False, max_calls=volume_limit + issue_limit
            )
            client = ComicVineClient(api_key, budget=budget)
        else:
            transport = RecordedKeyedTransport.from_file(args.recorded)
            budget = RecordingBudget()
            client = ComicVineClient("recorded", transport=transport, budget=budget)
            # A replay fetches only the pages the fixture holds: an unrecorded
            # resource would otherwise be stored as "this issue has no characters".
            recorded = set(transport.pages)
            plan.volume_calls = [
                call
                for call in plan.volume_calls
                if f"volume/4050-{call.cv_volume_id}" in recorded
            ]
            plan.issue_calls = [
                call
                for call in plan.issue_calls
                if f"issue/4000-{call.cv_issue_id}" in recorded
            ]
            volume_limit = len(plan.volume_calls)
            issue_limit = len(plan.issue_calls)

        source = CreditSource(client)
        try:
            totals = run_backfill(conn, source, plan, volume_limit, issue_limit)
        except ComicVineError as exc:
            print(exc, file=sys.stderr)
            return 2

        merged = sync_comicvine_characters(conn)
        after = plan_character_backfill(conn)
        result = totals.as_dict()
        result["event"] = "done"
        result["calls"] = source.calls
        if isinstance(budget, RequestBudget):
            result["requests_this_hour"] = budget.hourly_count()
        result["remaining_volume_calls"] = len(after.volume_calls)
        result["remaining_issue_calls"] = len(after.issue_calls)
        result["merge"] = merged
        result["counts"] = report_counts(conn)
        print(json.dumps(result, sort_keys=True))
        return 0 if totals.stopped is None else 3


if __name__ == "__main__":
    raise SystemExit(main())
