"""D177: take the dump's "Wong" bucket (gcd 1057) out of the character index.

The owner reported /characters/33040883, a page filed as "Wong" sitting on 419 shelf and
56 read issues of other people's comics. The milestone asked for the identification first:
GCD row 1057 has an empty disambiguation, an empty description, no notes, no year, no
relations and one official name, and the dump's own `story_character` credits put it on
11,935 stories across 1,336 series — Batman #1's "The Joker" is filed to it beside "Deadly
Ernest", "Bud Ugly", "Batwoman" and "Artie Zix", and Bruce Wayne's own row carries 1,400
credits against its 11,935. Its own story text names it once in 11,840 stories. It is a
bucket, not a person, and none of the real Wongs (gcd 493, 8091, 13123, 14030) is it.

So `db/character_overrides.yaml` gains a `never_index:` entry for the row: `propose` states
a `Removal` for its membership row (D100's verdict — the only thing that may delete), and
`characters.MEMBERS_SQL` skips it so a rebuild cannot write the backfill row back. With no
membership, `v_character_issue` carries none of its 2,457 appearances and the page draws
nothing; the canonical row itself stays, because the dump still credits it.

One pass, because no ComicVine id moves: `characters.sync_characters` runs the merge and
recomputes the stats in its own transaction.

    python scripts/d177_wong.py            # dry run: before, a rolled-back apply, after
    python scripts/d177_wong.py --apply    # the pass, committed, then the counts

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

#: The row the milestone names, and the four real Wong canonicals it must not touch.
WONG_GCD = 1057
BUCKET = 33040883
RIVALS = (33056160, 33085564, 33039427, 33076973)
PAGES = (BUCKET, *RIVALS)


def file_entries() -> dict[str, object]:
    """The entry this milestone needs, read back from the committed file."""
    from longbox import character_merge

    entries = character_merge.load_overrides(character_merge.DEFAULT_OVERRIDES)
    refs = {(kind, gcd) for (kind, gcd), _note in entries.never_index}
    if ("gcd", WONG_GCD) not in refs:
        raise SystemExit(
            "db/character_overrides.yaml has no never_index entry for gcd "
            f"{WONG_GCD}; it has {sorted(refs)}"
        )
    return {"never_index": [f"gcd:{WONG_GCD}"]}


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
            where cc.id = any(%s) or cc.gcd_character_id = %s
            order by cc.id
            """,
            (list(PAGES), WONG_GCD),
        )
        rows = cur.fetchall()
        cur.execute(
            """
            select m.gcd_character_id, m.canonical_id, m.method, left(coalesce(m.notes, ''), 40)
            from character_member m where m.gcd_character_id = %s
            """,
            (WONG_GCD,),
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
            "select canonical_id, catalog_issues, owned_issues, read_issues,"
            " persona_shelf_issues from character_stats where canonical_id = any(%s)"
            " order by canonical_id",
            (list(PAGES),),
        )
        stats = cur.fetchall()
        cur.execute("select count(*) from character_stats")
        stats_total = cur.fetchone()[0]
        cur.execute("select count(*) from character_issue where canonical_character_id = any(%s)",
                    (list(PAGES),))
        credits = cur.fetchone()[0]
        cur.execute("select count(*), max(id) from cv.request_log")
        log = cur.fetchone()
    return {
        "rows": rows,
        "members": members,
        "pages": pages,
        "stats": stats,
        "stats_total": stats_total,
        "credits_on_watched_pages": credits,
        "request_log": log,
    }


def apply_pass(conn: psycopg.Connection) -> dict[str, object]:
    """One rebuild: the collector's removal, then the stats it owes."""
    story = sync_characters(conn)
    drift = character_stats.drift(conn)
    return {
        "merge": story["merge"],
        "characters_removed": story["characters_removed"],
        "appearances_inserted": story["appearances_inserted"],
        "appearances_cleared": story["appearances_cleared"],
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


def show(label: str, data: dict[str, object]) -> None:
    print(f"--- {label}")
    print("  canonical rows (id, gcd, cv, name, disambiguation, credits, of them comicvine):")
    for row in data["rows"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  membership of gcd 1057 (gcd row -> canonical, method, note):")
    for row in data["members"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  pages (canonical, issues, on shelf, read):")
    for row in data["pages"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  character_stats (canonical, catalog, owned, read, persona shelf):")
    for row in data["stats"]:  # type: ignore[misc]
        print(f"    {row}")
    print(
        f"  stats rows {data['stats_total']}, "
        f"character_issue rows on the watched pages {data['credits_on_watched_pages']}, "
        f"cv.request_log {data['request_log']}"
    )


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
        if args.apply:
            with conn.transaction():
                print("pass:", apply_pass(conn))
            show("after (committed)", counts(conn))
        else:
            with conn.transaction(force_rollback=True):
                print("rolled-back pass:", apply_pass(conn))
                show("after (rolled back, still inside the transaction)", counts(conn))
            show("still before (nothing kept)", counts(conn))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
