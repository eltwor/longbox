"""D158: the four character bundles of the owner's 2026-11-28 report, and every portrait.

The owner's report names four pages that print the wrong person or no picture: Lex
Luthor, Plastic Man, Batwoman/Kathy Kane, Jim Gordon. Each is a different half of the
same two mechanisms the pins exist for — a crosswalk pair that decides *whose* a
ComicVine id is, and a `cv_link` entry that keeps the id on the row after a rebuild
nulls one no live pair backs (D122). Measured live (request_log 1691; the block's 1617
predates the owner's own fetching):

  cv 41952  Lex Luthor  pairs with gcd 1486 "Superman's arch-enemy" (276 credits, 135 of
                        them ComicVine's); the owner's survivor is gcd 1278 "Lex Luthor"
                        (392 credits, cv NULL). RE-PIN 41952 -> 1278.
  cv 6270  Plastic Man  pairs with gcd 14009 already, exact 0.950; only the canonical id
                        was missing. LINK ONLY.
  cv 9052  Batwoman     pairs with gcd 5873 already, and D109 pinned the id on gcd 5875
                        (Kathy Kane) instead, so the 2,611-credit Batwoman row had no id
                        and the 165-credit Kathy Kane row wore Kate Kane's picture. Per
                        D152 the survivor is the row with more issues: LINK 5873, and
                        33068911 keeps none. The crosswalk pair does not move.
  cv 3727  Jim Gordon   pairs with gcd 59836 "James Gordon" (170 credits); the owner's
                        survivor is gcd 30988 "Jim Gordon" (644 credits). RE-PIN
                        3727 -> 30988. Its portrait already exists, so it costs no call.

Then the portraits, widened (the owner's amendment): the D40 batched backfill over
**every** `cv.character` row with a null `image_url`, linked to a canonical row or not —
2,184 rows on 2026-11-28, which is ceil(2184 / 100) = 22 list calls, with the per-id
detail fallback only for an id a chunk omits. The three rows this milestone links
(41952, 6270, 9052) have no portrait, so the same pass fills them; 3727 has one.

The order is D152's and D164's, and the reason is the same: `merge_character_credits`
derives `canonical_character.cv_character_id` *from* the crosswalk, so a merge before the
re-pin would re-pair the id with the row it is moving off.

  1. `characters.write_pin` — the two crosswalk rows this bundle re-pins, method `manual`,
     written from the committed file so the file and the table cannot disagree.
  2. `comicvine.characters.merge_character_credits` — **twice**: the first run cannot
     apply a `cv_link` whose id another row still holds (33068911 holds 9052 at the start
     of the run) and it clears that id; the second finds the field free.
  3. `comicvine.characters.merge_issue_credits` for every stored ComicVine page crediting
     the two ids that move — the block's own re-projection step, which by now writes
     nothing, and is the check that it writes nothing.
  4. `characters.sync_characters` — re-resolves the story text and rebuilds the canonical
     rows the merges just wrote.
  5. `character_stats.recompute` — the landing page's numbers, from scratch.
  6. the portrait pass (live, 22 calls) — `--apply` runs it, `--portraits` runs it alone
     if the budget needs another hour. A dry run constructs no client and spends nothing.

    python scripts/d158_chars.py              # dry run: before, a rolled-back apply, after
    python scripts/d158_chars.py --apply      # the passes and the portraits, committed

Local only apart from the portrait calls, which are the milestone's whole ComicVine cost:
22 list calls, and the report names the delta. `HOURLY_LIMIT` is the server's and the
client's, never this script's.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "backend"))

import psycopg
from dotenv import load_dotenv
from longbox import character_stats
from longbox.characters import sync_characters
from longbox.comicvine import characters
from longbox.comicvine.character_images import (
    BATCH_SIZE,
    CharacterSource,
    calls_for,
    pending,
    plan_targets,
    run_images,
)
from longbox.comicvine.characters import merge_character_credits, merge_issue_credits
from longbox.comicvine.client import ComicVineClient, RequestBudget
from longbox.comicvine.deep import spacing_seconds

CROSSWALK_FILE = ROOT / "db" / "character_crosswalk_overrides.yaml"
OVERRIDES_FILE = ROOT / "db" / "character_overrides.yaml"

#: The two pairs that move: ComicVine id -> the GCD row that survives. The block's ids.
REPINS: dict[int, int] = {41952: 1278, 3727: 30988}

#: The pair the block did not name, found by running the apply: the fuzzy pass pairs cv
#: 53664 "Alexander Luthor Sr." with gcd 1486, and after the re-pin above that is the only
#: pair left on the Lex Luthor row, so the derivation would hand that row Alexander
#: Luthor's id. It moves to his own row (gcd 71270), which is what leaves 1486 with none —
#: the block's own API verify. See the note in the crosswalk file.
EXTRA_PINS: dict[int, int] = {53664: 71270}

#: The four ids and the GCD row each page must open afterwards. Two are `cv_link` only.
#: Batwoman's id sits on gcd 5873, the row the pair 9052 -> 5873 names — but 5873 is a
#: *member* of the Kathy Kane persona (`character_member`, method 'person', with 5875,
#: 39422, 39433), so `/characters/33083686` resolves to 33068911 and the page a reader
#: reaches is the persona's, which the derivation re-links to 81174 (Kathy Kane's own
#: ComicVine character). That is the milestone's one open question: making the Batwoman
#: page open Batwoman wants a membership decision, not a crosswalk pin.
LINKS: dict[int, int] = {1278: 41952, 14009: 6270, 5873: 9052, 30988: 3727}

#: gcd 5873 and the persona it folds into: why the page a reader reaches is 33068911.
BATWOMAN_MEMBER = (5873, 33068911)

WATCHED_GCD = (1278, 1486, 14009, 5873, 5875, 30988, 59836, 71270)

#: The three rows the milestone's own report says must end up with a portrait.
MUST_HAVE_PORTRAIT = (41952, 6270, 9052)

#: `cv 3727` already has one, which is why Gordon costs no call of his own.
ALREADY_PORTRAITED = 3727

#: What the block measured, and what this bundle makes of it. `None` means "no cv id".
#: A row is refused when it is neither: the first `--apply` moves each from the left
#: column to the right, and a second run (which must write nothing) meets the right one.
ROWS_BEFORE: dict[int, int | None] = {1278: None, 1486: None, 5873: None, 5875: 9052, 30988: None, 59836: 3727}
ROWS_AFTER: dict[int, int | None] = {1278: 41952, 1486: None, 5873: 9052, 5875: 81174, 30988: 3727, 59836: None}
#: A row may also stand at the state the previous run of this script left it in, when a
#: pin had to move twice; nothing here needs one today.
ROWS_TRANSITIONAL: dict[int, int | None] = {}

#: The pairs as they stand before the re-pin: cv -> gcd, including the fuzzy one that moves.
EXPECTED_PAIRS: dict[int, int] = {
    41952: 1486,
    3727: 59836,
    6270: 14009,
    9052: 5873,
    53664: 1486,
}


def crosswalk_pins() -> list[characters.Pin]:
    """The crosswalk pins this bundle applies, straight from the committed file."""
    wanted = {**REPINS, **EXTRA_PINS}
    found: dict[int, characters.Pin] = {}
    for entry in characters.load_pins(characters.DEFAULT_OVERRIDES):
        if entry.cv in wanted:
            if entry.gcd != wanted[entry.cv]:
                raise SystemExit(
                    f"{CROSSWALK_FILE.name} pins cv {entry.cv} to gcd {entry.gcd}, "
                    f"not {wanted[entry.cv]} — the file is the decision"
                )
            found[entry.cv] = entry
    missing = sorted(set(wanted) - set(found))
    if missing:
        raise SystemExit(f"{CROSSWALK_FILE.name} has no pin for cv {missing}")
    return [found[cv] for cv in sorted(found)]


def cv_link_pins() -> dict[int, int]:
    """The `cv_link` entries, and a check that each names the row this block measured."""
    links = characters.cv_links()
    for gcd, cv in LINKS.items():
        if links.get(gcd) != cv:
            raise SystemExit(
                f"{OVERRIDES_FILE.name} pins gcd {gcd} to cv {links.get(gcd)}, not {cv} "
                "— the file is the decision"
            )
    return links


def live_rows(conn: psycopg.Connection) -> dict[int, tuple[int, str, int | None]]:
    """`gcd -> (canonical id, name, cv id)` for every row this bundle touches."""
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_character_id, id, name, cv_character_id"
            " from canonical_character where gcd_character_id = any(%s)"
            " order by gcd_character_id",
            (list(WATCHED_GCD),),
        )
        return {row[0]: (row[1], row[2], row[3]) for row in cur.fetchall()}


def refuse_unless_measured(conn: psycopg.Connection) -> None:
    """The block's state, or a sentence saying which row moved and to what."""
    rows = live_rows(conn)
    for gcd, measured in ROWS_BEFORE.items():
        if gcd not in rows:
            raise SystemExit(f"canonical_character has no row for gcd {gcd} — refusing")
        _canonical, name, cv = rows[gcd]
        if cv not in (measured, ROWS_AFTER[gcd], ROWS_TRANSITIONAL.get(gcd, measured)):
            raise SystemExit(
                f"gcd {gcd} ({name}) holds cv {cv}; this block measured {measured} and"
                f" makes it {ROWS_AFTER[gcd]} — re-measure before applying"
            )
    with conn.cursor() as cur:
        cur.execute(
            "select cv_character_id, gcd_character_id from character_crosswalk"
            " where cv_character_id = any(%s) and orphaned_at is null",
            (sorted(EXPECTED_PAIRS),),
        )
        pairs = {row[0]: row[1] for row in cur.fetchall()}
    elsewhere: dict[int, int] = {41952: 1278, 3727: 30988, 53664: 71270}
    for cv, measured in EXPECTED_PAIRS.items():
        found = pairs.get(cv)
        if found != measured and found != elsewhere.get(cv, measured):
            raise SystemExit(
                f"cv {cv} pairs with gcd {found}, and this block measured "
                f"{measured} — re-measure before applying"
            )
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_character_id, canonical_id from character_member"
            " where gcd_character_id = %s",
            (BATWOMAN_MEMBER[0],),
        )
        member = cur.fetchall()
    if member != [(BATWOMAN_MEMBER[0], BATWOMAN_MEMBER[1])]:
        raise SystemExit(
            f"gcd {BATWOMAN_MEMBER[0]} is a member of {member}, not of"
            f" {BATWOMAN_MEMBER[1]} — this block's Batwoman half assumes the two are one"
            " page; re-measure before applying"
        )
    with conn.cursor() as cur:
        cur.execute(
            "select cv_character_id, image_url from cv.character"
            " where cv_character_id = any(%s)",
            (sorted((*MUST_HAVE_PORTRAIT, ALREADY_PORTRAITED)),),
        )
        portraits = dict(cur.fetchall())
    missing = [cv for cv in (*MUST_HAVE_PORTRAIT, ALREADY_PORTRAITED) if cv not in portraits]
    if missing:
        raise SystemExit(
            f"cv.character has no row for {missing} — this block measured four rows"
        )
    # The portraits themselves are `portrait_pass`'s to prove: the widened backfill
    # fills 41952, 6270 and 9052 too, so an apply that runs after it meets them filled.
    # What is refused here is the identity the block measured, nothing about pictures.


def credited_issues(conn: psycopg.Connection, cv_character_id: int) -> list[int]:
    """Every stored ComicVine issue that credits this character, in id order."""
    with conn.cursor() as cur:
        cur.execute(
            "select distinct cv_issue_id from cv.issue_character"
            " where cv_character_id = %s order by 1",
            (cv_character_id,),
        )
        return [int(found[0]) for found in cur.fetchall()]


def counts(conn: psycopg.Connection) -> dict[str, object]:
    """The four pages as the database holds them: identity, credits, portrait."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select cc.id, cc.gcd_character_id, cc.name, cc.disambiguation,
                   cc.cv_character_id,
                   (select count(*) from character_issue ci
                     where ci.canonical_character_id = cc.id) as credits,
                   (select count(*) from character_issue ci
                     where ci.canonical_character_id = cc.id
                       and ci.source = 'comicvine') as cv_credits,
                   (select c.image_url from cv.character c
                     where c.cv_character_id = cc.cv_character_id) as portrait
            from canonical_character cc
            where cc.gcd_character_id = any(%s)
            order by cc.gcd_character_id
            """,
            (list(WATCHED_GCD),),
        )
        rows = cur.fetchall()
        cur.execute(
            "select cv_character_id, gcd_character_id, method, confidence, orphaned_at"
            " from character_crosswalk where cv_character_id = any(%s) order by 1",
            (sorted(EXPECTED_PAIRS),),
        )
        crosswalk = cur.fetchall()
        cur.execute(
            "select cv_character_id, image_url is not null from cv.character"
            " where cv_character_id = any(%s) order by 1",
            (sorted((*MUST_HAVE_PORTRAIT, ALREADY_PORTRAITED)),),
        )
        portraits = cur.fetchall()
        cur.execute("select count(*), max(id) from cv.request_log")
        log = cur.fetchone()
    return {
        "rows": rows,
        "crosswalk": crosswalk,
        "portraits": portraits,
        "linked_null": pending(conn),
        "every_null": pending(conn, every=True),
        "request_log": log,
    }


def show(label: str, data: dict[str, object]) -> None:
    print(f"--- {label}")
    print("  canonical rows (id, gcd, name, disambiguation, cv, credits, of them cv, portrait):")
    for row in data["rows"]:  # type: ignore[misc]
        canonical, gcd, name, disambiguation, cv, credits, cv_credits, portrait = row
        print(
            f"    {canonical}  gcd {gcd:<6} {name!r} / {disambiguation!r}"
            f"  cv {cv}  {credits:>5} credits ({cv_credits} cv)"
            f"  {'portrait' if portrait else 'no portrait'}"
        )
    print("  character_crosswalk (cv, gcd, method, confidence, orphaned):")
    for row in data["crosswalk"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  the four portraits (cv, has one):")
    for row in data["portraits"]:  # type: ignore[misc]
        print(f"    {row}")
    print(
        f"  characters with no portrait: linked {data['linked_null']},"
        f" every cv.character row {data['every_null']}"
        f" ({calls_for(int(data['every_null']))} list calls at {BATCH_SIZE} a call)"
    )
    print(f"  cv.request_log (rows, max id): {data['request_log']}")


def apply_passes(conn: psycopg.Connection) -> dict[str, object]:
    """The pins, the merges, the re-projection, the rebuild — in the order given above."""
    pins = crosswalk_pins()
    cv_link_pins()
    with conn.cursor() as cur:
        for entry in pins:
            characters.write_pin(cur, entry.cv, entry.gcd, entry.note)
    first = merge_character_credits(conn)
    second = merge_character_credits(conn)
    reprojected = 0
    reprojected_rows = {"comicvine_rows_inserted": 0, "comicvine_rows_cleared": 0}
    for cv_character_id in sorted({**REPINS, **EXTRA_PINS}):
        for cv_issue_id in credited_issues(conn, cv_character_id):
            result = merge_issue_credits(conn, cv_issue_id)
            reprojected += 1
            for key in reprojected_rows:
                reprojected_rows[key] += result[key]
    story = sync_characters(conn)
    stats = character_stats.recompute(conn, dry_run=False)
    return {
        "crosswalk_pins": [f"cv {entry.cv} -> gcd {entry.gcd}" for entry in pins],
        #: (first run, second run) — the pair that shows where the guard bit.
        "cv_links_applied": (first["cv_links_applied"], second["cv_links_applied"]),
        "comicvine_rows_inserted": (
            first["comicvine_rows_inserted"],
            second["comicvine_rows_inserted"],
        ),
        "comicvine_rows_cleared": (
            first["comicvine_rows_cleared"],
            second["comicvine_rows_cleared"],
        ),
        "characters_created": first["characters_created"] + second["characters_created"],
        "cv_issues_reprojected": reprojected,
        "reprojected_rows": reprojected_rows,
        "story_text_pins": story["story_text_pins"],
        "story_text_pins_skipped": story["story_text_pins_skipped"],
        #: D158's last step: the landing page's numbers, from scratch. The drift the
        #: rebuild corrected is the before/after of that step.
        "stats_drift": (
            stats.characters,
            stats.missing,
            stats.extra,
            stats.changed,
            stats.persona_changed,
            stats.applied,
        ),
    }


def portrait_pass(conn: psycopg.Connection) -> dict[str, object]:
    """The widened D40 backfill: one list call per hundred rows with no portrait.

    This is the milestone's only ComicVine spend. `plan_targets(conn, every=True)` is
    the widening (D158): every `cv.character` row with a null `image_url`, ordered so
    the rows the owner can see come first, so an interrupted run has filled the pages he
    opens rather than the tail of the catalogue.
    """
    api_key = os.environ.get("COMICVINE_API_KEY")
    if not api_key:
        raise SystemExit("COMICVINE_API_KEY is not set")
    targets = plan_targets(conn, every=True)
    budget = RequestBudget(conn)
    client = ComicVineClient(api_key, budget=budget)
    before = budget.hourly_count()
    totals = run_images(
        conn,
        CharacterSource(client),
        targets,
        spacing=spacing_seconds(),
    )
    held = portrait_state(conn)
    missing = [cv for cv in MUST_HAVE_PORTRAIT if not held.get(cv)]
    return {
        "planned_characters": totals.planned_characters,
        "planned_calls": totals.planned_calls,
        "calls": totals.calls,
        "filled": totals.filled,
        "broken": totals.broken,
        "missing": totals.missing,
        "failed": totals.failed,
        "failures": totals.failures[:5],
        "hourly_before": before,
        "hourly_after": budget.hourly_count(),
        "still_missing": pending(conn, every=True),
        "must_have_portrait": {cv: held.get(cv) for cv in MUST_HAVE_PORTRAIT},
        "unfilled": missing,
    }


def portrait_state(conn: psycopg.Connection) -> dict[int, bool]:
    with conn.cursor() as cur:
        cur.execute(
            "select cv_character_id, image_url is not null from cv.character"
            " where cv_character_id = any(%s)",
            (sorted((*MUST_HAVE_PORTRAIT, ALREADY_PORTRAITED)),),
        )
        return dict(cur.fetchall())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="run the passes, committed")
    parser.add_argument(
        "--portraits",
        action="store_true",
        help="run only the widened portrait pass (it spends ComicVine calls)",
    )
    parser.add_argument(
        "--no-portraits",
        action="store_true",
        help="apply the database passes and leave the portraits for a later run",
    )
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    print("crosswalk pins in the file:", [(e.cv, e.gcd) for e in crosswalk_pins()])
    print("cv_link pins in the file:", cv_link_pins())
    with psycopg.connect(url) as conn:
        if args.portraits:
            print("portraits:", portrait_pass(conn))
            show("after (committed)", counts(conn))
            return 0

        show("before", counts(conn))
        if args.apply:
            refuse_unless_measured(conn)
            # Close the read transaction first: `conn.transaction()` inside one is a
            # SAVEPOINT, and a savepoint is only as durable as the transaction around
            # it — which is how a killed portrait pass once took a finished apply with
            # it. Commit before, and commit after, so the passes stand on their own.
            conn.commit()
            with conn.transaction():
                print("passes:", apply_passes(conn))
            show("after the passes (committed)", counts(conn))
            if not args.no_portraits:
                conn.commit()
                print("portraits:", portrait_pass(conn))
                show("after the portraits (committed)", counts(conn))
        else:
            with conn.transaction(force_rollback=True):
                refuse_unless_measured(conn)
                print("rolled-back passes:", apply_passes(conn))
                show("after (rolled back, still inside the transaction)", counts(conn))
            show("still before (nothing kept)", counts(conn))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
