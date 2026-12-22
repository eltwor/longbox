"""D184: the catch-all cleanup — a detector, a text-gated row, and two junk rows out.

The owner's instruction (2026-11-29, choosing item 2 of the queue): clean up the dump's
catch-all credit rows. Three verdicts came out of the measurements, and the file that
carries them is `db/character_overrides.yaml`:

  * **the detector.** `longbox.characters.catchall_rows` flags every GCD row with >= 1,000
    story credits across >= 100 series and under 1% of them named by the story's own text.
    Measured live 2026-11-29: 196 rows clear the first two thresholds and every one of them
    is under the third. `python -m longbox.characters` writes them to
    reports/D184-catchalls.csv. Nothing is applied from the list automatically.
  * **gcd 5873, `text_only_credits`.** "Batwoman | Kathy Kane, 1956-1985" anchors the page
    33083686 with ComicVine's 9052. Its 12,198 structured credits span 1,362 series with
    8,132 on stories that carry no text at all and 7 whose text names "Batwoman", so the
    page printed 2,693 / 478 / 101 issues of other people's comics. The entry keeps the
    page, the cv id and the person members, and lets a structured credit count only where
    the story text names the row or the series carries its name.
  * **gcd 2568 and gcd 4697, `never_index`.** "Deadly Ernest" (6,543 credits / 715 series,
    0 text-named, page 1,745 / 130 / 20) and "Bud Ugly" (2,663 / 437, 0 text-named, page
    815 / 34 / 4) are buckets with no ComicVine anchor: D177's verdict, so their membership
    rows go and their pages draw nothing.

Everything here is a rebuild: `sync_characters` re-reads the same files a full rebuild
reads, which is why a second run writes nothing (the C1d invariant). No pass makes a
ComicVine call, so `cv.request_log` must not move (1715 / 66678 at the time of writing).

    python scripts/d184_catchalls.py            # dry run: before, a rolled-back rebuild, after
    python scripts/d184_catchalls.py --apply    # the rebuild, committed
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
from longbox import characters
from longbox.characters import sync_characters

#: The conflated row that anchors a real page (canonical 33083686, cv 9052).
BATWOMAN_GCD = 5873
#: The two junk rows (canonical 33087138 and 33043123).
JUNK_GCD = (2568, 4697)
#: Everything the before/after table watches.
WATCHED_GCD = (BATWOMAN_GCD, *JUNK_GCD)
#: RH:O #28-30 as gcd issues: the appearances the milestone says must survive.
RHO_ISSUES = (1872553, 1878662, 1905219)


def counts(conn: psycopg.Connection) -> dict[str, object]:
    """The three pages, the surfaced credit counts, and the budget."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select cc.id, cc.gcd_character_id, cc.cv_character_id, cc.name,
                   cc.disambiguation,
                   (select count(*) from character_issue ci
                     where ci.canonical_character_id = cc.id) credit_rows,
                   (select count(*) from character_issue ci
                     where ci.canonical_character_id = cc.id
                       and ci.source = 'comicvine') comicvine_rows,
                   (select count(*) from v_character_issue v
                     where v.canonical_id = cc.id) issues,
                   (select count(*) from v_character_issue v
                     where v.canonical_id = cc.id and v.on_shelf) shelf,
                   (select count(*) from v_character_issue v
                     where v.canonical_id = cc.id and v.read) read
            from canonical_character cc
            where cc.gcd_character_id = any(%s)
            order by cc.id
            """,
            (list(WATCHED_GCD),),
        )
        pages = cur.fetchall()
        cur.execute(
            """
            select m.gcd_character_id, m.canonical_id, m.method,
                   left(coalesce(m.notes, ''), 44)
            from character_member m
            where m.gcd_character_id = any(%s)
            order by 1
            """,
            (list(WATCHED_GCD),),
        )
        members = cur.fetchall()
        # The RH:O issues the milestone names: still on the page, and still via ComicVine.
        cur.execute(
            """
            select v.issue_id, v.source
            from v_character_issue v
            where v.issue_id = any(%s)
              and v.canonical_id in (
                  select cc.id from canonical_character cc
                  where cc.gcd_character_id = any(%s)
              )
            order by 1
            """,
            (list(RHO_ISSUES), list(WATCHED_GCD)),
        )
        rho = cur.fetchall()
        cur.execute("select count(*), max(id) from cv.request_log")
        log = cur.fetchone()
        cur.execute("select count(*) from character_stats")
        stats = cur.fetchone()[0]
    return {
        "pages": pages,
        "members": members,
        "rho": rho,
        "request_log": log,
        "stats_rows": stats,
    }


def show(label: str, data: dict[str, object]) -> None:
    print(f"--- {label}")
    print(
        "  pages (canonical, gcd, cv, name, disambiguation, credit rows, of them comicvine,"
        " issues, on shelf, read):"
    )
    for row in data["pages"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  membership (gcd row -> canonical, method, note):")
    for row in data["members"]:  # type: ignore[misc]
        print(f"    {row}")
    print(f"  RH:O #28-30 on those pages (gcd issue, source): {data['rho']}")
    print(f"  character_stats rows: {data['stats_rows']}")
    print(f"  cv.request_log (rows, max id): {data['request_log']}")


def rebuild(conn: psycopg.Connection) -> dict[str, object]:
    """The one pass: the rebuild the files now describe, plus the detector's read."""
    result = sync_characters(conn)
    return {
        "text_only_credits_cleared": result["text_only_credits_cleared"],
        "appearances_inserted": result["appearances_inserted"],
        "appearances_cleared": result["appearances_cleared"],
        "characters_removed": result["characters_removed"],
        "merge": result["merge"],
        "stats_rebuilt": result["stats_rebuilt"],
        "catchalls": len(characters.catchall_rows(conn)),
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

    print(f"text_only_credits in the file: {characters.text_only_credits_ids()}")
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
