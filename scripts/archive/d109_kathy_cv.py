"""D109, superseded by D158: Batwoman's ComicVine id lives on gcd 5873, and this script
asserts that state instead of writing it.

What D109 was for: the merge folds GCD 5873, 39422 and 39433 into the persona filed
"Kathy Kane" (gcd 5875), and that row held ComicVine 81174 — Kathy Kane's own entry — so
"Open on ComicVine" opened a page the owner read as gibberish. D109 pointed 5875 at
Batwoman (9052) and D122 wrote the `cv_link` entry that kept it there.

What D158 found: the row the owner actually opens is gcd 5873 "Batwoman" — 2,611 credits
against Kathy Kane's 165, and the row the crosswalk pair 9052 -> 5873 already names. It
had no ComicVine id at all, so the Batwoman page was a monogram while the Kathy Kane page
wore Kate Kane's picture. One cv id links one canonical row, so the pin moved to 5873 and
33068911 (gcd 5875) keeps none — and the derivation then re-picks 81174 there, which is
Kathy Kane's own row and the right answer for her page. D158's report records that drift
from its block's "cv null".

So this script is an assertion now, in D126's shape for `scripts/d107_artemis.py`: it
reads the committed `cv_link` entries and both canonical rows and refuses (with a
sentence) if any of the four disagree with the decision. It writes nothing, and it makes
no ComicVine call.

    PYTHONPATH=backend python scripts/d109_kathy_cv.py
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "backend"))
load_dotenv(ROOT / ".env")

from longbox.character_merge import DEFAULT_OVERRIDES
from longbox.comicvine.characters import cv_links

#: The row D109 pinned, which D158 hands back to its own ComicVine entry.
KATHY_GCD = 5875
KATHY_NAME = "Kathy Kane"
KATHY_DISAMBIGUATION = "Batwoman, 1956-1985"
#: Kathy Kane's own ComicVine character — what the derivation re-picks for her row.
KATHY_CV = 81174

#: The row that carries Batwoman now: GCD 5873, the one the pair 9052 -> 5873 names.
BATWOMAN_GCD = 5873
BATWOMAN_CV = 9052


def row(conn: psycopg.Connection, gcd: int) -> tuple[int, str, str | None, int | None]:
    """`(canonical id, name, disambiguation, cv id)` for one GCD row, refusing a miss."""
    with conn.cursor() as cur:
        cur.execute(
            "select id, name, disambiguation, cv_character_id from canonical_character "
            "where gcd_character_id = %s",
            (gcd,),
        )
        rows = cur.fetchall()
    if len(rows) != 1:
        raise SystemExit(f"expected one canonical row for GCD {gcd}, found {len(rows)}")
    return rows[0]


def correct(conn: psycopg.Connection, *, apply: bool = False) -> dict[str, object]:
    """The four facts of the decision, checked. Writes nothing, whatever `apply` says."""
    canonical_id, name, disambiguation, kathy_cv = row(conn, KATHY_GCD)
    if (name, disambiguation) != (KATHY_NAME, KATHY_DISAMBIGUATION):
        raise SystemExit(
            f"canonical {canonical_id} is {name!r} / {disambiguation!r}, not the Kathy Kane "
            "persona this correction was about"
        )
    batwoman_id, batwoman_name, _batwoman_dis, batwoman_cv = row(conn, BATWOMAN_GCD)

    links = cv_links()
    if links.get(BATWOMAN_GCD) != BATWOMAN_CV:
        raise SystemExit(
            f"{DEFAULT_OVERRIDES.name} pins gcd {BATWOMAN_GCD} to cv "
            f"{links.get(BATWOMAN_GCD)}, not {BATWOMAN_CV} — D158's decision is the file's"
        )
    if KATHY_GCD in links:
        raise SystemExit(
            f"{DEFAULT_OVERRIDES.name} still pins gcd {KATHY_GCD} to cv {links[KATHY_GCD]}; "
            "one cv id links one canonical row, and D158 moved this one to 5873"
        )
    if kathy_cv != KATHY_CV:
        raise SystemExit(
            f"gcd {KATHY_GCD} holds cv {kathy_cv}, not its own row {KATHY_CV} — the "
            "derivation re-picks it, and a run that left it null would be a row with no "
            "'Open on ComicVine' at all"
        )
    if batwoman_cv != BATWOMAN_CV:
        raise SystemExit(
            f"gcd {BATWOMAN_GCD} ({batwoman_name}) holds cv {batwoman_cv}, not Batwoman's "
            f"{BATWOMAN_CV}"
        )

    return {
        "kathy_canonical": canonical_id,
        "kathy_cv": kathy_cv,
        "batwoman_canonical": batwoman_id,
        "batwoman_cv": batwoman_cv,
        "cv_link_pins": {
            BATWOMAN_GCD: links.get(BATWOMAN_GCD),
            KATHY_GCD: links.get(KATHY_GCD),
        },
        "changed": 0,
        "applied": apply,
        "cv_link_written": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="D109/D158: assert where Batwoman's ComicVine id lives."
    )
    parser.add_argument(
        "--apply", action="store_true", help="accepted and ignored: this script writes nothing"
    )
    args = parser.parse_args(argv)

    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    with psycopg.connect(url) as conn:
        report = correct(conn, apply=args.apply)
        for key, value in report.items():
            print(f"{key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
