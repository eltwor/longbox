"""D178: Peter Parker's page keeps only the rows the dump files on Marvel comics.

The owner reported /characters/33076908 on 2026-11-28: "WHY IS PETER PARKER HERE ... in
Batman volumes". Thirty-four GCD rows are filed as Peter Parker - his own row plus the alias
suite (Dusk, Ricochet, Hornet, Prodigy, Scarlet Spider, and the translated rows Homem-Aranha,
Edderkoppen, Hamahakkimies, Pokember) - and the dump's `story_character` credits put most of
them on other people's comics. Measured on live 2026-11-28: 27 of the 34 rows carry no
Marvel-published issue at all, and the page's 202 shelf issues come almost entirely from two
of them (193 from gcd 7050 "Dusk | Peter Parker", 10 from gcd 74585, the page's own row).

So `db/character_overrides.yaml` gains 27 `never_index` entries: each of those rows leaves
the membership index, and with it every appearance those credits put on the page. Seven rows
stay, all Marvel-published (1061, 1132, 18661, 47731, 58254, 52999, 4878).

The verdict is `propose`'s `Removal` (D100) and `characters.MEMBERS_SQL` skips the ids, so a
rebuild cannot write the rows back. One pass, because no ComicVine id moves.

    python scripts/d178_parker.py            # dry run: before, a rolled-back apply, after
    python scripts/d178_parker.py --apply    # the pass, committed, then the counts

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
from longbox.characters import never_index_ids, sync_characters

#: Peter Parker's page, as the owner named it, and the GCD row it is filed under.
PAGE = 33076908
PAGE_GCD = 74585

#: The rows this milestone takes out: every member row whose credits are not Marvel-published.
EXCLUDED = (
    989, 1055, 31291, 47132, 47734, 4887, 50226, 57799, 58265, 6122, 6206, 6963, 69812,
    6995, 7050, 7053, 72312, 72315, 74141, 74585, 75783, 7698, 7702, 22598, 25504, 37009,
    42904,
)

#: The rows that stay, and why: every one carries a Marvel-published issue.
KEPT = (1061, 1132, 18661, 47731, 58254, 52999, 4878)


def file_entries() -> dict[str, object]:
    """The entries this milestone needs, read back from the committed file."""
    from longbox import character_merge

    entries = character_merge.load_overrides(character_merge.DEFAULT_OVERRIDES)
    refs = {gcd for (kind, gcd) in (ref for ref, _note in entries.never_index) if kind == "gcd"}
    missing = [gcd for gcd in EXCLUDED if gcd not in refs]
    if missing:
        raise SystemExit(f"db/character_overrides.yaml has no never_index entry for {missing}")
    return {"never_index": f"{len(EXCLUDED)} rows", "kept": list(KEPT)}


def counts(conn: psycopg.Connection) -> dict[str, object]:
    with conn.cursor() as cur:
        cur.execute("select gcd_character_id, name, disambiguation from canonical_character"
                    " where id = %s", (PAGE,))
        page_row = cur.fetchone()
        cur.execute(
            """
            select count(*), count(*) filter (where on_shelf), count(*) filter (where read)
            from v_character_issue where canonical_id = %s
            """,
            (PAGE,),
        )
        page = cur.fetchone()
        cur.execute(
            """
            select p.name, count(*) from v_character_issue vi
            join gcd.gcd_issue gi on gi.id = vi.issue_id
            join gcd.gcd_series se on se.id = gi.series_id
            join gcd.gcd_publisher p on p.id = se.publisher_id
            where vi.canonical_id = %s group by 1 order by 2 desc
            """,
            (PAGE,),
        )
        publishers = cur.fetchall()
        # Which member row puts each of the page's issues on it, and whether it is on the shelf.
        cur.execute(
            """
            select cc.gcd_character_id, cc.name,
                   count(*) filter (where vi.on_shelf) shelf, count(*) total
            from character_member m
            join canonical_character cc on cc.gcd_character_id = m.gcd_character_id
            join character_issue ci on ci.canonical_character_id = cc.id
            join v_character_issue vi
              on vi.canonical_id = %s and vi.issue_id = ci.gcd_issue_id
            where m.canonical_id = %s
            group by 1, 2 order by 3 desc, 1
            """,
            (PAGE, PAGE),
        )
        attribution = cur.fetchall()
        cur.execute(
            """
            select se.name, gi.number from v_character_issue vi
            join gcd.gcd_issue gi on gi.id = vi.issue_id
            join gcd.gcd_series se on se.id = gi.series_id
            join gcd.gcd_publisher p on p.id = se.publisher_id
            where vi.canonical_id = %s and p.name like 'DC%%'
            order by se.name, gi.number limit 12
            """,
            (PAGE,),
        )
        dc_issues = cur.fetchall()
        cur.execute(
            "select count(*) from v_character_issue vi join gcd.gcd_issue gi on gi.id = vi.issue_id"
            " join gcd.gcd_series se on se.id = gi.series_id"
            " join gcd.gcd_publisher p on p.id = se.publisher_id"
            " where vi.canonical_id = %s and p.name like 'DC%%'",
            (PAGE,),
        )
        dc_count = cur.fetchone()[0]
        cur.execute("select count(*) from character_member where canonical_id = %s", (PAGE,))
        members = cur.fetchone()[0]
        cur.execute("select count(*) from character_stats")
        stats_total = cur.fetchone()[0]
        cur.execute("select count(*), max(id) from cv.request_log")
        log = cur.fetchone()
    return {
        "page_row": page_row,
        "page": page,
        "publishers": publishers,
        "attribution": attribution,
        "dc_issues": dc_issues,
        "dc_count": dc_count,
        "members": members,
        "stats_total": stats_total,
        "request_log": log,
    }


def apply_pass(conn: psycopg.Connection) -> dict[str, object]:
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
    print(f"  page row {data['page_row']}: {data['page']} (catalog, on shelf, read)")
    print(f"  member rows pointing at it: {data['members']}")
    print("  publishers behind its issues:")
    for row in data["publishers"]:  # type: ignore[misc]
        print(f"    {row}")
    print(f"  DC-published issues on the page: {data['dc_count']}, first twelve: {data['dc_issues']}")
    print("  which member row puts them there (row, name, shelf issues, catalog issues):")
    for row in data["attribution"]:  # type: ignore[misc]
        print(f"    {row}")
    print(f"  stats rows {data['stats_total']}, cv.request_log {data['request_log']}")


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
    print("never_index in the file:", len(never_index_ids()), "ids")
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
