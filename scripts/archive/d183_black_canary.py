"""D183: ComicVine's Black Canary (4005-1689) belongs to the Dinah Laurel Lance page.

The owner's instruction (2026-11-28): "Black canary on comic vine should be this character
1689". Measured live 2026-11-29 before this change:

  canonical 33048784  gcd 6185   cv 1689  'Black Canary | Dinah Laurel Lance'
                                 131 credit rows, 97 of them ComicVine's, and a 0/0/0
                                 stats row — because `character_member` folds 6185 into
                                 33061628 (method 'person'), so the page a reader reaches
                                 is never this row
  canonical 33061628  gcd 32683   cv NULL  'Dinah Laurel Lance | DC, Black Canary'
                                 63 credit rows, 0 of them ComicVine's, 169 / 152 / 102
                                 — the D176 page three Dinah rows already fold into
  character_crosswalk          cv 1689 -> gcd 6185, method 'exact', confidence 0.950
  cv.issue_character           101 stored appearances for 1689

Two file entries carry the fix, and they are not interchangeable:

  * `db/character_crosswalk_overrides.yaml`  cv 1689 -> gcd 32683 — whose the id *is*. A
    file pin does not apply itself (D141's lesson), so this script writes it as method
    `manual` with the file's own note before anything reads the crosswalk.
  * `db/character_overrides.yaml`  `cv_link: gcd 32683 -> cv 1689` — the id that keeps the
    portrait and the outside link after a rebuild nulls one no live pair backs (D122).

The passes, in this order:

  1. `characters.write_pin` — the crosswalk row, first, because the merge derives
     `canonical_character.cv_character_id` *from* this table.
  2. `comicvine.characters.merge_character_credits` — **twice**, for D158's reason: its
     opening pin step refuses a ComicVine id another row still holds, so the first run
     clears 1689 off 33048784 (the crosswalk no longer backs it there) and the second run
     finds the field free and applies the `cv_link`.
  3. `comicvine.characters.merge_issue_credits` for every stored page crediting 1689 — the
     re-projection step, which by now should write nothing and is the check that it does.
  4. `character_stats.recompute` — the counts the pages print.

This script writes nothing of its own: every row comes from a pass a rebuild also runs.
No pass here makes a ComicVine call, so `cv.request_log` must not move (1715 / 66678 at the
time of writing, the baseline since the owner's own UI click).

    python scripts/d183_black_canary.py            # dry run: before, a rolled-back apply, after
    python scripts/d183_black_canary.py --apply    # the passes, committed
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
from longbox import character_merge, character_stats
from longbox.comicvine import characters as cv_characters
from longbox.comicvine.characters import merge_character_credits, merge_issue_credits

#: ComicVine's Black Canary — 4005-1689.
CV = 1689
#: The Dinah Laurel Lance page's row (canonical 33061628).
TARGET_GCD = 32683
#: The row the id currently sits on (canonical 33048784, a person member of 33061628).
SOURCE_GCD = 6185
#: Every GCD row the before/after tables watch: the two above plus the other two Dinahs
#: that already fold into the page, so an unrelated move would show.
WATCHED_GCD = (6185, 32683, 6688, 45979)


def crosswalk_pin() -> cv_characters.Pin:
    """The crosswalk pin this milestone applies, straight from the committed file."""
    for entry in cv_characters.load_pins(cv_characters.DEFAULT_OVERRIDES):
        if entry.cv == CV:
            if entry.gcd != TARGET_GCD:
                raise SystemExit(
                    f"db/character_crosswalk_overrides.yaml pins cv {CV} to gcd"
                    f" {entry.gcd}, not {TARGET_GCD} — the file is the decision"
                )
            return entry
    raise SystemExit(f"db/character_crosswalk_overrides.yaml has no pin for cv {CV}")


def cv_link_entry() -> int:
    """The `cv_link` the committed overrides file must carry, checked not assumed."""
    raw = character_merge.load_overrides(character_merge.DEFAULT_OVERRIDES)
    for gcd, cv, _note in raw.cv_link:
        if gcd == TARGET_GCD and cv == CV:
            return gcd
    raise SystemExit(
        f"db/character_overrides.yaml has no cv_link gcd {TARGET_GCD} -> cv {CV}"
    )


def credited_issues(conn: psycopg.Connection) -> list[int]:
    """Every stored ComicVine issue that credits this character, in id order."""
    with conn.cursor() as cur:
        cur.execute(
            "select distinct cv_issue_id from cv.issue_character"
            " where cv_character_id = %s order by 1",
            (CV,),
        )
        return [int(found[0]) for found in cur.fetchall()]


def counts(conn: psycopg.Connection) -> dict[str, object]:
    """The rows, the membership, the pages, the crosswalk and the budget."""
    with conn.cursor() as cur:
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
            (list(WATCHED_GCD), CV),
        )
        rows = cur.fetchall()
        cur.execute(
            """
            select m.gcd_character_id, m.canonical_id, m.method,
                   left(coalesce(m.notes, ''), 46)
            from character_member m
            where m.gcd_character_id = any(%s)
            order by 1
            """,
            (list(WATCHED_GCD),),
        )
        members = cur.fetchall()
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
        cur.execute(
            "select gcd_character_id, method, confidence, orphaned_at is not null,"
            " left(coalesce(notes, ''), 58)"
            " from character_crosswalk where cv_character_id = %s",
            (CV,),
        )
        crosswalk = cur.fetchall()
        cur.execute(
            """
            select s.canonical_character_id, count(*) rows,
                   count(distinct s.gcd_issue_id) issues
            from issue_story_character s
            where s.canonical_character_id = any(%s)
            group by 1 order by 1
            """,
            ([row[0] for row in rows] or [0],),
        )
        story = cur.fetchall()
        cur.execute("select count(*), max(id) from cv.request_log")
        log = cur.fetchone()
    return {
        "rows": rows,
        "members": members,
        "pages": pages,
        "crosswalk": crosswalk,
        "story": story,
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
    print(f"  character_crosswalk for cv {CV} (gcd, method, confidence, orphaned, note):")
    for row in data["crosswalk"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  story text on these rows (canonical, rows, issues):")
    for row in data["story"]:  # type: ignore[misc]
        print(f"    {row}")
    print(f"  cv.request_log (rows, max id): {data['request_log']}")


def apply_passes(conn: psycopg.Connection) -> dict[str, object]:
    """The pin, the two merges, the re-projection, the stats — in that order."""
    entry = crosswalk_pin()
    with conn.cursor() as cur:
        cv_characters.write_pin(cur, CV, TARGET_GCD, entry.note)
    first = merge_character_credits(conn)
    second = merge_character_credits(conn)
    reprojected = 0
    reprojected_rows = {"comicvine_rows_inserted": 0, "comicvine_rows_cleared": 0}
    for cv_issue_id in credited_issues(conn):
        result = merge_issue_credits(conn, cv_issue_id)
        reprojected += 1
        for key in reprojected_rows:
            reprojected_rows[key] += result[key]
    stats = character_stats.recompute(conn, dry_run=False)
    after = character_stats.drift(conn)
    return {
        "cv_link": f"gcd {TARGET_GCD} -> cv {CV}",
        "crosswalk_pin": f"cv {CV} -> gcd {TARGET_GCD}",
        #: (first run, second run) — the pair that shows where D158's guard bit.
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
        "characters_removed": first["characters_removed"]
        + second["characters_removed"],
        "cv_issues_reprojected": reprojected,
        "reprojected_rows": reprojected_rows,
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
    parser.add_argument("--apply", action="store_true", help="run the passes, committed")
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    print(f"cv_link in the file: gcd {cv_link_entry()} -> cv {CV}")
    pin = crosswalk_pin()
    print(f"crosswalk pin in the file: cv {pin.cv} -> gcd {pin.gcd}")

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
