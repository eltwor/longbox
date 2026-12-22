"""D173: story text "Wally West" resolves to the original Wally, not Wallace West.

Two people have been the Flash's Kid Flash under the same word. GCD 6488 is the
original Wally West (canonical 33054869, ComicVine 23879) and gcd 6485 is his cousin
Wallace West, the *second* Wally West (canonical 33043973, ComicVine 130018), whose own
name details list "Wally West" too. The resolver's tie-break is the lowest id, so the
word went to 6485: 108 story rows of Wally's own era — Action Comics, Batman, JLA, 52,
Identity Crisis, The New Titans — printed on Wallace's page, 59 of those issues read.

The owner's decision (2026-11-28) is three entries in `db/character_overrides.yaml`:

  * `text:` `wally west` -> gcd:6488, so the word means the original.
  * `drop_name:` gcd:6485 loses "Wally West" — the row keeps its official name
    "Wallace West" and its own two aliases, and stops printing its cousin's.
  * `never_merge:` keep gcd:6488 / member gcd:6485, so a later pass cannot fold the
    two Wallys together.

All three are applied by `characters.sync_characters`, which re-resolves the story text
and rebuilds `character_issue` and `canonical_character_name` in one transaction. No
ComicVine call is made, so `cv.request_log` must not move (1714 / 66677 at the time of
writing).

    python scripts/d173_wally.py            # dry run: before, a rolled-back sync, after
    python scripts/d173_wally.py --apply    # the sync, committed, then the counts

The dry run prints every canonical row whose credits the rebuild moves, so the claim is
not "the two Wally pages look right" but "nothing else moved".
"""

from __future__ import annotations

import argparse
import dataclasses
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "backend"))

import psycopg
from dotenv import load_dotenv
from longbox import character_merge, character_stats, story_characters
from longbox.characters import sync_characters

#: The word, the GCD row it must mean, and the canonical row that GCD id is.
PINS: dict[str, tuple[int, int]] = {"wally west": (6488, 33054869)}

#: The name the file takes away, and the GCD row it is filed under.
DROPPED: list[tuple[int, str]] = [(6485, "Wally West"), (73962, "Wally West")]

#: The floor the file records against a later fold.
NEVER: tuple[tuple[str, int], int] = (("gcd", 6488), 6485)

#: The two pages the before/after table watches.
WATCHED = (33054869, 33043973)


def file_entries() -> dict[str, object]:
    """The three entries this milestone needs, read back from the committed file."""

    overrides = character_merge.load_overrides(character_merge.DEFAULT_OVERRIDES)
    pins = story_characters.text_pins()
    for word, (gcd, _canonical) in PINS.items():
        if pins.get(story_characters.normalise(word)) != gcd:
            raise SystemExit(
                f"db/character_overrides.yaml pins '{word}' to "
                f"{pins.get(story_characters.normalise(word))}, not gcd {gcd}"
            )
    drops = [(gcd, name) for gcd, name, _note in overrides.drop_name]
    missing = [entry for entry in DROPPED if entry not in drops]
    if missing:
        raise SystemExit(f"db/character_overrides.yaml has no drop_name for {missing}")
    if NEVER not in [(keep, member) for keep, member, _note in overrides.never]:
        raise SystemExit(f"db/character_overrides.yaml has no never_merge for {NEVER}")
    return {
        "pins": {w: pins[story_characters.normalise(w)] for w in PINS},
        "drop_name": drops,
        "never_merge": NEVER,
    }


def counts(conn: psycopg.Connection) -> dict[str, object]:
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
                   (select count(*) from character_issue ci
                     where ci.canonical_character_id = cc.id
                       and ci.source = 'gcd' and ci.basis = 'text') as text_credits,
                   (select count(*) from issue_story_character s
                     where s.canonical_character_id = cc.id) as story_rows,
                   (select count(distinct r.canonical_issue_id)
                      from character_issue ci
                      join canonical_issue i on i.gcd_issue_id = ci.gcd_issue_id
                      join user_issue_read r on r.canonical_issue_id = i.id
                     where ci.canonical_character_id = cc.id) as read_issues
            from canonical_character cc
            where cc.id = any(%s)
            order by cc.id
            """,
            (list(WATCHED),),
        )
        rows = cur.fetchall()
        cur.execute(
            """
            select s.canonical_character_id, lower(s.name), count(*) as rows,
                   count(distinct s.gcd_issue_id) as issues
            from issue_story_character s
            where s.canonical_character_id = any(%s) and lower(s.name) like %s
            group by 1, 2
            order by 1, 3 desc
            """,
            (list(WATCHED), "%wally%"),
        )
        story = cur.fetchall()
        cur.execute(
            """
            select canonical_character_id, name, is_official_name
            from canonical_character_name
            where canonical_character_id = any(%s)
            order by 1, 3 desc, 2
            """,
            (list(WATCHED),),
        )
        aliases = cur.fetchall()
        cur.execute(
            "select canonical_id, count(*) as issues,"
            " count(*) filter (where on_shelf) as on_shelf,"
            " count(*) filter (where read) as read"
            " from v_character_issue where canonical_id = any(%s) group by 1 order by 1",
            (list(WATCHED),),
        )
        view = cur.fetchall()
        cur.execute("select count(*), max(id) from cv.request_log")
        log = cur.fetchone()
    return {
        "rows": rows,
        "story": story,
        "aliases": aliases,
        "view": view,
        "request_log": log,
    }


def credits_by_row(conn: psycopg.Connection) -> dict[int, tuple[int, int, int]]:
    """Every canonical row's credits, before or after the rebuild, for the diff.

    The milestone's claim is that the *split* moves and nothing else does, and a pair of
    page totals cannot show that: they would look the same if a third row moved and one
    of these two happened to compensate. Comparing every row's counts can.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            select canonical_character_id,
                   count(*) as credits,
                   count(*) filter (where source = 'gcd' and basis = 'text') as text,
                   count(*) filter (where source = 'comicvine') as cv
            from character_issue
            group by 1
            """
        )
        return {row[0]: (row[1], row[2], row[3]) for row in cur.fetchall()}


def membership(conn: psycopg.Connection) -> dict[int, tuple]:
    """`character_member` and `character_person`: who folds into whom, and why.

    Snapshotted around the sync because a rebuild re-runs the merge, and a rebuild's
    fold is a *derivation* of the weights — while a membership row is a decision
    (`db/character_overrides.yaml` is the pen, and D172 wrote five rows live). The
    sync's own folds are refused and printed: this milestone changes no membership.
    """
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_character_id, canonical_id, method, confidence, notes, created_at"
            " from character_member"
        )
        member = {row[0]: row for row in cur.fetchall()}
        cur.execute(
            "select person_key, display_name, canonical_id, created_at, updated_at"
            " from character_person"
        )
        person = {row[0]: row for row in cur.fetchall()}
    return {"member": member, "person": person}


def restore_membership(conn: psycopg.Connection, before: dict[str, dict]) -> list[tuple]:
    """Put back the membership rows the rebuild rewrote, and name them.

    The rebuild's merge writes the folds its weights prefer *now*; the appearances it
    just recalculated move those weights, so it would rewrite fourteen rows the live
    table already holds — including gcd 63590, the Mogo fold D172 applied and the
    driver validated hours earlier, and two `person` folds. None of them is this
    milestone's change, so each is restored to what it was and reported.
    """
    after = membership(conn)
    changed: list[tuple] = []
    with conn.cursor() as cur:
        for key, row in sorted(before["member"].items()):
            if after["member"].get(key) == row:
                continue
            changed.append(("member", row, after["member"].get(key)))
            cur.execute("delete from character_member where gcd_character_id = %s", (key,))
            cur.execute(
                "insert into character_member"
                " (gcd_character_id, canonical_id, method, confidence, notes, created_at)"
                " values (%s, %s, %s, %s, %s, %s)",
                row,
            )
        for key, row in sorted(before["person"].items()):
            if after["person"].get(key) == row:
                continue
            changed.append(("person", row, after["person"].get(key)))
            cur.execute("delete from character_person where person_key = %s", (key,))
            cur.execute(
                "insert into character_person"
                " (person_key, display_name, canonical_id, created_at, updated_at)"
                " values (%s, %s, %s, %s, %s)",
                row,
            )
    return changed


def moved(before: dict[int, tuple[int, int, int]], after: dict[int, tuple[int, int, int]]):
    """The rows whose credits differ, and by what."""
    keys = sorted(set(before) | set(after))
    return [
        (key, before.get(key, (0, 0, 0)), after.get(key, (0, 0, 0)))
        for key in keys
        if before.get(key, (0, 0, 0)) != after.get(key, (0, 0, 0))
    ]


def moved_members(before: dict[str, dict], after: dict[str, dict]) -> list[tuple]:
    """The membership rows the sync rewrites — decisions, so the report names them."""
    changed: list[tuple] = []
    for table in ("member", "person"):
        for key in sorted(set(before[table]) | set(after[table])):
            if before[table].get(key) != after[table].get(key):
                changed.append((table, before[table].get(key), after[table].get(key)))
    return changed


def show(label: str, data: dict[str, object]) -> None:
    print(f"--- {label}")
    print(
        "  rows (canonical, gcd, name, disambiguation, cv, credits, of them cv,"
        " of them text, story rows, read issues):"
    )
    for row in data["rows"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  the pages (canonical, issues, on shelf, read):")
    for row in data["view"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  printed names (canonical, name, official):")
    for row in data["aliases"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  story text naming a Wally (canonical, entry, story rows, issues):")
    for row in data["story"]:  # type: ignore[misc]
        print(f"    {row}")
    print(f"  cv.request_log (rows, max id): {data['request_log']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="run the sync, committed")
    parser.add_argument(
        "--refuse-membership",
        action="store_true",
        help="put back the membership rows the sync rewrites (decisions, not derivations)",
    )
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    entries = file_entries()
    print(
        "file entries:",
        {
            "text": entries["pins"],
            "drop_name": entries["drop_name"],
            "never_merge": entries["never_merge"],
        },
    )

    with psycopg.connect(url) as conn:
        show("before", counts(conn))
        before = credits_by_row(conn)
        members = membership(conn)
        if args.apply:
            with conn.transaction():
                print("sync:", sync_characters(conn))
                if args.refuse_membership:
                    print("membership rewrites refused:", restore_membership(conn, members))
                    # D53: the page's own numbers are `character_stats`, and the merge
                    # rows were put back after the sync recomputed them.
                    print(
                        "stats:",
                        dataclasses.asdict(character_stats.recompute(conn, dry_run=False)),
                    )
            print("rows whose credits moved:", moved(before, credits_by_row(conn)))
            print("membership changed:", moved_members(members, membership(conn)))
            show("after (committed)", counts(conn))
        else:
            with conn.transaction(force_rollback=True):
                print("rolled-back sync:", sync_characters(conn))
                if args.refuse_membership:
                    print("membership rewrites refused:", restore_membership(conn, members))
                    print(
                        "stats:",
                        dataclasses.asdict(character_stats.recompute(conn, dry_run=False)),
                    )
                print("rows whose credits moved:", moved(before, credits_by_row(conn)))
                print("membership changed:", moved_members(members, membership(conn)))
                show("after (rolled back, still inside the transaction)", counts(conn))
            show("still before (nothing kept)", counts(conn))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
