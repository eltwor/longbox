"""D186: clean the Jason Todd page — the 52 audit, the husk rows, and the text gate.

The owner's report (2026-11-29, `/characters/33044654`): "credits kinda seem gibberish; he
never appears in 52 and he's listed there". Three findings, measured live:

1. **The 52 list is right.** Five issues are on the page, and the three that carry GCD's own
   text are the dump's answer, not a guess:

     #6  (274427) comicvine  cv 105806's cast list credits cv 6849
     #8  (274429) gcd/text   story 479820, "History of the DCU: Part 7" — names Jason Todd
     #10 (274431) gcd/text   story 481238, "History of the DCU: Part 9" — "Red Hood [Jason Todd]"
     #30 (274451) gcd/text   story 528252, "Dark Knight Down" — "Red Hood [Jason Todd; also as Robin]"
     #50 (274471) comicvine  cv 108606's cast list credits cv 6849

   The owner confirmed #8 is real (the TPB cut the history feature). The two ComicVine rows
   are ComicVine's own cast lists, crosswalked 1:1 to the GCD issues (`issue_crosswalk` rows
   for 105806/108606 are not orphaned), so there is no crosswalk error and no member-row
   bucket behind them. They stay, and the page labels them `comicvine`.

2. **The gibberish is eleven member rows.** The person pass folded them in by the *name*
   "Jason Todd" / "Red Hood", and their credits are other men's books: Marvel's Red Hood
   (X-Men: Blue, All-New X-Men, Guardians of the Galaxy, and their French reprints in
   `Spécial Strange`), the western Red Hood (Western Gunfighters, Apache Kid), Astro City,
   Nicotine Goudron, TMNT Adventures, TV Century 21, Venom: Deathtrap. None of them is a
   catch-all by D184's signature (the largest is 138 credits over 33 series), so the detector
   cannot see them; the test that finds them is the story text, and none of them has a single
   credit whose story names the row or whose series carries the row's name.

   They go into `text_only_credits` (D184's kind) rather than `never_index` (D177/D178's):
   the membership row stays, so the husk pages keep resolving forward to 33044654, and no
   credit of theirs survives the filter. 54964 (The Arkham Knight) and 48885 (Batman) are
   Jason's own books and are left alone.

3. **No member row is a catch-all.** Swept with D184's thresholds (>= 1,000 credits, >= 100
   series, < 1% text-named) across all fifteen member rows: zero hits.

No pass here makes a ComicVine call, so `cv.request_log` must not move (1715 / 66678).

    python scripts/d186_jason_todd.py            # dry run: before, a rolled-back rebuild, after
    python scripts/d186_jason_todd.py --apply    # the rebuild, committed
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
from longbox.characters import sync_characters, text_only_credits_ids

#: The page the owner reported.
PAGE = 33044654
#: The member rows the filter is about (D186's `text_only_credits` entries).
GATED = (7598, 14812, 48459, 58227, 63244, 58216, 32431, 32432, 36402, 36403, 55153, 55154)
#: The two member rows deliberately left alone.
KEPT_GCD = (32430, 54964, 48885)
#: The husk canonicals the milestone names; each must still resolve forward to PAGE.
HUSKS = (33032672, 33054189, 33068080, 33083238, 33095673)
#: Series 52, and the five issues on the page.
SERIES_52 = 16626
PAGE_52 = (274427, 274429, 274431, 274451, 274471)


def counts(conn: psycopg.Connection) -> dict[str, object]:
    """The page, its 52 rows, the husks, the gated rows and the budget."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select cc.id, cc.gcd_character_id, cc.cv_character_id, cc.name,
                   (select count(*) from v_character_issue v where v.canonical_id = cc.id),
                   (select count(*) from v_character_issue v
                     where v.canonical_id = cc.id and v.on_shelf),
                   (select count(*) from v_character_issue v
                     where v.canonical_id = cc.id and v.read),
                   (select count(*) from character_issue ci
                     where ci.canonical_character_id = cc.id)
            from canonical_character cc where cc.id = %s
            """,
            (PAGE,),
        )
        page = cur.fetchone()
        cur.execute(
            """
            select gi.number, v.issue_id, v.source, ci.basis
            from v_character_issue v
            join gcd.gcd_issue gi on gi.id = v.issue_id
            left join character_issue ci
              on ci.canonical_character_id = %s and ci.gcd_issue_id = v.issue_id
            where v.canonical_id = %s and gi.series_id = %s
            order by gi.number::int nulls last
            """,
            (PAGE, PAGE, SERIES_52),
        )
        rows_52 = cur.fetchall()
        cur.execute(
            """
            select cc.id, cc.gcd_character_id, cc.name,
                   (select count(*) from character_issue ci
                     where ci.canonical_character_id = cc.id),
                   (select count(*) from v_character_issue v where v.canonical_id = cc.id),
                   (select m.canonical_id from character_member m
                     where m.gcd_character_id = cc.gcd_character_id)
            from canonical_character cc where cc.id = any(%s) order by 1
            """,
            (list(HUSKS),),
        )
        husks = cur.fetchall()
        cur.execute(
            """
            select cc.gcd_character_id, cc.name, cc.disambiguation,
                   (select count(*) from character_issue ci
                     where ci.canonical_character_id = cc.id) credit_rows
            from canonical_character cc
            where cc.gcd_character_id = any(%s) order by 1
            """,
            (list(GATED) + list(KEPT_GCD),),
        )
        gated = cur.fetchall()
        cur.execute("select count(*), max(id) from cv.request_log")
        log = cur.fetchone()
        cur.execute("select count(*) from character_stats")
        stats = cur.fetchone()[0]
    return {
        "page": page,
        "rows_52": rows_52,
        "husks": husks,
        "gated": gated,
        "request_log": log,
        "stats_rows": stats,
    }


def show(label: str, data: dict[str, object]) -> None:
    print(f"--- {label}")
    print("  the page (id, gcd, cv, name, issues, on shelf, read, credit rows):")
    print(f"    {data['page']}")
    print("  series 52 on the page (number, gcd issue, source, basis):")
    for row in data["rows_52"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  husk canonicals (id, gcd, name, credit rows, page issues, membership target):")
    for row in data["husks"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  member rows this milestone is about (gcd, name, disambiguation, credit rows):")
    for row in data["gated"]:  # type: ignore[misc]
        print(f"    {row}")
    print(f"  character_stats rows: {data['stats_rows']}")
    print(f"  cv.request_log (rows, max id): {data['request_log']}")


def rebuild(conn: psycopg.Connection) -> dict[str, object]:
    """One pass: the rebuild the file now describes."""
    result = sync_characters(conn)
    return {
        "text_only_credits_cleared": result["text_only_credits_cleared"],
        "appearances_inserted": result["appearances_inserted"],
        "appearances_cleared": result["appearances_cleared"],
        "characters_removed": result["characters_removed"],
        "merge": result["merge"],
        "stats_rebuilt": result["stats_rebuilt"],
        "text_only_in_file": text_only_credits_ids(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="the rebuild, committed")
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    with psycopg.connect(url) as conn:
        show("before", counts(conn))
        if args.apply:
            with conn.transaction():
                print("passes:", rebuild(conn))
            show("after (committed)", counts(conn))
        else:
            with conn.transaction(force_rollback=True):
                print("rolled-back passes:", rebuild(conn))
                show("after (rolled back, still inside the transaction)", counts(conn))
            show("still before (nothing kept)", counts(conn))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
