"""D176: fold the five split personas the owner reported, dry run and apply.

The owner's report of 2026-11-28 names five pages that are two filings of one person. Each
split row is a persona of its own because nothing folds it: the name pass wants the *person*
to agree, and these rows disagree by construction — one files the name, the other the mask.

  Harvey Dent      33045587 (gcd 5941, 97 credits, all GCD text: 'Two-Face [Harvey Dent]'
                   73/72, 'Harvey Dent' 12/12, 'Judge Dent [Harvey Dent]' 3/3, ...) and
                   its relation member 30946  ->  Two-Face 33092715 (gcd 1191, cv 5555,
                   190 credits)
  Black Canary     33088986 (gcd 6688, 70 credits: 'Black Canary [Dinah Lance]' 42/39,
                   'Black Canary [Dinah Laurel Lance]' 20/20)  ->
                   Dinah Laurel Lance 33061628 (gcd 32683, who already hosts the person
                   members 6185 and 45979 — gcd 6185 is 33048784's own row too, the mutual
                   pair the block flags)
  Starfire         33034510 (gcd 36265, 93 credits: "Starfire [Koriand'r]" 74/73)  ->
                   Starfire 33052689 (gcd 6857, cv 2389)
  Hawkman          33089700 (gcd 7824, 65 credits: 'Hawkman [Carter Hall]' 50/49, plus the
                   person members 43640/43641/77863)  ->  Katar Hol 33051808 (gcd 5981,
                   cv 81180, who already hosts the rival rows 6199 and 70009). One page, per
                   the owner's 2026-11-28 decision. gcd 43640 is 33063817's own row too.
  Elongated Man    33044642 (gcd 11622, 35 credits, all GCD text: 'Ralph Dibny' 19/19,
                   'Elongated Man [Ralph Dibny]' 16/16)  ->  ComicVine's Elongated Man
                   465316 (cv 4437, **gcd NULL** — 46 credits, every one ComicVine's).

The file entries are five `merge` lines, and no `never_merge` line: a floor naming the same
pair is the opposite statement and cancels the merge (measured on the first dry run, where
all five members stayed their own pages), so `keep` names the page the owner named — one of
them keyed `cv:4437` because that page has no GCD row. Nothing else is needed: the split rows
already resolve their own story text, and `v_character_issue`
rolls a member's rows onto its page, so the fold is the whole fix. The family each member
carries — a relation member (30946) or a person's other filings (43640/43641/77863,
22772/39532/47278/47279/77862) — follows the entry by D169's rule.

One pass, because no ComicVine id moves: `characters.sync_characters` re-applies the merge,
re-resolves the text and recomputes the stats in its own transaction. Nothing here is local
to this script; every row comes from the pass a rebuild also runs.

    python scripts/d176_folds.py            # dry run: before, a rolled-back apply, after
    python scripts/d176_folds.py --apply    # the pass, committed, then the counts

No ComicVine call anywhere in this script, so `cv.request_log` must not move.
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

#: The five pairs: `(keep_ref, member_gcd, label)`. `keep_ref` is the file's own reference.
PAIRS: tuple[tuple[tuple[str, int], int, str], ...] = (
    (("gcd", 1191), 5941, "Harvey Dent 33045587 -> Two-Face 33092715"),
    (("gcd", 32683), 6688, "Dinah Lance 33088986 -> Dinah Laurel Lance 33061628"),
    (("gcd", 6857), 36265, "Koriand'r 33034510 -> Starfire 33052689"),
    (("gcd", 5981), 7824, "Carter Hall 33089700 -> Katar Hol 33051808"),
    (("cv", 4437), 11622, "Ralph Dibny 33044642 -> Elongated Man 465316"),
)

#: The pages this milestone watches, including the two mutual-pair rows the block names.
PAGES = (33045587, 33092715, 33088986, 33061628, 33034510, 33052689,
         33089700, 33051808, 33044642, 465316, 33048784, 33063817)

#: The story-text variants the fold needs pinned, `(variant, gcd_of_the_page)`.
PINS = (
    ("harvey dent", 1191),
    ("dinah lance", 32683),
    ("dinah laurel lance", 32683),
    ("koriand'r", 6857),
    ("carter hall", 5981),
)

#: Every GCD row whose membership this milestone can move: the five members, their relation
#: member, and the person filings that ride along.
WATCHED_GCD = (1191, 5941, 30946, 32683, 6688, 6185, 45979, 6857, 36265,
               5981, 7824, 43640, 43641, 77863, 6199, 70009,
               11622, 22772, 39532, 47278, 47279, 77862)


def normalised_pins() -> list[tuple[str, int]]:
    """`PINS` in the form both the file loader and the resolver compare.

    `story_characters.normalise` is the key: it strips punctuation, so "Koriand'r" is
    filed as `koriand r`, and the file's own loader normalises what the owner writes.
    """
    from longbox.story_characters import normalise

    return [(normalise(name), gcd) for name, gcd in PINS]


def file_entries() -> dict[str, object]:
    """The entries this milestone needs, read back from the committed file."""
    from longbox import character_merge

    entries = character_merge.load_overrides(character_merge.DEFAULT_OVERRIDES)
    merges = {(ref, member) for ref, member, _note in entries.merge}
    nevers = {(ref, member) for ref, member, _note in entries.never}
    missing = [pair for pair in PAIRS if (pair[0], pair[1]) not in merges]
    if missing:
        raise SystemExit(
            "db/character_overrides.yaml is missing a merge entry for: "
            + "; ".join(f"keep {keep} / member {member}" for keep, member, _ in missing)
        )
    # A `never_merge` naming the same pair is the floor under a *fold*, so it would cancel
    # the merge (D134 turns it into "needs review"); the file must not carry both.
    contradicted = [pair for pair in PAIRS if (pair[0], pair[1]) in nevers]
    if contradicted:
        raise SystemExit(
            "db/character_overrides.yaml also has a never_merge floor for: "
            + "; ".join(f"keep {keep} / member {member}" for keep, member, _ in contradicted)
        )
    pins = {(name, gcd_id) for name, gcd_id, _note in entries.text}
    missing_pins = [pin for pin in normalised_pins() if pin not in pins]
    if missing_pins:
        raise SystemExit(
            "db/character_overrides.yaml is missing a text pin for: "
            + "; ".join(f"{name} -> gcd {gcd}" for name, gcd in missing_pins)
        )
    return {
        "merge": [f"{keep[0]}:{keep[1]} / {member}" for keep, member, _ in PAIRS],
        "text": [f"{name} -> gcd {gcd}" for name, gcd in PINS],
    }


def counts(conn: psycopg.Connection) -> dict[str, object]:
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
            where cc.id = any(%s) or cc.gcd_character_id = any(%s)
            order by cc.id
            """,
            (list(PAGES), list(WATCHED_GCD)),
        )
        rows = cur.fetchall()
        cur.execute(
            """
            select m.gcd_character_id, m.canonical_id, m.method,
                   left(coalesce(m.notes, ''), 44)
            from character_member m where m.gcd_character_id = any(%s) order by 1
            """,
            (list(WATCHED_GCD),),
        )
        members = cur.fetchall()
        cur.execute(
            """
            select canonical_id, count(*) issues,
                   count(*) filter (where on_shelf) shelf,
                   count(*) filter (where read) read
            from v_character_issue where canonical_id = any(%s) group by 1 order by 1
            """,
            (list(PAGES),),
        )
        pages = cur.fetchall()
        cur.execute(
            """
            select s.canonical_character_id, lower(s.name), count(*) rows,
                   count(distinct s.gcd_issue_id) issues
            from issue_story_character s
            where s.canonical_character_id = any(%s)
            group by 1, 2 order by 1, 3 desc
            """,
            (list(PAGES),),
        )
        story = cur.fetchall()
        cur.execute("select count(*), max(id) from cv.request_log")
        log = cur.fetchone()
    return {
        "rows": rows,
        "members": members,
        "pages": pages,
        "story": story,
        "request_log": log,
    }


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


def frame_diff(before: dict[int, tuple], after: dict[int, tuple]) -> dict[str, list[tuple]]:
    """The rows the pass created and the rows it deleted, named."""
    return {
        "created": [after[key] for key in sorted(set(after) - set(before))],
        "deleted": [before[key] for key in sorted(set(before) - set(after))],
    }


def show(label: str, data: dict[str, object]) -> None:
    print(f"--- {label}")
    print("  canonical rows (id, gcd, cv, name, disambiguation, credits, of them comicvine):")
    for row in data["rows"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  membership (gcd row -> canonical, method, note):")
    for row in data["members"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  pages (canonical, issues, on shelf, read):")
    for row in data["pages"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  story text on those pages (canonical, entry, rows, issues):")
    for row in data["story"]:  # type: ignore[misc]
        print(f"    {row}")
    print(f"  cv.request_log (rows, max id): {data['request_log']}")


def apply_pass(conn: psycopg.Connection) -> dict[str, object]:
    """One rebuild: the merge the file now holds, the text, the credits, the stats."""
    story = sync_characters(conn)
    drift = character_stats.drift(conn)
    return {
        "merge": story["merge"],
        "characters_removed": story["characters_removed"],
        "characters_renamed": story["characters_renamed"],
        "appearances_inserted": story["appearances_inserted"],
        "appearances_cleared": story["appearances_cleared"],
        "story_characters_inserted": story["story_characters_inserted"],
        "story_characters_cleared": story["story_characters_cleared"],
        "stats_rebuilt": story["stats_rebuilt"],
        "drift": {
            "characters": drift.characters,
            "missing": drift.missing,
            "extra": drift.extra,
            "changed": drift.changed,
            "persona_missing": drift.persona_missing,
            "persona_changed": drift.persona_changed,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="run the pass, committed")
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    print("file entries:", file_entries())
    with psycopg.connect(url) as conn:
        show("before", counts(conn))
        rows = shape(conn)
        if args.apply:
            with conn.transaction():
                print("pass:", apply_pass(conn))
            print("canonical rows created/deleted:", frame_diff(rows, shape(conn)))
            show("after (committed)", counts(conn))
        else:
            with conn.transaction(force_rollback=True):
                print("rolled-back pass:", apply_pass(conn))
                print("canonical rows created/deleted:", frame_diff(rows, shape(conn)))
                show("after (rolled back, still inside the transaction)", counts(conn))
            show("still before (nothing kept)", counts(conn))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
