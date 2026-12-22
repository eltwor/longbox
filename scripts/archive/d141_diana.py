"""D141: apply D126's Wonder Woman crosswalk pin live, and clean up after D107.

Two leftovers from D107/D134, and one thing that turned out not to be a leftover at all.

1. **The pin.** `db/character_crosswalk_overrides.yaml` has said `cv 2048 -> gcd 531` since
   D126, and live never applied it: `character_crosswalk` still reads `2048 -> 6004 'exact'`,
   so ComicVine's Wonder Woman resolves to DC's Artemis and one Wonder Woman ComicVine row
   sits on Artemis's page. This script writes the pin — `manual`, 1.000, the file's own note —
   and then re-projects every stored issue that credits 2048 (`merge_issue_credits`), which
   is D134's re-projection step and what moves those rows onto Diana.

2. **`sync_characters` on live.** Run separately, after this script, as the block words it:
   `python -m longbox.characters`. D138's `rename:` pin keeps gcd 6004 named "Artemis" now,
   which is why that run no longer undoes D107 by hand.

3. **What the run does *not* fix, measured and reported rather than papered over.** The
   Marvel Artemis persona (33056501, gcd 5465) still lists 91 DC-published issues, coming
   from 92 `issue_story_character` rows whose text says "Artemis". A sync re-resolves that
   text through `story_characters.build_lookup`, which keys a name to every GCD row that
   answers it and then takes the **lowest gcd id** — 5465 < 6004 — so "Artemis" resolves to
   the Marvel row before and after the run. The block's premise for this half was that a
   re-resolve would clear it; it does not, and the fix is a text-resolution decision the
   file would have to carry (a `text:` section beside `rename:`), not a re-run. The report
   says so, and `plan_rows` prints the number so a reader sees it is unchanged.

Nothing here calls ComicVine: cv 2048's portrait is already stored, so `cv.request_log` must
not move and the script refuses to fetch anything.

    PYTHONPATH=backend python scripts/d141_diana.py            # what it would do
    PYTHONPATH=backend python scripts/d141_diana.py --apply    # do it

Idempotent: a second `--apply` writes the same pin, re-projects to the same rows and reports
0 inserted and 0 cleared.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "backend"))
load_dotenv(ROOT / ".env")

from longbox.api import characters as character_api
from longbox.comicvine import characters
from longbox.comicvine.characters import merge_issue_credits

#: ComicVine's Wonder Woman, and the GCD row D107 keeps her on.
WONDER_WOMAN_CV = 2048
DIANA_GCD = 531
#: Diana's canonical row — the one D107 repaired in place, so its id is stable.
DIANA = 33055372
#: DC's Artemis persona, which must lose the Wonder Woman ComicVine rows.
DC_ARTEMIS_GCD = 6004
DC_ARTEMIS = 34292017
#: The Marvel Artemis, whose page the block says should stop listing DC issues.
MARVEL_GCD = 5465
MARVEL = 33056501


def pin() -> characters.Pin:
    """The crosswalk pin this bundle applies, straight from the committed file."""
    for entry in characters.load_pins(characters.DEFAULT_OVERRIDES):
        if entry.cv == WONDER_WOMAN_CV:
            if entry.gcd != DIANA_GCD:
                raise SystemExit(
                    f"db/character_crosswalk_overrides.yaml pins cv {WONDER_WOMAN_CV} to "
                    f"gcd {entry.gcd}, not {DIANA_GCD} — the file is the decision"
                )
            return entry
    raise SystemExit(
        f"db/character_crosswalk_overrides.yaml has no pin for cv {WONDER_WOMAN_CV}"
    )


def row(conn: psycopg.Connection, canonical_id: int, gcd: int) -> tuple[int, int | None, str]:
    """`(id, cv id, name)` for one persona, refusing to guess which row."""
    with conn.cursor() as cur:
        cur.execute(
            "select id, cv_character_id, name from canonical_character "
            "where gcd_character_id = %s",
            (gcd,),
        )
        found = cur.fetchall()
    if len(found) != 1:
        raise SystemExit(f"expected one canonical row for gcd {gcd}, found {len(found)}")
    canonical_id_now, cv_id, name = found[0]
    if int(canonical_id_now) != canonical_id:
        raise SystemExit(
            f"gcd {gcd} is canonical {canonical_id_now}, not {canonical_id} — refusing"
        )
    return int(canonical_id_now), cv_id, name


def crosswalk_row(conn: psycopg.Connection, cv_character_id: int) -> tuple[int, str] | None:
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_character_id, method from character_crosswalk "
            "where cv_character_id = %s and orphaned_at is null",
            (cv_character_id,),
        )
        found = cur.fetchone()
    return (int(found[0]), found[1]) if found else None


def appearances(conn: psycopg.Connection, canonical_id: int) -> dict[str, int]:
    with conn.cursor() as cur:
        cur.execute(
            "select coalesce(source, 'gcd'), count(*) from character_issue "
            "where canonical_character_id = %s group by 1 order by 1",
            (canonical_id,),
        )
        return dict(cur.fetchall())


def stale_text_rows(conn: psycopg.Connection, canonical_id: int) -> int:
    """The text rows on this persona that sit on a DC-published issue."""
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from issue_story_character isc "
            "join gcd.gcd_issue gi on gi.id = isc.gcd_issue_id "
            "join gcd.gcd_series gs on gs.id = gi.series_id "
            "join gcd.gcd_publisher p on p.id = gs.publisher_id "
            "where isc.canonical_character_id = %s and p.name ~* '^dc'",
            (canonical_id,),
        )
        return int(cur.fetchone()[0])


def dc_published(conn: psycopg.Connection, canonical_id: int) -> int:
    """How many of this persona's stored GCD appearances are DC-published."""
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from character_issue chi "
            "join gcd.gcd_issue gi on gi.id = chi.gcd_issue_id "
            "join gcd.gcd_series gs on gs.id = gi.series_id "
            "join gcd.gcd_publisher p on p.id = gs.publisher_id "
            "where chi.canonical_character_id = %s and p.name ~* '^dc'",
            (canonical_id,),
        )
        return int(cur.fetchone()[0])


def credited_issues(conn: psycopg.Connection, cv_character_id: int) -> list[int]:
    """Every stored ComicVine issue that credits this character, in id order."""
    with conn.cursor() as cur:
        cur.execute(
            "select distinct cv_issue_id from cv.issue_character "
            "where cv_character_id = %s order by 1",
            (cv_character_id,),
        )
        return [int(found[0]) for found in cur.fetchall()]


def portrait(conn: psycopg.Connection, cv_character_id: int) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            "select image_url is not null from cv.character where cv_character_id = %s",
            (cv_character_id,),
        )
        found = cur.fetchone()
    return bool(found and found[0])


def request_log(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return int(cur.fetchone()[0])


def state(conn: psycopg.Connection) -> dict[str, object]:
    row(conn, DIANA, DIANA_GCD)
    row(conn, DC_ARTEMIS, DC_ARTEMIS_GCD)
    row(conn, MARVEL, MARVEL_GCD)
    return {
        "crosswalk_2048": crosswalk_row(conn, WONDER_WOMAN_CV),
        "diana": appearances(conn, DIANA),
        "dc_artemis": appearances(conn, DC_ARTEMIS),
        "marvel_gcd": appearances(conn, MARVEL),
        "marvel_dc_published": dc_published(conn, MARVEL),
        "marvel_stale_text_rows": stale_text_rows(conn, MARVEL),
        "credited_issues": len(credited_issues(conn, WONDER_WOMAN_CV)),
        "portrait_2048": portrait(conn, WONDER_WOMAN_CV),
        "request_log": request_log(conn),
    }


def plan_rows(conn: psycopg.Connection) -> list[tuple[str, str, str]]:
    """`(what, before, after)` — the dry-run table, one line per thing that moves."""
    entry = pin()
    before = state(conn)
    return [
        (
            f"character_crosswalk cv {WONDER_WOMAN_CV}",
            f"{before['crosswalk_2048']}",
            f"({DIANA_GCD}, 'manual')",
        ),
        (
            f"character_issue for cv {WONDER_WOMAN_CV}'s {before['credited_issues']} issues",
            f"{before['diana']} on Diana, {before['dc_artemis']} on DC Artemis",
            "re-projected: Diana's, not Artemis's",
        ),
        (
            f"canonical {DC_ARTEMIS}.cv_character_id",
            "2359 (D134's pin)",
            "unchanged — this script never writes it",
        ),
        (
            f"canonical {DIANA}.name",
            f"{before['diana'] and row(conn, DIANA, DIANA_GCD)[2]!r}",
            "unchanged — the dump's name is right for this row",
        ),
        (
            "cv.request_log",
            f"{before['request_log']}",
            "unmoved: the portrait is "
            + ("already stored" if before["portrait_2048"] else "missing, and not fetched"),
        ),
        (
            (
                f"sync_characters (separate step): Marvel {MARVEL}'s "
                f"{before['marvel_stale_text_rows']} stale DC text rows"
            ),
            f"{before['marvel_gcd']} gcd rows, {before['marvel_dc_published']} DC-published",
            "unchanged by a re-run: build_lookup takes the lowest gcd id, 5465 < 6004",
        ),
        ("", "", f"the pin's note: {entry.note[:60]}…" if entry.note else ""),
    ]


def apply(conn: psycopg.Connection, *, commit: bool = True) -> dict[str, object]:
    """Write the pin and re-project cv 2048's credits. `commit=False` for tests."""
    entry = pin()
    row(conn, DIANA, DIANA_GCD)
    row(conn, DC_ARTEMIS, DC_ARTEMIS_GCD)
    log_before = request_log(conn)
    before = state(conn)

    with conn.transaction(), conn.cursor() as cur:
        characters.write_pin(cur, WONDER_WOMAN_CV, DIANA_GCD, entry.note)

    moved = {"comicvine_rows_inserted": 0, "comicvine_rows_cleared": 0}
    issues = credited_issues(conn, WONDER_WOMAN_CV)
    for cv_issue_id in issues:
        result = merge_issue_credits(conn, cv_issue_id)
        moved["comicvine_rows_inserted"] += result["comicvine_rows_inserted"]
        moved["comicvine_rows_cleared"] += result["comicvine_rows_cleared"]
    if commit:
        conn.commit()

    return {
        "crosswalk_after": crosswalk_row(conn, WONDER_WOMAN_CV),
        "issues_reprojected": len(issues),
        "rows_inserted": moved["comicvine_rows_inserted"],
        "rows_cleared": moved["comicvine_rows_cleared"],
        "diana_before": before["diana"],
        "diana_after": appearances(conn, DIANA),
        "dc_artemis_before": before["dc_artemis"],
        "dc_artemis_after": appearances(conn, DC_ARTEMIS),
        "marvel_before": before["marvel_gcd"],
        "marvel_after": appearances(conn, MARVEL),
        "request_log_before": log_before,
        "request_log_after": request_log(conn),
    }


def page(conn: psycopg.Connection, canonical_id: int) -> dict[str, object]:
    """What the character page would answer — the block's own verification."""
    detail = character_api.load_character(conn, canonical_id)
    if detail is None:
        return {"canonical": canonical_id, "missing": True}
    volumes = character_api.character_volumes(conn, canonical_id, None, "all")
    return {
        "canonical": detail.canonical_character_id,
        "name": detail.name,
        "cv_character_id": detail.cv_character_id,
        "portrait": detail.cover_url is not None,
        "catalog_issues": detail.catalog_issues,
        "volumes": [group.name for group in volumes.groups],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="D141: apply D126's cv 2048 -> gcd 531 pin and re-project her credits."
    )
    parser.add_argument("--apply", action="store_true", help="keep the correction")
    args = parser.parse_args(argv)

    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    with psycopg.connect(url) as conn:
        conn.autocommit = False
        print("| what | before | after |")
        print("| --- | --- | --- |")
        for what, before_cell, after_cell in plan_rows(conn):
            print(f"| {what} | {before_cell} | {after_cell} |")
        print()
        print("before:", json.dumps(state(conn), sort_keys=True, default=str))
        if not args.apply:
            conn.rollback()
            print("\ndry run — nothing was written")
            return 0
        result = apply(conn)
        print("\nafter:", json.dumps(result, sort_keys=True, default=str))
        for label, canonical_id in (
            ("diana", DIANA),
            ("dc artemis", DC_ARTEMIS),
            ("marvel artemis", MARVEL),
        ):
            print(f"\n{label} page:", json.dumps(page(conn, canonical_id), default=str))
        conn.commit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
