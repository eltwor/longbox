"""D152: move the Joker survivor to gcd 32472 — dry run and apply.

The owner's decision on D147's question: the row the dump files as "Joker | DC" is the one
that survives, and ComicVine's Joker (4005-1702) moves to it. Three entries carry that, and
all three have to be live for the move to hold:

  * `db/character_crosswalk_overrides.yaml`  cv 1702 -> gcd 32472 — the pair. A file pin
    does not apply itself (D141's lesson), so this script writes it as method `manual`
    with the file's own note before anything reads the crosswalk.
  * `db/character_overrides.yaml`  cv_link: gcd 32472 -> cv 1702 — the id that keeps the
    portrait, which `merge_character_credits` would otherwise clear as un-paired.
  * `db/character_overrides.yaml`  text: joker -> gcd 32472 — the story-text word.

Three passes, in this order:

  1. `characters.write_pin` — the crosswalk row. It has to go first: `merge_character_credits`
     derives `canonical_character.cv_character_id` *from* this table, so a merge before the
     pin would re-pair 1702 with the row it is being moved off.
  2. `comicvine.characters.merge_character_credits` — clears the cv id the crosswalk no
     longer backs and re-projects the stored ComicVine credit rows onto the surviving
     persona. Run **twice**: see `apply_passes` for why the first run cannot also apply
     the `cv_link` pin, and why the second run moves nothing else.
  3. `comicvine.characters.merge_issue_credits` for each of the stored pages crediting
     1702 — the block's own re-projection step, and by now the check that it writes
     nothing.
  4. `characters.sync_characters` — re-resolves the story text through the `text:` pin, so
     the 323 `issue_story_character` rows naming the Joker land on 33039935 and volume 796
     draws one chip.

This script writes nothing of its own; every row comes from a pass that a rebuild also runs.

    python scripts/d152_joker.py            # dry run: before, a rolled-back apply, after
    python scripts/d152_joker.py --apply    # the passes, committed, then the counts

Local only: none of the three passes makes a ComicVine call, so `cv.request_log` must not
move.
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
from longbox import story_characters
from longbox.characters import sync_characters
from longbox.comicvine import characters
from longbox.comicvine.characters import merge_character_credits, merge_issue_credits

#: ComicVine's Joker.
JOKER_CV = 1702
#: The survivor: gcd 32472, "Joker | DC" — canonical 33039935 after D147's rebuild.
SURVIVOR = 32472
#: The row the word used to reach — canonical 33065379, which D147's pin named.
DETAIL = 33298
#: "Joker | LEGO" — the lowest id, which is what "Joker" answered before D143.
LEGO = 26109
JOKER_ROWS = (LEGO, SURVIVOR, DETAIL)

#: Every spelling the parsed text actually writes.
NAMES = ("Joker", "The Joker", "the Joker")

#: Batman (1940), the volume the owner's report names.
BATMAN = 796


def crosswalk_pin() -> characters.Pin:
    """The crosswalk pin this bundle applies, straight from the committed file."""
    for entry in characters.load_pins(characters.DEFAULT_OVERRIDES):
        if entry.cv == JOKER_CV:
            if entry.gcd != SURVIVOR:
                raise SystemExit(
                    f"db/character_crosswalk_overrides.yaml pins cv {JOKER_CV} to "
                    f"gcd {entry.gcd}, not {SURVIVOR} — the file is the decision"
                )
            return entry
    raise SystemExit(
        f"db/character_crosswalk_overrides.yaml has no pin for cv {JOKER_CV}"
    )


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
    with conn.cursor() as cur:
        cur.execute(
            """
            select coalesce(s.canonical_character_id::text, 'unresolved') as who,
                   count(*), count(distinct s.gcd_issue_id)
            from issue_story_character s
            where s.name = any(%s)
            group by 1 order by 2 desc
            """,
            (list(NAMES),),
        )
        story = cur.fetchall()
        cur.execute(
            """
            select cc.id, cc.gcd_character_id, cc.cv_character_id,
                   (select count(*) from character_issue ci
                     where ci.canonical_character_id = cc.id),
                   (select count(*) from character_issue ci
                     where ci.canonical_character_id = cc.id
                       and ci.source = 'comicvine')
            from canonical_character cc
            where cc.gcd_character_id = any(%s)
            order by cc.gcd_character_id
            """,
            (list(JOKER_ROWS),),
        )
        rows = cur.fetchall()
        cur.execute(
            """
            select cc.id, cc.gcd_character_id, cc.name, cc.cv_character_id,
                   count(distinct ch.gcd_issue_id)
            from character_issue ch
            join canonical_character cc on cc.id = ch.canonical_character_id
            join canonical_issue ci on ci.gcd_issue_id = ch.gcd_issue_id
            join canonical_series cs on cs.id = ci.canonical_series_id
            where cs.cv_volume_id = %s and cc.name ilike 'joker'
            group by 1, 2, 3, 4 order by 5 desc
            """,
            (BATMAN,),
        )
        cast = cur.fetchall()
        cur.execute(
            "select gcd_character_id, method, confidence from character_crosswalk"
            " where cv_character_id = %s and orphaned_at is null",
            (JOKER_CV,),
        )
        crosswalk = cur.fetchall()
        cur.execute("select count(*) from cv.request_log")
        log = cur.fetchone()[0]
    return {
        "story": story,
        "rows": rows,
        "cast": cast,
        "crosswalk": crosswalk,
        "request_log": log,
    }


def show(label: str, data: dict[str, object]) -> None:
    print(f"--- {label}")
    print("  issue_story_character naming " + " / ".join(f"'{n}'" for n in NAMES) + ":")
    for who, rows, issues in data["story"]:  # type: ignore[misc]
        print(f"    canonical {who:<10} {rows:>4} rows  {issues:>4} issues")
    print(
        "  the three Joker rows (canonical, gcd, cv id, credit rows, of them comicvine):"
    )
    for row in data["rows"]:  # type: ignore[misc]
        print(f"    {row}")
    print(f"  character_crosswalk for cv {JOKER_CV}: {data['crosswalk']}")
    print(
        f"  volume {BATMAN}'s cast, Joker rows (canonical, gcd, name, cv id, issues):"
    )
    for row in data["cast"]:  # type: ignore[misc]
        print(f"    {row}")
    print(f"  cv.request_log: {data['request_log']}")


def apply_passes(conn: psycopg.Connection) -> dict[str, object]:
    """The pin, the merge, the sync — in the order the docstring gives and why.

    The merge runs **twice**, and the block's `cv_link` entry is why. Its opening pin step
    refuses to write a ComicVine id that another row already holds — `cv_character_id` is
    unique, and the pass may not take a credit off a person to satisfy an override — and it
    reads the state at the start of its own run, where 33065379 still holds 1702. The same
    run then clears that id (the crosswalk no longer backs it) and re-projects the credits
    through the crosswalk, so what is left is one row: 33039935, right in everything but
    the id. The second run finds 33065379 empty and applies the pin. Nothing moves twice:
    the credit projection is keyed on the crosswalk, which the first run already honoured.
    """
    entry = crosswalk_pin()
    with conn.cursor() as cur:
        characters.write_pin(cur, JOKER_CV, SURVIVOR, entry.note)
    first = merge_character_credits(conn)
    second = merge_character_credits(conn)
    # The block's own wording: re-project the stored ComicVine pages that credit 1702.
    # After the two character merges this re-writes nothing — that is the check.
    reprojected = 0
    reprojected_rows = {"comicvine_rows_inserted": 0, "comicvine_rows_cleared": 0}
    for cv_issue_id in credited_issues(conn, JOKER_CV):
        result = merge_issue_credits(conn, cv_issue_id)
        reprojected += 1
        for key in reprojected_rows:
            reprojected_rows[key] += result[key]
    story = sync_characters(conn)
    return {
        "crosswalk_pin": f"cv {JOKER_CV} -> gcd {SURVIVOR}",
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
        "characters_created": first["characters_created"]
        + second["characters_created"],
        "cv_issues_reprojected": reprojected,
        "reprojected_rows": reprojected_rows,
        "story_text_pins": story["story_text_pins"],
        "story_text_pins_skipped": story["story_text_pins_skipped"],
        "story_characters_inserted": story["story_characters_inserted"],
        "story_characters_cleared": story["story_characters_cleared"],
        "appearances_inserted": story["appearances_inserted"],
        "appearances_cleared": story["appearances_cleared"],
        "characters_removed": story["characters_removed"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply", action="store_true", help="run the passes, committed"
    )
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    print("text pins:", story_characters.text_pins())
    print("cv links:", characters.cv_links())
    with psycopg.connect(url) as conn:
        show("before", counts(conn))
        if args.apply:
            with conn.transaction():
                print("passes:", apply_passes(conn))
            show("after (committed)", counts(conn))
        else:
            with conn.transaction(force_rollback=True):
                print("rolled-back passes:", apply_passes(conn))
                show("after (rolled back, still inside the transaction)", counts(conn))
            show("still before (nothing kept)", counts(conn))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
