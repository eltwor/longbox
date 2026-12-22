"""D134: DC's Artemis gets her own ComicVine row; the Marvel one keeps hers.

The owner's report on `#/characters/33056501` — no portrait, an odd description, X-Men and
Deadpool appearances on a DC character, and Red Hood and the Outlaws not linked from the
real Artemis page — is one wrong crosswalk pair with three consequences.

`character_crosswalk` paired **both** ComicVine "Artemis" rows with gcd 5465 ("Artemis |
Lindsey Stirling's Artemis", 191 Marvel story credits). ComicVine 2359 is DC's: its
forty-six stored appearances are Red Hood & the Outlaws (24), Red Hood: Outlaw (16),
Infinite Crisis (2), Superman/Batman (2), Absolute Power and JLA, every one a DC volume.
So DC's credits were projected onto the Marvel persona (33056501) — that is the X-Men and
Deadpool — while the persona D107 made from gcd 6004, the DC Artemis, held no ComicVine id
at all, and a null id means no portrait, no `/artemis/4005-…/` link and no tint.

The bundle, and where each half lives:

1. `db/character_crosswalk_overrides.yaml` pins cv 2359 to **gcd 6005** — the dedicated DC
   row the owner found on comics.org (6004's "Wonder Woman" mantle row is the persona's,
   6005 is Artemis | Wonder Woman / Requiem) — and pins cv 72361 to 5465, so the Marvel
   persona keeps a ComicVine row of its own.
2. `db/character_overrides.yaml` folds gcd 6005 into persona 34292017 (`merge`), because
   6004 and 6005 are one woman by GCD's own same-person relation, and pins that persona's
   `cv_link` to 2359, which is what stops the next credits run nulling it.
3. This script: writes the member row, re-pins the two crosswalk rows, sets the persona's
   `cv_character_id`, and re-projects every ComicVine issue that credits 2359
   (`merge_issue_credits`, which also recounts the characters it touches — D97). Scarlet
   rows for the persona appear on the DC page, and the Marvel persona keeps only its own
   188 GCD credits.
4. One ComicVine call, only if the portrait is missing: `cv.character` 2359 has never been
   asked for its picture (it was stored from a credits payload, which carries a name and
   an id and nothing else), so `character_images.fetch_one` asks once. The image bytes
   themselves come through the D92 proxy and are not this script's business.

Nothing else calls ComicVine, and the projection is local: `cv.request_log` moves by at
most the one portrait call, which the report names.

    PYTHONPATH=backend python scripts/d134_artemis.py            # what it would do
    PYTHONPATH=backend python scripts/d134_artemis.py --apply    # do it

Idempotent: a second `--apply` writes nothing — the member row is upserted, the pins
are the same two rows, the cv id is already set and every re-projection is a no-op.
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
from longbox.comicvine import character_images, characters
from longbox.comicvine.characters import merge_issue_credits
from longbox.comicvine.client import ComicVineClient, RequestBudget

#: The persona's own GCD row — the one D107 split out, which survives a rebuild.
PERSONA_GCD = 6004
#: D134: the dedicated DC Artemis row the owner found, folded into that persona.
MEMBER_GCD = 6005
#: The Marvel Artemis, which keeps ComicVine 72361.
MARVEL_GCD = 5465
#: ComicVine's DC Artemis — the page the owner named (comicvine.gamespot.com/artemis/4005-2359/).
DC_CV = 2359
#: ComicVine's other Artemis, the one the Marvel persona keeps.
MARVEL_CV = 72361
PERSONA_NAME = "Artemis"


def pins() -> dict[int, characters.Pin]:
    """The two crosswalk pins this bundle is, straight from the committed file."""
    wanted = {pin.cv: pin for pin in characters.load_pins(characters.DEFAULT_OVERRIDES)}
    missing = {cv for cv in (DC_CV, MARVEL_CV) if cv not in wanted}
    if missing:
        raise SystemExit(
            f"db/character_crosswalk_overrides.yaml has no pin for cv {sorted(missing)} — "
            "the file is the decision and this script applies it"
        )
    return wanted


def persona(conn: psycopg.Connection) -> tuple[int, int | None]:
    """`(canonical id, cv id now)` for the DC persona, refusing to guess which row."""
    with conn.cursor() as cur:
        cur.execute(
            "select id, cv_character_id, name, coalesce(disambiguation, '') "
            "from canonical_character where gcd_character_id = %s",
            (PERSONA_GCD,),
        )
        rows = cur.fetchall()
    if len(rows) != 1:
        raise SystemExit(f"expected one canonical row for gcd {PERSONA_GCD}, found {len(rows)}")
    canonical_id, cv_id, name, disambiguation = rows[0]
    if name != PERSONA_NAME or "Bana-Mighdall" not in disambiguation:
        raise SystemExit(
            f"canonical {canonical_id} is {name!r} / {disambiguation!r}, not the DC Artemis "
            "this correction is about"
        )
    return int(canonical_id), (int(cv_id) if cv_id is not None else None)


def holders(conn: psycopg.Connection, canonical_id: int) -> list[tuple[int, int, str]]:
    """Anyone else holding cv 2359: `canonical_character.cv_character_id` is unique."""
    with conn.cursor() as cur:
        cur.execute(
            "select id, cv_character_id, name from canonical_character "
            "where cv_character_id = %s and id <> %s",
            (DC_CV, canonical_id),
        )
        return cur.fetchall()


def appearances(conn: psycopg.Connection, canonical_id: int) -> dict[str, int]:
    with conn.cursor() as cur:
        cur.execute(
            "select coalesce(source, 'gcd'), count(*) from character_issue "
            "where canonical_character_id = %s group by 1 order by 1",
            (canonical_id,),
        )
        return dict(cur.fetchall())


def publishers(conn: psycopg.Connection, canonical_id: int) -> list[tuple[str, int]]:
    """The publishers this person's stored appearances come from, most first."""
    with conn.cursor() as cur:
        cur.execute(
            "select p.name, count(*) from character_issue chi "
            "join gcd.gcd_issue gi on gi.id = chi.gcd_issue_id "
            "join gcd.gcd_series gs on gs.id = gi.series_id "
            "join gcd.gcd_publisher p on p.id = gs.publisher_id "
            "where chi.canonical_character_id = %s group by 1 order by 2 desc",
            (canonical_id,),
        )
        return [(row[0], int(row[1])) for row in cur.fetchall()]


def credited_issues(conn: psycopg.Connection, cv_character_id: int) -> list[int]:
    """Every stored ComicVine issue that credits this character, in id order."""
    with conn.cursor() as cur:
        cur.execute(
            "select distinct cv_issue_id from cv.issue_character "
            "where cv_character_id = %s order by 1",
            (cv_character_id,),
        )
        return [int(row[0]) for row in cur.fetchall()]


def portrait(conn: psycopg.Connection, cv_character_id: int) -> tuple[bool, str | None]:
    """`(stored, url)`: whether `cv.character` holds a picture for this row."""
    with conn.cursor() as cur:
        cur.execute(
            "select image_url from cv.character where cv_character_id = %s",
            (cv_character_id,),
        )
        row = cur.fetchone()
    if row is None:
        return False, None
    return row[0] is not None, row[0]


def member(conn: psycopg.Connection) -> tuple[int, str] | None:
    with conn.cursor() as cur:
        cur.execute(
            "select canonical_id, method from character_member where gcd_character_id = %s",
            (MEMBER_GCD,),
        )
        row = cur.fetchone()
    return (int(row[0]), row[1]) if row else None


def crosswalk_row(conn: psycopg.Connection, cv_character_id: int) -> tuple[int, str] | None:
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_character_id, method from character_crosswalk "
            "where cv_character_id = %s and orphaned_at is null",
            (cv_character_id,),
        )
        row = cur.fetchone()
    return (int(row[0]), row[1]) if row else None


def _counts(conn: psycopg.Connection, canonical_id: int) -> tuple | None:
    with conn.cursor() as cur:
        cur.execute(
            "select catalog_issues, owned_issues, read_issues from character_stats "
            "where canonical_id = %s",
            (canonical_id,),
        )
        return cur.fetchone()


def request_log(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return int(cur.fetchone()[0])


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
        "aliases": detail.aliases,
        "catalog_issues": detail.catalog_issues,
        "volumes": [group.name for group in volumes.groups],
    }


def state(conn: psycopg.Connection) -> dict[str, object]:
    canonical_id, cv_id = persona(conn)
    marvel = next(
        (
            int(row[0])
            for row in _query(
                conn,
                "select id from canonical_character where gcd_character_id = %s",
                (MARVEL_GCD,),
            )
        ),
        None,
    )
    stored, url = portrait(conn, DC_CV)
    return {
        "persona": canonical_id,
        "cv_before": cv_id,
        "member_row": member(conn),
        "crosswalk_dc": crosswalk_row(conn, DC_CV),
        "crosswalk_marvel": crosswalk_row(conn, MARVEL_CV),
        "appearances_persona": appearances(conn, canonical_id),
        "appearances_marvel": appearances(conn, marvel) if marvel else {},
        "publishers_persona": publishers(conn, canonical_id),
        "credited_issues": len(credited_issues(conn, DC_CV)),
        "portrait": {"stored": stored, "url": bool(url)},
        "marvel": marvel,
    }


def _query(conn: psycopg.Connection, sql: str, params: tuple) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def plan_rows(conn: psycopg.Connection) -> list[tuple[str, str, str]]:
    """`(what, before, after)` — the dry-run table, one line per thing that moves."""
    canonical_id, cv_id = persona(conn)
    row = member(conn)
    dc_pin = crosswalk_row(conn, DC_CV)
    marvel_pin = crosswalk_row(conn, MARVEL_CV)
    stored, _ = portrait(conn, DC_CV)
    issue_count = len(credited_issues(conn, DC_CV))
    return [
        (
            f"character_member gcd {MEMBER_GCD}",
            f"{row}" if row else "none",
            f"({canonical_id}, 'manual')",
        ),
        (
            f"character_crosswalk cv {DC_CV}",
            f"{dc_pin}" if dc_pin else "none",
            f"({MEMBER_GCD}, 'manual')",
        ),
        (
            f"character_crosswalk cv {MARVEL_CV}",
            f"{marvel_pin}" if marvel_pin else "none",
            f"({MARVEL_GCD}, 'manual')",
        ),
        (
            f"canonical_character {canonical_id}.cv_character_id",
            f"{cv_id}",
            f"{DC_CV}",
        ),
        (
            f"character_issue for cv {DC_CV}'s {issue_count} stored issues",
            f"{appearances(conn, canonical_id)}",
            "re-projected onto this person",
        ),
        (
            f"cv.character {DC_CV}.image_url",
            "stored" if stored else "missing",
            "one ComicVine call" if not stored else "already there",
        ),
    ]


def apply(
    conn: psycopg.Connection, *, portrait_call: bool = True, commit: bool = True
) -> dict[str, object]:
    """The whole bundle. `commit=False` leaves it in the caller's transaction (tests)."""
    canonical_id, before = persona(conn)
    clash = holders(conn, canonical_id)
    if clash:
        raise SystemExit(f"cv {DC_CV} is already held by {clash[0][:2]} — refusing")
    wanted = pins()
    log_before = request_log(conn)

    with conn.transaction(), conn.cursor() as cur:
        # D119's shape: a member row is a person's decision, so it is `manual` and an
        # automatic pass may not revise it.
        cur.execute(
            """
            insert into character_member
                (gcd_character_id, canonical_id, method, confidence, notes)
            values (%s, %s, 'manual', 1.000, %s)
            on conflict (gcd_character_id) do update set
                canonical_id = excluded.canonical_id,
                method = 'manual',
                confidence = 1.000,
                notes = excluded.notes
            where character_member.method <> 'manual'
                or character_member.canonical_id <> excluded.canonical_id
            """,
            (MEMBER_GCD, canonical_id, wanted[DC_CV].note),
        )
        for cv_id, gcd_id in ((DC_CV, MEMBER_GCD), (MARVEL_CV, MARVEL_GCD)):
            characters.write_pin(cur, cv_id, gcd_id, wanted[cv_id].note)
        cur.execute(
            "update canonical_character set cv_character_id = %s, updated_at = now() "
            "where id = %s and cv_character_id is distinct from %s",
            (DC_CV, canonical_id, DC_CV),
        )
        linked = cur.rowcount

    moved = {"comicvine_rows_inserted": 0, "comicvine_rows_cleared": 0}
    issues = credited_issues(conn, DC_CV)
    for cv_issue_id in issues:
        result = merge_issue_credits(conn, cv_issue_id)
        moved["comicvine_rows_inserted"] += result["comicvine_rows_inserted"]
        moved["comicvine_rows_cleared"] += result["comicvine_rows_cleared"]
    if commit:
        conn.commit()

    stored, _ = portrait(conn, DC_CV)
    fetched = 0
    if portrait_call and not stored:
        api_key = os.environ.get("COMICVINE_API_KEY")
        if api_key:
            budget = RequestBudget(conn)
            client = ComicVineClient(api_key, budget=budget)
            character_images.fetch_one(conn, client, DC_CV)
            if commit:
                conn.commit()
            fetched = 1
            stored, _ = portrait(conn, DC_CV)

    return {
        "canonical": canonical_id,
        "cv_before": before,
        "cv_after": DC_CV,
        "linked": linked,
        "issues_reprojected": len(issues),
        "rows_inserted": moved["comicvine_rows_inserted"],
        "rows_cleared": moved["comicvine_rows_cleared"],
        "portrait_stored": stored,
        "portrait_calls": fetched,
        "request_log_before": log_before,
        "request_log_after": request_log(conn),
        "appearances_persona": appearances(conn, canonical_id),
        "appearances_marvel": appearances(conn, state(conn)["marvel"] or 0),
        "stats_persona": _counts(conn, canonical_id),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="D134: DC's Artemis gets ComicVine 4005-2359; the Marvel one keeps 72361."
    )
    parser.add_argument("--apply", action="store_true", help="keep the correction")
    parser.add_argument(
        "--no-portrait",
        action="store_true",
        help="skip the one ComicVine portrait call when the row has no picture",
    )
    args = parser.parse_args(argv)

    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    with psycopg.connect(url) as conn:
        conn.autocommit = False
        print("| what | before | after |")
        print("| --- | --- | --- |")
        for what, before, after in plan_rows(conn):
            print(f"| {what} | {before} | {after} |")
        print()
        print("before:", json.dumps(state(conn), sort_keys=True, default=str))
        if not args.apply:
            conn.rollback()
            print("\ndry run — nothing was written")
            return 0
        result = apply(conn, portrait_call=not args.no_portrait)
        print("\nafter:", json.dumps(result, sort_keys=True, default=str))
        for label, canonical_id in (
            ("dc persona", result["canonical"]),
            ("marvel persona", state(conn)["marvel"]),
        ):
            if canonical_id:
                print(f"\n{label} page:", json.dumps(page(conn, canonical_id), default=str))
        conn.commit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
