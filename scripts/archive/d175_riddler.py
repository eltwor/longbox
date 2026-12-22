"""D175: put the main DC Riddler on gcd 9514 (and ComicVine's 3718), and keep him there.

The owner's report on `/characters/33062662` names a page labelled "Riddler | LEGO" that
prints Batman's issues, and the owner's own pointer settles which row is the man:
comics.org/character/9514/, "Edward Nigma | Riddler" (1948, aliases Edward Nygma / Edward
Nashton / Eddie Nygma). Measured live on 2026-11-28 before this bundle:

  gcd 9514   "Edward Nigma | Riddler"   six relations (9515 and 33724 alias it; 32449,
                                        35107, 36818 and 37586 are its republished-as rows),
                                        no story credit of its own, **no canonical row**
  gcd 26100  "Riddler | LEGO"           three story rows of its own, and the canonical row
                                        that held ComicVine's 3718: 53 ComicVine credit
                                        rows + 29 story-text ones = 82 issues / 81 on the
                                        shelf / 58 read on a "LEGO" label
  gcd 32449  "Edward Nigma | DC Comics, Le Sphinx"  72 credit rows, the sibling row the
                                        bracketed "Riddler [Edward Nigma]" text reached
  cv 3718    "Riddler"                  59 stored ComicVine appearances, every one a main
                                        DC volume (Batman 24, World's Finest 7, All-Star
                                        Batman 4, Infinite Crisis 3, ...)

Five file entries carry the fix, and they are not interchangeable:

  * `db/character_crosswalk_overrides.yaml`  cv 3718 -> gcd 9514 — whose id it *is*. A file
    pin does not apply itself (D141's lesson), so this script writes it as method `manual`
    with the file's own note before anything reads the crosswalk.
  * `db/character_overrides.yaml`  stand_alone: gcd 9514 and gcd 26100 — the anchor becomes
    a persona of its own (which is also what makes D142's materialise step create its
    canonical row, since a GCD row with no structured credit and no file entry has none),
    and the LEGO row stops being that persona.
  * `merge:` six entries keep gcd 9514 / member 9515, 32449, 33724, 35107, 36818, 37586 —
    one man's other filings, folded into the anchor by the pen rather than by a rule.
  * `cv_link: gcd 9514 -> cv 3718` — the id that keeps the portrait and the page after a
    rebuild nulls one no live pair backs (D122).
  * `text: riddler -> gcd 9514` — the word itself, which is what lifts the 97 story-text
    rows (71 bracketed on the sibling, 26 on the LEGO row) onto the anchor.

The passes, in this order, and why:

  1. `characters.write_pin` — the crosswalk row. It has to go first: the merge derives
     `canonical_character.cv_character_id` *from* this table.
  2. `characters.sync_characters` — one rebuild, which creates the 9514 row the file names,
     re-resolves the story text through the `text:` pin, applies the six merge entries and
     recomputes the stats. It runs before the credit merge because the merge cannot apply a
     `cv_link` for a canonical row that does not exist yet.
  3. `comicvine.characters.merge_character_credits` — **twice**. The first run cannot apply
     the `cv_link`: its opening pin step refuses an id another row already holds (33062662
     holds 3718 at the start), and it clears that id in the same run because the crosswalk
     no longer backs it. The second run finds the field free and applies the pin.
  4. `comicvine.characters.merge_issue_credits` for every stored page crediting 3718 — the
     block's own re-projection step, which by now writes nothing, and is the check that it
     writes nothing.
  5. `character_stats.recompute` — the counts the pages print.

This script writes nothing of its own: every row comes from a pass a rebuild also runs.

    python scripts/d175_riddler.py            # dry run: before, a rolled-back apply, after
    python scripts/d175_riddler.py --apply    # the passes, committed, then the counts

Local only: none of the passes makes a ComicVine call, so `cv.request_log` must not move.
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
from longbox.comicvine.characters import merge_character_credits, merge_issue_credits

#: ComicVine's Riddler — 4005-3718.
RIDDLER_CV = 3718
#: The row the owner points at: comics.org/character/9514/.
ANCHOR = 9514
#: "Riddler | LEGO", the page the owner reported.
LEGO = 26100
#: The rows this bundle watches: the anchor, the LEGO row, and every sibling that folds in.
WATCHED_GCD = (9514, 26100, 9515, 32449, 33724, 35107, 36818, 37586)
#: The two rival Riddlers this bundle deliberately leaves alone (animated, Batman '66).
UNTOUCHED = (36320, 65126)


def crosswalk_pin() -> characters.Pin:
    """The crosswalk pin this bundle applies, straight from the committed file."""
    for entry in characters.load_pins(characters.DEFAULT_OVERRIDES):
        if entry.cv == RIDDLER_CV:
            if entry.gcd != ANCHOR:
                raise SystemExit(
                    f"db/character_crosswalk_overrides.yaml pins cv {RIDDLER_CV} to"
                    f" gcd {entry.gcd}, not {ANCHOR} — the file is the decision"
                )
            return entry
    raise SystemExit(
        f"db/character_crosswalk_overrides.yaml has no pin for cv {RIDDLER_CV}"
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


def shape(conn: psycopg.Connection) -> dict[int, tuple]:
    """Every canonical row as `id -> (gcd, cv, name, disambiguation, credits)`."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select cc.id, cc.gcd_character_id, cc.cv_character_id, cc.name,
                   cc.disambiguation,
                   (select count(*) from character_issue ci
                     where ci.canonical_character_id = cc.id)
            from canonical_character cc
            """
        )
        return {row[0]: row for row in cur.fetchall()}


def frame_diff(
    before: dict[int, tuple], after: dict[int, tuple]
) -> dict[str, list[tuple]]:
    """The rows the passes created and the rows they deleted, named."""
    return {
        "created": [after[key] for key in sorted(set(after) - set(before))],
        "deleted": [before[key] for key in sorted(set(before) - set(after))],
    }


def counts(conn: psycopg.Connection) -> dict[str, object]:
    with conn.cursor() as cur:
        # The rows themselves: who they are, what they hold, what their page prints.
        cur.execute(
            """
            select cc.id, cc.gcd_character_id, cc.cv_character_id, cc.name,
                   cc.disambiguation,
                   (select count(*) from character_issue ci
                     where ci.canonical_character_id = cc.id) credits,
                   (select count(*) from character_issue ci
                     where ci.canonical_character_id = cc.id
                       and ci.source = 'comicvine') comicvine_credits
            from canonical_character cc
            where cc.gcd_character_id = any(%s) or cc.cv_character_id = %s
            order by cc.id
            """,
            (list(WATCHED_GCD), RIDDLER_CV),
        )
        rows = cur.fetchall()
        # The membership, in both directions.
        cur.execute(
            """
            select m.gcd_character_id, m.canonical_id, m.method, left(coalesce(m.notes, ''), 46)
            from character_member m
            where m.gcd_character_id = any(%s) or m.canonical_id = any(%s)
            order by 1
            """,
            (list(WATCHED_GCD), [row[0] for row in rows] or [0]),
        )
        members = cur.fetchall()
        # What each page a reader reaches prints.
        cur.execute(
            """
            select canonical_id, count(*) issues,
                   count(*) filter (where on_shelf) shelf,
                   count(*) filter (where read) read
            from v_character_issue where canonical_id = any(%s)
            group by 1 order by 1
            """,
            ([row[0] for row in rows] or [0],),
        )
        pages = cur.fetchall()
        # The story text that names a Riddler, by the row it lands on.
        cur.execute(
            """
            select s.canonical_character_id, lower(s.name), count(*) rows,
                   count(distinct s.gcd_issue_id) issues
            from issue_story_character s
            where lower(s.name) like '%%riddler%%'
               or lower(s.name) like '%%nygma%%'
               or lower(s.name) like '%%nigma%%'
            group by 1, 2 order by 3 desc, 2
            """
        )
        story = cur.fetchall()
        cur.execute(
            "select gcd_character_id, method, confidence, orphaned_at is not null,"
            " left(coalesce(notes, ''), 60)"
            " from character_crosswalk where cv_character_id = %s",
            (RIDDLER_CV,),
        )
        crosswalk = cur.fetchall()
        cur.execute("select count(*), max(id) from cv.request_log")
        log = cur.fetchone()
    return {
        "rows": rows,
        "members": members,
        "pages": pages,
        "story": story,
        "crosswalk": crosswalk,
        "request_log": log,
    }


def show(label: str, data: dict[str, object]) -> None:
    print(f"--- {label}")
    print("  canonical rows (id, gcd, cv, name, disambiguation, credit rows, of them comicvine):")
    for row in data["rows"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  membership (gcd row -> canonical, method, note):")
    for row in data["members"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  pages (canonical, issues, on shelf, read):")
    for row in data["pages"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  story text naming a Riddler (canonical, entry, rows, issues):")
    for row in data["story"]:  # type: ignore[misc]
        print(f"    {row}")
    print(f"  character_crosswalk for cv {RIDDLER_CV}: {data['crosswalk']}")
    print(f"  cv.request_log (rows, max id): {data['request_log']}")


def apply_passes(conn: psycopg.Connection) -> dict[str, object]:
    """The pin, the rebuild, the two merges, the re-projection, the stats — in that order.

    The order is the milestone's, and step 2 sits in the middle of it on purpose: gcd 9514
    has no `canonical_character` row before the rebuild, and both the `cv_link` pin and the
    credit projection are keyed on that row's id. The merge runs **twice** for D158's reason
    (see the module docstring): the first run clears the id off 33062662, the second applies
    the pin.
    """
    entry = crosswalk_pin()
    with conn.cursor() as cur:
        characters.write_pin(cur, RIDDLER_CV, ANCHOR, entry.note)
    story = sync_characters(conn)
    first = merge_character_credits(conn)
    second = merge_character_credits(conn)
    reprojected = 0
    reprojected_rows = {"comicvine_rows_inserted": 0, "comicvine_rows_cleared": 0}
    for cv_issue_id in credited_issues(conn, RIDDLER_CV):
        result = merge_issue_credits(conn, cv_issue_id)
        reprojected += 1
        for key in reprojected_rows:
            reprojected_rows[key] += result[key]
    stats = character_stats.recompute(conn, dry_run=False)
    after = character_stats.drift(conn)
    return {
        "crosswalk_pin": f"cv {RIDDLER_CV} -> gcd {ANCHOR}",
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
        "characters_from_text": story["characters_from_text"],
        "characters_removed": story["characters_removed"],
        "appearances_inserted": story["appearances_inserted"],
        "appearances_cleared": story["appearances_cleared"],
        "story_characters_inserted": story["story_characters_inserted"],
        "story_characters_cleared": story["story_characters_cleared"],
        "story_text_pins": story["story_text_pins"],
        "story_text_pins_skipped": story["story_text_pins_skipped"],
        "merge": story["merge"],
        #: the drift the recompute *found* (it returns what it measured before applying).
        "stats_before": {
            "characters": stats.characters,
            "missing": stats.missing,
            "extra": stats.extra,
            "changed": stats.changed,
        },
        #: and the drift the run left: the done-check's 0/0/0.
        "stats_after": {
            "characters": after.characters,
            "missing": after.missing,
            "extra": after.extra,
            "changed": after.changed,
            "persona_missing": after.persona_missing,
            "persona_changed": after.persona_changed,
        },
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

    with psycopg.connect(url) as conn:
        show("before", counts(conn))
        rows = shape(conn)
        if args.apply:
            with conn.transaction():
                print("passes:", apply_passes(conn))
            print("canonical rows created/deleted:", frame_diff(rows, shape(conn)))
            show("after (committed)", counts(conn))
        else:
            with conn.transaction(force_rollback=True):
                print("rolled-back passes:", apply_passes(conn))
                print("canonical rows created/deleted:", frame_diff(rows, shape(conn)))
                show("after (rolled back, still inside the transaction)", counts(conn))
            show("still before (nothing kept)", counts(conn))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
