"""D174: Wonder Woman's "diana" story variants, and three pages of their own.

The owner's report (2026-11-28, `/characters/33082008`) is the Charlton huntress who
called herself Diana (gcd 32488, canonical 33082008, cv 74463). The dump has no name
detail for "Diana of Themyscira", so `resolve`'s trailing-word rule walked both
"Wonder Woman [Diana]" and "Wonder Woman [Diana of Themyscira]" down to the plain
"diana" bucket — five rows, lowest id 32488 — and 73 of the Charlton row's 127 issues
are read Wonder Woman / Wonder Girl books.

Two halves, one sync:

  * `text:` pins, `diana`, `diana of themyscira`, `diana of lost themyscira` and
    `princess diana` -> gcd:531 (canonical 33055372, cv 2048), plus a `never_merge`
    floor keep gcd:531 / member gcd:32488. Measured with the resolver itself before
    writing anything: 140 entries move 32488 -> 531, and 18 move 33069088 ("Princess |
    Battle of the Planets", gcd 20898, reached through the "princess" bucket).
  * D174's addendum: `stand_alone` for gcd 18297, 7188 and 77498 — the remaining three
    of D172's four proposed lines. Each is a `relation` member of the page beside it
    (33050387, 33082500, 33061630) while its own canonical (33045223, 33041109,
    33094180) holds the appearances a reader wants; naming them their own personas is
    what collapses each pair onto the named page.

`characters.sync_characters` is the one pass that does both: it re-resolves the story
text through the pins, rebuilds `character_issue` and `canonical_character_name`, re-runs
the merge (so the three stand_alone rows are written) and rebuilds `character_stats` in
the same transaction. No ComicVine call is made, so `cv.request_log` must not move
(1714 / 66677 at the time of writing).

    python scripts/d174_diana.py            # dry run: before, a rolled-back sync, after
    python scripts/d174_diana.py --apply    # the sync, committed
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
from longbox import character_merge, story_characters
from longbox.characters import sync_characters

OVERRIDES_FILE = ROOT / "db" / "character_overrides.yaml"

#: The four words, the GCD row each must mean, and the canonical row that GCD id is.
PINS: dict[str, tuple[int, int]] = {
    "diana": (531, 33055372),
    "diana of themyscira": (531, 33055372),
    "diana of lost themyscira": (531, 33055372),
    "princess diana": (531, 33055372),
}

#: The floor: Charlton's Diana is not Wonder Woman.
NEVER: tuple[tuple[str, int], int] = (("gcd", 531), 32488)

#: D174's addendum: the row, and the page it must become.
ALONE: dict[int, int] = {18297: 33045223, 7188: 33041109, 77498: 33094180}

#: The pages the before/after table watches: the two Wonder Women, the Battle of the
#: Planets "Princess" the word used to reach, and the three addendum pages.
WATCHED = (33055372, 33082008, 33069088, 33045223, 33041109, 33094180, 33050387, 33082500, 33061630)

#: Every gcd row whose membership row this milestone touches.
WATCHED_GCD = (531, 32488, 18297, 7188, 77498, 20898, 37167, 6526, 77499)


def file_entries() -> dict[str, object]:
    """The three kinds of entry this milestone needs, read back from the committed file."""
    overrides = character_merge.load_overrides(OVERRIDES_FILE)
    pins = story_characters.text_pins()
    for word, (gcd, _canonical) in PINS.items():
        if pins.get(story_characters.normalise(word)) != gcd:
            raise SystemExit(
                f"{OVERRIDES_FILE.name} pins '{word}' to "
                f"{pins.get(story_characters.normalise(word))}, not gcd {gcd}"
            )
    never = [(keep, member) for keep, member, _note in overrides.never]
    if NEVER not in never:
        raise SystemExit(f"{OVERRIDES_FILE.name} has no never_merge entry for {NEVER}")
    alone = {gcd: note for (kind, gcd), note in overrides.stand_alone if kind == "gcd"}
    missing = sorted(set(ALONE) - set(alone))
    if missing:
        raise SystemExit(f"{OVERRIDES_FILE.name} has no stand_alone for {missing}")
    return {"pins": {w: pins[story_characters.normalise(w)] for w in PINS}, "never": NEVER,
            "stand_alone": sorted(ALONE)}


def membership(conn: psycopg.Connection) -> dict[int, tuple]:
    """The watched rows' membership: who folds into whom, and why."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select m.gcd_character_id, m.canonical_id, m.method, m.notes,
                   cc.name, cc.disambiguation
            from character_member m
            join canonical_character cc on cc.id = m.canonical_id
            where m.gcd_character_id = any(%s)
            order by m.gcd_character_id
            """,
            (list(WATCHED_GCD),),
        )
        return {row[0]: row[1:] for row in cur.fetchall()}


def counts(conn: psycopg.Connection) -> dict[str, object]:
    with conn.cursor() as cur:
        cur.execute(
            """
            select cc.id, cc.gcd_character_id, cc.name, cc.disambiguation,
                   cc.cv_character_id,
                   (select count(*) from character_issue ci
                     where ci.canonical_character_id = cc.id) as credits,
                   (select count(*) from character_issue ci
                     where ci.canonical_character_id = cc.id and ci.source = 'comicvine') as cv
            from canonical_character cc
            where cc.id = any(%s)
            order by cc.id
            """,
            (list(WATCHED),),
        )
        rows = cur.fetchall()
        cur.execute(
            """
            select canonical_id, count(*) as issues,
                   count(*) filter (where on_shelf) as on_shelf,
                   count(*) filter (where read) as read
            from v_character_issue where canonical_id = any(%s) group by 1 order by 1
            """,
            (list(WATCHED),),
        )
        pages = cur.fetchall()
        cur.execute(
            """
            select s.canonical_character_id, lower(s.name), count(*) as rows,
                   count(distinct s.gcd_issue_id) as issues
            from issue_story_character s
            where s.canonical_character_id = any(%s)
              and (lower(s.name) like '%%diana%%' or lower(s.name) like '%%princess diana%%')
            group by 1, 2 order by 1, 3 desc
            """,
            ([33055372, 33082008, 33069088],),
        )
        story = cur.fetchall()
        cur.execute("select count(*), max(id) from cv.request_log")
        log = cur.fetchone()
    return {"rows": rows, "pages": pages, "story": story, "request_log": log}


def show(label: str, data: dict[str, object]) -> None:
    print(f"--- {label}")
    print("  rows (canonical, gcd, name, disambiguation, cv, credits, of them cv):")
    for row in data["rows"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  the pages (canonical, issues, on shelf, read):")
    for row in data["pages"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  story text naming a Diana (canonical, entry, story rows, issues):")
    for row in data["story"]:  # type: ignore[misc]
        print(f"    {row}")
    print(f"  cv.request_log (rows, max id): {data['request_log']}")


def credits(conn: psycopg.Connection) -> dict[int, tuple[int, int]]:
    """Every canonical row's credits, before or after, for the diff that proves the rest."""
    with conn.cursor() as cur:
        cur.execute(
            "select canonical_character_id, count(*),"
            " count(*) filter (where source = 'comicvine')"
            " from character_issue group by 1"
        )
        return {row[0]: (row[1], row[2]) for row in cur.fetchall()}


def moved(before: dict[int, tuple[int, int]], after: dict[int, tuple[int, int]]) -> list[tuple]:
    keys = sorted(set(before) | set(after))
    return [
        (key, before.get(key, (0, 0)), after.get(key, (0, 0)))
        for key in keys
        if before.get(key, (0, 0)) != after.get(key, (0, 0))
    ]


def member_diff(before: dict[int, tuple], after: dict[int, tuple]) -> list[tuple]:
    return [
        (gcd, before.get(gcd), after.get(gcd))
        for gcd in sorted(set(before) | set(after))
        if before.get(gcd) != after.get(gcd)
    ]


def sync(conn: psycopg.Connection) -> dict[str, int]:
    """The one pass: story text through the pins, then the merge, then the stats."""
    return sync_characters(conn)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="run the sync, committed")
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    print("file entries:", file_entries())

    with psycopg.connect(url) as conn:
        show("before", counts(conn))
        before_credits, before_members = credits(conn), membership(conn)
        print("  membership before:", {g: v[:2] for g, v in before_members.items()})
        if args.apply:
            with conn.transaction():
                print("sync:", sync(conn))
            print("rows whose credits moved:", moved(before_credits, credits(conn)))
            print("membership that moved:", member_diff(before_members, membership(conn)))
            show("after (committed)", counts(conn))
        else:
            with conn.transaction(force_rollback=True):
                print("rolled-back sync:", sync(conn))
                print("rows whose credits moved:", moved(before_credits, credits(conn)))
                print("membership that moved:", member_diff(before_members, membership(conn)))
                show("after (rolled back, still inside the transaction)", counts(conn))
            show("still before (nothing kept)", counts(conn))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
