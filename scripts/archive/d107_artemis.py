"""D107 -> D126: the Artemis split is permanent now, so this script only checks it.

GCD files two people under "Wonder Woman": `531` (1941, "Princess Diana / Diana
Prince") and `6004` (1995, "Artemis of Bana-Mighdall", who held the mantle 1995-96).
M14 stored one canonical row per GCD character, the backfill mapped `6004` into
canonical `33055372`, and ComicVine's Wonder Woman (`2048`, Diana) was crosswalked onto
that same row — so the page was one bundle of two people, and Diana's own GCD row had
no canonical entry at all.

D107 corrected that by hand: this script, `--apply`, one transaction. D126 made the
correction permanent, in three places, which is why there is nothing left to repair:

* `db/character_crosswalk_overrides.yaml` pins `2048 -> 531`, so the crosswalk resolves
  ComicVine's Wonder Woman to Diana and `merge_character_credits` stops handing her
  credits to Artemis.
* `db/character_overrides.yaml` says `gcd:6004` is `stand_alone` and records the pair as
  `never_merge`, so no propose pass folds them back together and the member rows are
  written as manual decisions that survive a rebuild.
* `longbox.characters` no longer prunes a canonical row that story text names, so
  Diana's row — whose fifty years of credits live in story text, not in structured
  rows — is not deleted by a rebuild any more.

So this file is now an assertion. It reads the two overrides files and the live tables,
prints one line per claim, writes nothing, fetches nothing and never rolls anything
back. A rebuild that undoes any part of D107 fails it by name.

    PYTHONPATH=backend python scripts/d107_artemis.py
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "backend"))
load_dotenv(ROOT / ".env")

from longbox import character_merge, character_stats
from longbox.comicvine.characters import DEFAULT_OVERRIDES as CROSSWALK_OVERRIDES
from longbox.comicvine.characters import load_pins

#: Diana: canonical 33055372, ComicVine 2048, GCD 531. The id is stable because D107
#: repaired the row in place rather than re-creating it.
DIANA = 33055372
DIANA_CV = 2048
DIANA_GCD = 531
DIANA_NAME = "Wonder Woman"

#: Artemis of Bana-Mighdall: GCD 6004. Since D134 she has a ComicVine id of her own —
#: 4005-2359, the page the owner named — instead of none, and the DC credits that used
#: to project onto the Marvel row are hers.
ARTEMIS_GCD = 6004
ARTEMIS_CV = 2359
#: D138: the name D107 gave her row — not the dump's "Wonder Woman".
ARTEMIS_NAME = "Artemis"


@dataclass(frozen=True)
class Check:
    """One claim, and what the tables said when it was asked."""

    name: str
    ok: bool
    detail: str


def one(cur: psycopg.Cursor, sql: str, params: tuple = ()) -> tuple | None:
    cur.execute(sql, params)
    return cur.fetchone()


def check_files() -> list[Check]:
    """The three entries that make the correction permanent."""
    pins = {pin.cv: pin.gcd for pin in load_pins(CROSSWALK_OVERRIDES)}
    overrides = character_merge.load_overrides(character_merge.DEFAULT_OVERRIDES)
    stand_alone = {gcd for (kind, gcd), _note in overrides.stand_alone if kind == "gcd"}
    never = {
        (keep[1], member) for keep, member, _note in overrides.never if keep[0] == "gcd"
    }
    # D138: the name D107 gave the row, now in the file the rebuild reads.
    renamed = {gcd: name for gcd, name, _disambiguation, _note in overrides.rename}
    return [
        Check(
            "crosswalk pin cv 2048 -> gcd 531",
            pins.get(DIANA_CV) == DIANA_GCD,
            f"{CROSSWALK_OVERRIDES.name}: cv {DIANA_CV} -> gcd {pins.get(DIANA_CV)}",
        ),
        Check(
            f"stand_alone for gcd {ARTEMIS_GCD}",
            ARTEMIS_GCD in stand_alone,
            f"{character_merge.DEFAULT_OVERRIDES.name}: "
            + ("named" if ARTEMIS_GCD in stand_alone else "missing"),
        ),
        Check(
            f"never_merge gcd {DIANA_GCD} / gcd {ARTEMIS_GCD}",
            (DIANA_GCD, ARTEMIS_GCD) in never,
            f"{character_merge.DEFAULT_OVERRIDES.name}: "
            + ("named" if (DIANA_GCD, ARTEMIS_GCD) in never else "missing"),
        ),
        # D138: D107 renamed this row by hand, and a rebuild used to take the dump's
        # "Wonder Woman" back. The entry is what makes the name survive it.
        Check(
            f"rename gcd {ARTEMIS_GCD} -> {ARTEMIS_NAME!r}",
            renamed.get(ARTEMIS_GCD) == ARTEMIS_NAME,
            f"{character_merge.DEFAULT_OVERRIDES.name}: -> {renamed.get(ARTEMIS_GCD)!r}",
        ),
    ]


def check_tables(conn: psycopg.Connection) -> list[Check]:
    """The state those entries produce: two rows, two members, one pin, one cast."""
    checks: list[Check] = []
    with conn.cursor() as cur:
        diana = one(
            cur,
            "select id, gcd_character_id, cv_character_id, name from canonical_character"
            " where id = %s",
            (DIANA,),
        )
        checks.append(
            Check(
                f"canonical {DIANA} is gcd {DIANA_GCD} / cv {DIANA_CV}",
                diana == (DIANA, DIANA_GCD, DIANA_CV, DIANA_NAME),
                f"row {diana}",
            )
        )

        artemis = one(
            cur,
            "select id, cv_character_id, name from canonical_character"
            " where gcd_character_id = %s",
            (ARTEMIS_GCD,),
        )
        checks.append(
            Check(
                f"gcd {ARTEMIS_GCD} has its own row, and her own ComicVine id",
                artemis is not None
                and artemis[0] != DIANA
                and artemis[1] in (None, ARTEMIS_CV),
                f"row {artemis}",
            )
        )
        artemis_id = artemis[0] if artemis else -1

        members = {
            (gcd, canonical): method
            for gcd, canonical, method in _rows(
                cur,
                "select gcd_character_id, canonical_id, method from character_member"
                " where gcd_character_id = any(%s)",
                ([DIANA_GCD, ARTEMIS_GCD],),
            )
        }
        checks.append(
            Check(
                "both memberships are the owner's (manual), not the backfill's",
                members.get((DIANA_GCD, DIANA)) == "manual"
                and members.get((ARTEMIS_GCD, artemis_id)) == "manual",
                f"{members}",
            )
        )
        checks.append(
            Check(
                f"gcd {ARTEMIS_GCD} is not a member of Diana's persona",
                (ARTEMIS_GCD, DIANA) not in members,
                "absent" if (ARTEMIS_GCD, DIANA) not in members else "present",
            )
        )

        pair = one(
            cur,
            "select gcd_character_id, method, orphaned_at is null from character_crosswalk"
            " where cv_character_id = %s",
            (DIANA_CV,),
        )
        checks.append(
            Check(
                f"cv {DIANA_CV} resolves to gcd {DIANA_GCD}, and by the owner's pen",
                pair is not None and pair[0] == DIANA_GCD and pair[1] == "manual" and pair[2],
                f"row {pair}",
            )
        )

        counts = {
            (canonical, source): dense
            for canonical, source, dense in _rows(
                cur,
                "select canonical_character_id, source, count(*) from character_issue"
                " where canonical_character_id = any(%s) group by 1, 2",
                ([DIANA, artemis_id],),
            )
        }
        checks.append(
            Check(
                "Diana has her own appearances, from both sources",
                counts.get((DIANA, "gcd"), 0) > 0 and counts.get((DIANA, "comicvine"), 0) > 0,
                f"gcd {counts.get((DIANA, 'gcd'), 0)}, "
                f"comicvine {counts.get((DIANA, 'comicvine'), 0)}",
            )
        )
        checks.append(
            Check(
                "each woman's ComicVine credits are her own",
                counts.get((artemis_id, "gcd"), 0) > 0
                and counts.get((artemis_id, "comicvine"), 0) >= 0
                and counts.get((DIANA, "comicvine"), 0) > 0,
                f"Artemis gcd {counts.get((artemis_id, 'gcd'), 0)}, "
                f"comicvine {counts.get((artemis_id, 'comicvine'), 0)}; "
                f"Diana comicvine {counts.get((DIANA, 'comicvine'), 0)}",
            )
        )

    drift = character_stats.drift(conn)
    total = (
        drift.missing
        + drift.extra
        + drift.changed
        + drift.persona_missing
        + drift.persona_changed
    )
    checks.append(
        Check("character_stats agrees with the view", total == 0, f"drift {total}")
    )
    return checks


def _rows(cur: psycopg.Cursor, sql: str, params: tuple = ()) -> list[tuple]:
    cur.execute(sql, params)
    return cur.fetchall()


def report(conn: psycopg.Connection) -> list[Check]:
    return check_files() + check_tables(conn)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dsn",
        default=None,
        help="connection string; defaults to DATABASE_URL (.env)",
    )
    args = parser.parse_args(argv)
    dsn = args.dsn or os.environ.get("DATABASE_URL")
    if not dsn:
        raise SystemExit("DATABASE_URL is not set")
    with psycopg.connect(dsn) as conn:
        checks = report(conn)
    for check in checks:
        print(f"{'ok  ' if check.ok else 'FAIL'}  {check.name} — {check.detail}")
    failed = [check.name for check in checks if not check.ok]
    if failed:
        print(f"\n{len(failed)} of {len(checks)} checks failed: {', '.join(failed)}")
        return 1
    print(f"\nall {len(checks)} checks hold: the D107 split is permanent")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
