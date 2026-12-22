"""D164: the five owner-reported character bundles, and the story-text audit.

The owner's report (2026-11-28) is five pages that print the wrong person. The driver's
finding: the CSVs are review *outputs*, not the cause. The causes are the two failure
modes the pins exist for — an exact-name crosswalk landing on an ambiguous persona, and
story text resolving to the wrong GCD row — and every fix is a pin, in the D141/D147/D152
shape:

  * `db/character_crosswalk_overrides.yaml` says which GCD row a ComicVine id *is*.
  * `db/character_overrides.yaml` `cv_link:` keeps that id on the row through a rebuild
    (the rebuild nulls an id no live pair backs).
  * `db/character_overrides.yaml` `text:` says which row a story-text word means.

Both files were written by hand for this milestone, with the measurements in their
comments; this script asserts them, then applies them:

  1. `characters.write_pin` — the four crosswalk rows, method `manual`. First, because
     `merge_character_credits` derives `canonical_character.cv_character_id` from this
     table: a merge before the pin would re-pair each id with the row it is moving off.
  2. `comicvine.characters.merge_character_credits` — **twice**, for D152's reason: the
     first run cannot apply a `cv_link` whose id another row still holds, and it clears
     that id; the second finds the field free.
  3. `comicvine.characters.merge_issue_credits` for each stored ComicVine page crediting
     the four ids — the re-projection step, which after the merges should write nothing.
  4. `characters.sync_characters` — re-resolves the story text through the `text:` pins
     and rebuilds the canonical rows the merges just wrote.

Where this milestone's live measurements disagree with the block's ids, the file pins
name the live row and the report says which and why (Two-Face: gcd 1191, not 30946;
Steel: the John Henry Irons persona gcd 28094, not the 3-credit row gcd 32615).

    python scripts/d164_chars.py            # dry run: before, a rolled-back apply, after
    python scripts/d164_chars.py --apply    # the passes, committed, then the counts

Local only: none of these passes makes a ComicVine call, so `cv.request_log` must not
move — 1623 / 66586 at the time of writing.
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

CROSSWALK_FILE = ROOT / "db" / "character_crosswalk_overrides.yaml"
OVERRIDES_FILE = ROOT / "db" / "character_overrides.yaml"

#: The four ComicVine ids, the GCD row each must open, and the words each bundle pins.
#: The ids are the block's; the Steel row is the persona measurement the report explains.
BUNDLES: dict[int, tuple[int, tuple[str, ...]]] = {
    1698: (5582, ("catwoman", "selina kyle")),
    5555: (1191, ("two-face",)),
    2351: (4314, ("supergirl",)),
    2031: (28094, ("steel", "john henry irons")),
}

#: Every gcd row the five pages involve, for the before/after table.
WATCHED_GCD = (5582, 30752, 26098, 65682, 1191, 29211, 30946, 30592, 13855, 4314, 32502, 28094, 32615, 5412, 12234)

#: The words the owner's report names, whether or not a pin covers them.
WORDS = ("catwoman", "selina kyle", "two-face", "supergirl", "steel", "john henry irons")


def bundle_pins() -> list[characters.Pin]:
    """The four crosswalk pins this bundle applies, straight from the committed file."""
    wanted = {cv: gcd for cv, (gcd, _words) in BUNDLES.items()}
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


def word_pins() -> dict[str, int]:
    """The story-text pins, and a check that each is the row the tables above expect."""
    pins = story_characters.text_pins()
    for cv, (gcd, words) in BUNDLES.items():
        for word in words:
            # The loader keys a pin on the *normalised* word ("two-face" is "two face").
            key = story_characters.normalise(word)
            if pins.get(key) != gcd:
                raise SystemExit(
                    f"{OVERRIDES_FILE.name} pins text '{word}' to {pins.get(key)}, "
                    f"not gcd {gcd} (the row cv {cv} opens)"
                )
    return pins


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
    """The five pages as the database holds them: identity, credits, reads, text."""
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
                   (select count(distinct r.canonical_issue_id)
                      from character_issue ci
                      join canonical_issue i on i.gcd_issue_id = ci.gcd_issue_id
                      join user_issue_read r on r.canonical_issue_id = i.id
                     where ci.canonical_character_id = cc.id) as read_issues
            from canonical_character cc
            where cc.gcd_character_id = any(%s)
            order by cc.gcd_character_id
            """,
            (list(WATCHED_GCD),),
        )
        rows = cur.fetchall()
        cur.execute(
            """
            select lower(s.name) as word,
                   coalesce(cc.id::text, 'unresolved') as who,
                   cc.name, cc.gcd_character_id, count(*) as rows
            from issue_story_character s
            left join canonical_character cc on cc.id = s.canonical_character_id
            where lower(s.name) = any(%s)
            group by 1, 2, 3, 4
            order by 1, 5 desc
            """,
            (list(WORDS),),
        )
        story = cur.fetchall()
        cur.execute(
            "select cv_character_id, gcd_character_id, method, confidence, orphaned_at"
            " from character_crosswalk where cv_character_id = any(%s) order by 1",
            (sorted(BUNDLES),),
        )
        crosswalk = cur.fetchall()
        cur.execute("select count(*), max(id) from cv.request_log")
        log = cur.fetchone()
    return {
        "rows": rows,
        "story": story,
        "crosswalk": crosswalk,
        "request_log": log,
    }


def show(label: str, data: dict[str, object]) -> None:
    print(f"--- {label}")
    print("  canonical rows (id, gcd, name, disambiguation, cv, credits, of them cv, read issues):")
    for row in data["rows"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  story text (word -> canonical, name, gcd, rows):")
    for row in data["story"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  character_crosswalk (cv, gcd, method, confidence, orphaned):")
    for row in data["crosswalk"]:  # type: ignore[misc]
        print(f"    {row}")
    print(f"  cv.request_log (rows, max id): {data['request_log']}")


def audit(conn: psycopg.Connection) -> dict[str, object]:
    """The block's bulk half: where a story-text word and the row it lands on disagree.

    Read-only, so the dry run prints the same table the apply does. The first table is
    the top hundred words by `issue_story_character` count whose resolved row prints a
    different name — the shape a wrong resolution takes. The second is every live
    crosswalk row whose note says the pairing was ambiguous when it was made.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            select lower(s.name) as word, count(*) as rows,
                   cc.id, cc.name, cc.gcd_character_id, cc.disambiguation,
                   (select count(*) from character_issue ci
                     where ci.canonical_character_id = cc.id) as credits
            from issue_story_character s
            join canonical_character cc on cc.id = s.canonical_character_id
            where lower(s.name) <> lower(cc.name)
            group by 1, 3, 4, 5, 6
            order by rows desc, word
            limit 100
            """,
        )
        mismatches = cur.fetchall()
        cur.execute(
            """
            select cv_character_id, gcd_character_id, method, notes
            from character_crosswalk
            where orphaned_at is null
              and notes ~* '(ambig|filed|several|language|not the|could be|either)'
            order by cv_character_id
            """,
        )
        ambiguous = cur.fetchall()
        cur.execute(
            """
            select count(*) from (
              select 1 from issue_story_character s
              join canonical_character cc on cc.id = s.canonical_character_id
              where lower(s.name) <> lower(cc.name)
              group by lower(s.name)
            ) words
            """
        )
        mismatch_total = cur.fetchone()[0]
        cur.execute("select count(*) from issue_story_character")
        story_total = cur.fetchone()[0]
    return {
        "mismatches": mismatches,
        "mismatch_total": mismatch_total,
        "story_total": story_total,
        "ambiguous": ambiguous,
    }


def show_audit(data: dict[str, object]) -> None:
    print("--- audit: story text whose row prints another name")
    print(
        f"  {data['mismatch_total']} distinct words disagree with the row they resolve to,"
        f" out of {data['story_total']} story-text rows; the top 100 by row count follow."
    )
    for word, rows, canonical, name, gcd, disambiguation, credits in data["mismatches"]:  # type: ignore[misc]
        print(
            f"    {word:<28} {rows:>4} rows -> {canonical} {name!r} / {disambiguation!r}"
            f" (gcd {gcd}, {credits} credits)"
        )
    print("--- audit: crosswalk rows whose own note flags an ambiguity")
    for cv, gcd, method, notes in data["ambiguous"]:  # type: ignore[misc]
        print(f"    cv {cv} -> gcd {gcd} [{method}] {(notes or '')[:160]}")


def apply_passes(conn: psycopg.Connection) -> dict[str, object]:
    """The pins, the merges, the re-projection, the rebuild — in the order given above."""
    pins = bundle_pins()
    with conn.cursor() as cur:
        for entry in pins:
            characters.write_pin(cur, entry.cv, entry.gcd, entry.note)
    first = merge_character_credits(conn)
    second = merge_character_credits(conn)
    reprojected = 0
    reprojected_rows = {"comicvine_rows_inserted": 0, "comicvine_rows_cleared": 0}
    for cv_character_id in sorted(BUNDLES):
        for cv_issue_id in credited_issues(conn, cv_character_id):
            result = merge_issue_credits(conn, cv_issue_id)
            reprojected += 1
            for key in reprojected_rows:
                reprojected_rows[key] += result[key]
    story = sync_characters(conn)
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
        "story_rows": story.get("story_rows"),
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

    print("crosswalk pins in the file:", [(e.cv, e.gcd) for e in bundle_pins()])
    file_words = {w: word_pins()[story_characters.normalise(w)]
                  for _cv, (_gcd, words) in BUNDLES.items() for w in words}
    print("text pins in the file:", file_words)
    with psycopg.connect(url) as conn:
        show("before", counts(conn))
        show_audit(audit(conn))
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
