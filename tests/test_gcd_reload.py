"""D124: a dump reload re-pairs what the new dump made findable."""

from __future__ import annotations

import sqlite3
import sys
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

from support import ROOT, database_url
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import load_gcd

#: Where the fixture dump is loaded. Never `gcd`: a synthetic dump merged into the
#: real schema would delete every row it does not carry.
SCRATCH = "gcd_d124_fixture"
SCRATCH_SKIPPED = "gcd_d124_skipped"
SCRATCH_ORPHAN = "gcd_d124_orphan"

#: The publisher, series and issues the "new dump" brings: GCD's own shape, ids no
#: real row will ever use.
GCD_PUBLISHER = 993_800_001
GCD_PUBLISHER_NAME = "Longbox Test House"
GCD_SERIES = 993_800_002
GCD_SERIES_NAME = "Synthetic Reload Quarterly"
GCD_YEAR = 2026
GCD_ISSUES = (
    (993_800_011, "1", "2026-03-00"),
    (993_800_012, "2", "2026-04-00"),
    (993_800_013, "3", "2026-05-00"),
)

#: A collected edition that reprints all three, so `sync_editions` has something to
#: derive: `edition_issue` links a canonical issue through its GCD reprint origin.
EDITION_SERIES = 993_800_020
EDITION_SERIES_NAME = "Synthetic Reload Omnibus"
EDITION_ISSUE = 993_800_021
REPRINTS = (993_800_031, 993_800_032, 993_800_033)

#: The volume nobody has paired: the catalogue names it, the fetch stored its issues,
#: and the three issues pair one for one against the series above.
CV_VOLUME = 993_851
CV_VOLUME_NAME = "Synthetic Reload Quarterly"
CV_PUBLISHER = GCD_PUBLISHER_NAME
CV_ISSUES = (
    (993_851_001, "1", "2026-03-00"),
    (993_851_002, "2", "2026-04-00"),
    (993_851_003, "3", "2026-05-00"),
)

#: The `--no-pair` volume: same shape, one issue, and a series of its own so the two
#: tests cannot see each other's pairs.
CV_SKIPPED = 993_852
CV_SKIPPED_NAME = "Synthetic Skipped Quarterly"
GCD_SKIPPED_SERIES = 993_800_003
GCD_SKIPPED_ISSUE = 993_800_014
CV_SKIPPED_ISSUES = ((993_852_001, "1", "2026-03-00"),)

#: The sweep's pin: a series in `gcd`, a crosswalk row pointing at it, and a dump that
#: deliberately does not carry it.
CV_ORPHAN = 993_853
ORPHAN_SERIES = 993_800_090
ORPHAN_SERIES_NAME = "Synthetic Vanished Quarterly"

FIXTURE_SERIES = (
    GCD_SERIES,
    GCD_SKIPPED_SERIES,
    ORPHAN_SERIES,
    EDITION_SERIES,
)
FIXTURE_ISSUES = (
    tuple(issue for issue, _, _ in GCD_ISSUES)
    + (GCD_SKIPPED_ISSUE, EDITION_ISSUE)
)
FIXTURE_VOLUMES = (CV_VOLUME, CV_SKIPPED)
#: Every ComicVine volume this file can leave a canonical row for, including the one
#: whose only row is the crosswalk the sweep flags: `sync_canonical` projects every
#: live crosswalk row, so the orphan fixture gets a series row too.
CANONICAL_VOLUMES = (*FIXTURE_VOLUMES, CV_ORPHAN)


# ---------------------------------------------------------------------------
# The fixture: rows in `gcd` and `cv`, and the dump that says the same thing.
# ---------------------------------------------------------------------------


def seed(conn: psycopg.Connection) -> None:
    """The new dump's rows, two ComicVine volumes, and the edition, committed."""
    with conn.cursor() as cur:
        cur.execute(
            "insert into gcd.gcd_publisher (id, name) values (%s, %s)",
            (GCD_PUBLISHER, GCD_PUBLISHER_NAME),
        )
        for series_id, name in (
            (GCD_SERIES, GCD_SERIES_NAME),
            (GCD_SKIPPED_SERIES, CV_SKIPPED_NAME),
            (ORPHAN_SERIES, ORPHAN_SERIES_NAME),
            (EDITION_SERIES, EDITION_SERIES_NAME),
        ):
            cur.execute(
                "insert into gcd.gcd_series"
                " (id, name, publisher_id, year_began, language_id)"
                " values (%s, %s, %s, %s, 25)",
                (series_id, name, GCD_PUBLISHER, GCD_YEAR),
            )
        for issue_id, number, key_date in GCD_ISSUES:
            cur.execute(
                "insert into gcd.gcd_issue"
                " (id, series_id, number, key_date, page_count)"
                " values (%s, %s, %s, %s, 32)",
                (issue_id, GCD_SERIES, number, key_date),
            )
        cur.execute(
            "insert into gcd.gcd_issue"
            " (id, series_id, number, key_date, page_count)"
            " values (%s, %s, '1', '2026-06-00', 32)",
            (GCD_SKIPPED_ISSUE, GCD_SKIPPED_SERIES),
        )
        cur.execute(
            "insert into gcd.gcd_issue"
            " (id, series_id, number, key_date, page_count)"
            " values (%s, %s, '1', '2026-09-00', 200)",
            (EDITION_ISSUE, EDITION_SERIES),
        )
        cur.executemany(
            "insert into gcd.gcd_reprint (id, origin_issue_id, target_issue_id)"
            " values (%s, %s, %s)",
            [
                (reprint_id, origin, EDITION_ISSUE)
                for reprint_id, origin in zip(REPRINTS, FIXTURE_ISSUES[:3], strict=True)
            ],
        )
        # The volume the load pairs: catalogue first, then the fetched issues, so
        # `plan_volumes` finds it through the spine and the year gate has a start year.
        for volume_id, name, issues in (
            (CV_VOLUME, CV_VOLUME_NAME, CV_ISSUES),
            (CV_SKIPPED, CV_SKIPPED_NAME, CV_SKIPPED_ISSUES),
        ):
            cur.execute(
                "insert into cv.catalog_volume"
                " (cv_volume_id, name, publisher_name, start_year)"
                " values (%s, %s, %s, %s)",
                (volume_id, name, CV_PUBLISHER, GCD_YEAR),
            )
            for cv_issue_id, number, cover_date in issues:
                cur.execute(
                    "insert into cv.issue"
                    " (cv_issue_id, cv_volume_id, issue_number, cover_date)"
                    " values (%s, %s, %s, %s)",
                    (cv_issue_id, volume_id, number, cover_date),
                )
        # The pin: a real pair whose target the fixture dump will not carry.
        cur.execute(
            "insert into volume_crosswalk"
            " (cv_volume_id, gcd_series_id, method, confidence)"
            " values (%s, %s, 'manual', 1.0)",
            (CV_ORPHAN, ORPHAN_SERIES),
        )
    conn.commit()


def cleanup(conn: psycopg.Connection) -> None:
    """Delete every row this file wrote, in dependency order, and the scratch schemas."""
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute(
            "delete from edition_issue where canonical_edition_id in"
            " (select id from canonical_edition where gcd_issue_id = %s)",
            (EDITION_ISSUE,),
        )
        cur.execute(
            "delete from canonical_edition where gcd_issue_id = %s", (EDITION_ISSUE,)
        )
        cur.execute(
            "delete from canonical_issue where canonical_series_id in"
            " (select id from canonical_series where cv_volume_id = any(%s))",
            (list(CANONICAL_VOLUMES),),
        )
        cur.execute(
            "delete from canonical_series where cv_volume_id = any(%s)",
            (list(CANONICAL_VOLUMES),),
        )
        cur.execute(
            "delete from issue_crosswalk where cv_issue_id in"
            " (select cv_issue_id from cv.issue where cv_volume_id = any(%s))",
            (list(FIXTURE_VOLUMES),),
        )
        cur.execute(
            "delete from volume_crosswalk where cv_volume_id = any(%s)",
            ([*FIXTURE_VOLUMES, CV_ORPHAN],),
        )
        cur.execute(
            "delete from volume_pairing where cv_volume_id = any(%s)",
            (list(FIXTURE_VOLUMES),),
        )
        cur.execute(
            "delete from cv.issue where cv_volume_id = any(%s)",
            (list(FIXTURE_VOLUMES),),
        )
        cur.execute(
            "delete from cv.catalog_volume where cv_volume_id = any(%s)",
            (list(FIXTURE_VOLUMES),),
        )
        cur.execute(
            "delete from gcd.gcd_reprint where target_issue_id = %s", (EDITION_ISSUE,)
        )
        cur.execute(
            "delete from gcd.gcd_issue where id = any(%s)", (list(FIXTURE_ISSUES),)
        )
        cur.execute(
            "delete from gcd.gcd_series where id = any(%s)", (list(FIXTURE_SERIES),)
        )
        cur.execute("delete from gcd.gcd_publisher where id = %s", (GCD_PUBLISHER,))
        for schema in (SCRATCH, SCRATCH_SKIPPED, SCRATCH_ORPHAN):
            cur.execute(
                sql.SQL("drop schema if exists {} cascade").format(sql.Identifier(schema))
            )
    conn.commit()


def capture(conn: psycopg.Connection) -> None:
    """Keep the three tables a sweep can move, so a test can put them back."""
    with conn.cursor() as cur:
        cur.execute("drop table if exists _d124_volume_orphans")
        cur.execute(
            "create temp table _d124_volume_orphans as"
            " select cv_volume_id, gcd_series_id, orphaned_at from volume_crosswalk"
        )
        cur.execute("drop table if exists _d124_issue_orphans")
        cur.execute(
            "create temp table _d124_issue_orphans as"
            " select cv_issue_id, gcd_issue_id, orphaned_at from issue_crosswalk"
        )
        cur.execute("drop table if exists _d124_unmatched")
        cur.execute("create temp table _d124_unmatched as select * from issue_unmatched")
    conn.commit()


def restore(conn: psycopg.Connection) -> None:
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute(
            "update volume_crosswalk c set orphaned_at = t.orphaned_at"
            " from _d124_volume_orphans t"
            " where t.cv_volume_id = c.cv_volume_id"
            " and t.gcd_series_id = c.gcd_series_id"
        )
        cur.execute(
            "update issue_crosswalk c set orphaned_at = t.orphaned_at"
            " from _d124_issue_orphans t"
            " where t.cv_issue_id = c.cv_issue_id"
            " and t.gcd_issue_id = c.gcd_issue_id"
        )
        cur.execute("delete from issue_unmatched")
        cur.execute("insert into issue_unmatched select * from _d124_unmatched")
    conn.commit()


def snapshot_stats(conn: psycopg.Connection) -> list[tuple]:
    """Full character_stats rows, updated_at included, in a stable order.

    The re-match's recount rebuilds the whole table and re-stamps updated_at on
    every row it touches, so the fixture snapshots the table before the load and
    puts it back byte-exact in cleanup — the same applied() pattern
    test_character_member.py uses for character_stats.
    """
    with conn.cursor() as cur:
        cur.execute(
            "select canonical_id, catalog_issues, owned_issues, read_issues,"
            " persona_shelf_issues, updated_at from character_stats"
            " order by canonical_id"
        )
        return cur.fetchall()


def restore_stats(conn: psycopg.Connection, stats: list[tuple]) -> None:
    """Put character_stats back byte-exact, updated_at included."""
    with conn.cursor() as cur:
        cur.execute("delete from character_stats")
        if stats:
            cur.executemany(
                "insert into character_stats (canonical_id, catalog_issues, owned_issues,"
                " read_issues, persona_shelf_issues, updated_at)"
                " values (%s, %s, %s, %s, %s, %s)",
                stats,
            )
    conn.commit()


def gcd_columns(
    conn: psycopg.Connection, table: str
) -> list[tuple[str, str, int | None, int | None]]:
    with conn.cursor() as cur:
        cur.execute(
            "select column_name, data_type, numeric_precision, numeric_scale"
            " from information_schema.columns where table_schema = 'gcd'"
            " and table_name = %s order by ordinal_position",
            (table,),
        )
        return [tuple(row) for row in cur.fetchall()]


def sqlite_type(data_type: str, precision: int | None, scale: int | None) -> str:
    """The declared type the loader reads back: bigint → INTEGER, numeric → decimal."""
    if data_type == "bigint":
        return "INTEGER"
    if data_type == "numeric" and precision is not None:
        return "TEXT"
    return "TEXT"


def crosswalk_targets(conn: psycopg.Connection) -> tuple[set[int], set[int]]:
    """The GCD ids the copy's crosswalk actually points at, restricted to rows it has."""
    with conn.cursor() as cur:
        cur.execute(
            "select distinct gcd_series_id from volume_crosswalk where exists"
            " (select 1 from gcd.gcd_series s where s.id = volume_crosswalk.gcd_series_id)"
        )
        series = {int(row[0]) for row in cur.fetchall()}
        cur.execute(
            "select distinct gcd_issue_id from issue_crosswalk where exists"
            " (select 1 from gcd.gcd_issue i where i.id = issue_crosswalk.gcd_issue_id)"
        )
        issues = {int(row[0]) for row in cur.fetchall()}
    return series, issues


def write_dump(
    path: Path, conn: psycopg.Connection, *, drop_series: int | None = None
) -> Path:
    """A dump of exactly what this fixture's claims need."""
    series_targets, issue_targets = crosswalk_targets(conn)
    series_ids = series_targets | set(FIXTURE_SERIES)
    if drop_series is not None:
        series_ids.discard(drop_series)
    issue_ids = issue_targets | set(FIXTURE_ISSUES)
    with conn.cursor() as cur:
        cur.execute(
            "select distinct publisher_id from gcd.gcd_series where id = any(%s)"
            " and publisher_id is not null",
            (sorted(series_ids),),
        )
        publisher_ids = {int(row[0]) for row in cur.fetchall()} | {GCD_PUBLISHER}

    if path.exists():
        path.unlink()
    lite = sqlite3.connect(path)
    try:
        for table, ids in (
            ("gcd_publisher", sorted(publisher_ids)),
            ("gcd_series", sorted(series_ids)),
            ("gcd_issue", sorted(issue_ids)),
        ):
            columns = gcd_columns(conn, table)
            names = [column[0] for column in columns]
            declared = ", ".join(
                f'"{name}" {sqlite_type(kind, precision, scale)}'
                for name, kind, precision, scale in columns
            )
            lite.execute(
                f'create table "{table}" ({declared}, primary key ("id"))'
            )
            # A numeric column travels as text: Decimal is not a SQLite value.
            selected = ", ".join(
                f'"{name}"::text' if kind == "numeric" else f'"{name}"'
                for name, kind, _, _ in columns
            )
            with conn.cursor() as cur:
                cur.execute(
                    f"select {selected} from gcd.{table} where id = any(%s)",
                    (ids,),
                )
                rows = cur.fetchall()
            placeholders = ", ".join("?" for _ in names)
            lite.executemany(
                f'insert into "{table}" values ({placeholders})', rows
            )
        lite.commit()
    finally:
        lite.close()
    return path


# ---------------------------------------------------------------------------
# Reading the result.
# ---------------------------------------------------------------------------


def crosswalk_row(conn: psycopg.Connection, cv_volume_id: int) -> tuple[int, str] | None:
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_series_id, method from volume_crosswalk"
            " where cv_volume_id = %s and orphaned_at is null",
            (cv_volume_id,),
        )
        row = cur.fetchone()
    return (int(row[0]), row[1]) if row is not None else None


def canonical_series_row(
    conn: psycopg.Connection, cv_volume_id: int
) -> tuple[int, str] | None:
    with conn.cursor() as cur:
        cur.execute(
            "select id, name from canonical_series where cv_volume_id = %s",
            (cv_volume_id,),
        )
        row = cur.fetchone()
    return (int(row[0]), row[1]) if row is not None else None


def canonical_issues(
    conn: psycopg.Connection, cv_volume_id: int
) -> dict[int, int | None]:
    with conn.cursor() as cur:
        cur.execute(
            "select i.cv_issue_id, ci.id from cv.issue i"
            " left join canonical_issue ci on ci.cv_issue_id = i.cv_issue_id"
            " where i.cv_volume_id = %s order by i.issue_number",
            (cv_volume_id,),
        )
        return {
            int(row[0]): (int(row[1]) if row[1] is not None else None)
            for row in cur.fetchall()
        }


def edition_contents(conn: psycopg.Connection) -> list[int]:
    with conn.cursor() as cur:
        cur.execute(
            "select ei.canonical_issue_id from edition_issue ei"
            " join canonical_edition ce on ce.id = ei.canonical_edition_id"
            " where ce.gcd_issue_id = %s order by ei.canonical_issue_id",
            (EDITION_ISSUE,),
        )
        return [int(row[0]) for row in cur.fetchall()]


def edition_digest(conn: psycopg.Connection) -> tuple[int, str]:
    with conn.cursor() as cur:
        cur.execute(
            "select count(*), md5(coalesce(string_agg("
            "  ei.canonical_edition_id::text || ':' || ei.canonical_issue_id::text,"
            "  '|' order by ei.canonical_edition_id, ei.canonical_issue_id"
            "), '')) from edition_issue ei"
        )
        return cur.fetchone()


def stats_digest(conn: psycopg.Connection) -> str:
    with conn.cursor() as cur:
        cur.execute(
            "select md5(coalesce(string_agg("
            "  canonical_id::text || ':' || catalog_issues::text || ':'"
            "  || owned_issues::text || ':' || read_issues::text || ':'"
            "  || persona_shelf_issues::text,"
            "  '|' order by canonical_id"
            "), '')) from character_stats"
        )
        return cur.fetchone()[0]


def request_log_mark(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        return cur.fetchone()[0]


def spent_since(conn: psycopg.Connection, mark: int) -> list[str]:
    with conn.cursor() as cur:
        cur.execute(
            "select endpoint from cv.request_log where id > %s order by id", (mark,)
        )
        return [row[0] for row in cur.fetchall()]


def orphaned_volumes(conn: psycopg.Connection) -> set[int]:
    with conn.cursor() as cur:
        cur.execute(
            "select cv_volume_id from volume_crosswalk where orphaned_at is not null"
        )
        return {int(row[0]) for row in cur.fetchall()}


@pytest.fixture
def db() -> Iterator[psycopg.Connection]:
    url = database_url()
    with psycopg.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "select to_regclass('gcd.gcd_series'), to_regclass('canonical_series')"
            )
            if any(row is None for row in cur.fetchone()):
                pytest.skip("the GCD and canonical tables are not migrated")
        cleanup(conn)
        seed(conn)
        capture(conn)
        stats = snapshot_stats(conn)
        try:
            yield conn
        finally:
            cleanup(conn)
            restore(conn)
            restore_stats(conn, stats)
            assert snapshot_stats(conn) == stats, "character_stats was not restored"


def summary_line(out: str) -> dict[str, str]:
    """The `re-match:` line as a dict, so a run's numbers can be asserted one by one."""
    for line in out.splitlines():
        if line.startswith("re-match: "):
            return dict(
                part.split("=", 1)
                for part in line.removeprefix("re-match: ").split(" ")
                if part
            )
    raise AssertionError(f"no re-match line in:\n{out}")


# ---------------------------------------------------------------------------
# The claim.
# ---------------------------------------------------------------------------


def test_the_load_pairs_projects_and_refills_the_book_that_reprints_it(
    db: psycopg.Connection, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """One `main()` run: the dump arrives, the volume pairs, the book fills in."""
    mark = request_log_mark(db)
    stats_before = stats_digest(db)
    assert crosswalk_row(db, CV_VOLUME) is None
    assert canonical_series_row(db, CV_VOLUME) is None
    assert edition_contents(db) == [], "the fixture edition exists before the pair"

    dump = write_dump(tmp_path / "d124.db", db)
    with sqlite3.connect(dump) as dump_series:
        dumped = dump_series.execute(
            'select count(*) from "gcd_series" where id = ?', (GCD_SERIES,)
        ).fetchone()[0]
        crosswalked = dump_series.execute(
            'select count(*) from "gcd_issue"'
        ).fetchone()[0]
    assert dumped == 1, "the fixture dump does not carry the series it is about"
    assert crosswalked >= len(FIXTURE_ISSUES), "the dump lost the issues it must carry"

    code = load_gcd.main(
        [
            "--sqlite",
            str(dump),
            "--schema",
            SCRATCH,
            "--only",
            str(CV_VOLUME),
            "--candidates",
            str(tmp_path / "candidates.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0

    # The load ran, and the sweep found no volume target missing: the dump carries
    # every one the copy's crosswalk names.
    assert "loaded 3 tables" in out, out
    assert "volume=0" in out, out
    assert orphaned_volumes(db) == set(), "a live pair was flagged by the fixture dump"

    # (a) the pair, at the runtime gate's own word for it.
    assert crosswalk_row(db, CV_VOLUME) == (GCD_SERIES, "exact")
    series = canonical_series_row(db, CV_VOLUME)
    assert series is not None and series[1] == GCD_SERIES_NAME
    issues = canonical_issues(db, CV_VOLUME)
    assert len(issues) == len(CV_ISSUES)
    assert all(row is not None for row in issues.values()), "an issue kept no canonical row"
    with db.cursor() as cur:
        cur.execute(
            "select gcd_issue_id from canonical_issue where cv_issue_id = any(%s)"
            " order by gcd_issue_id",
            ([cv_issue for cv_issue, _, _ in CV_ISSUES],),
        )
        assert [int(row[0]) for row in cur.fetchall()] == [
            issue for issue, _, _ in GCD_ISSUES
        ]
    # (c) the book that reprints them lists them now.
    assert sorted(edition_contents(db)) == sorted(
        row for row in issues.values() if row is not None
    )

    # The summary line, one number at a time.
    line = summary_line(out)
    assert line["volumes_scanned"] == "1", line
    assert line["paired"] == "1", line
    assert line["issues_crosswalked"] == str(len(CV_ISSUES)), line
    assert line["candidates"] == "0", line
    assert int(line["canonical_series"]) >= 1 and int(line["canonical_issues"]) >= 1, line
    assert int(line["edition_issues"]) >= len(CV_ISSUES), line

    # The candidates file is the reviewer's copy of what the gate left: here, nothing
    # was left, and the header is still written.
    candidates = (tmp_path / "candidates.csv").read_text(encoding="utf-8")
    assert candidates.splitlines()[0].startswith("decision,cv_volume_id")

    # D124 spends no ComicVine budget, and the character recount moved nothing.
    assert not spent_since(db, mark), "the load's re-match spent ComicVine budget"
    assert stats_digest(db) == stats_before, "the re-match moved the character counts"


def test_a_second_run_pairs_nothing(
    db: psycopg.Connection, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Idempotent: the plan is `plan_volumes`, and a paired volume is not in it."""
    dump = write_dump(tmp_path / "d124.db", db)
    argv = [
        "--sqlite",
        str(dump),
        "--schema",
        SCRATCH,
        "--only",
        str(CV_VOLUME),
        "--candidates",
        str(tmp_path / "candidates.csv"),
    ]
    assert load_gcd.main(argv) == 0
    capsys.readouterr()
    digest = edition_digest(db)

    assert load_gcd.main(argv) == 0
    out = capsys.readouterr().out
    line = summary_line(out)
    assert line["volumes_scanned"] == "0", line
    assert line["paired"] == "0", line
    assert line["candidates"] == "0", line
    assert edition_digest(db) == digest, "the second run rewrote the editions"


def test_no_pair_leaves_the_volume_exactly_as_it_was(
    db: psycopg.Connection, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`--no-pair` is the old behaviour, by name: the load merges and stops."""
    mark = request_log_mark(db)
    dump = write_dump(tmp_path / "d124.db", db)
    code = load_gcd.main(
        [
            "--sqlite",
            str(dump),
            "--schema",
            SCRATCH_SKIPPED,
            "--only",
            str(CV_SKIPPED),
            "--no-pair",
            "--candidates",
            str(tmp_path / "candidates.csv"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "re-match:" not in out, out
    assert "loaded 3 tables" in out, out
    assert crosswalk_row(db, CV_SKIPPED) is None, "--no-pair paired anyway"
    assert canonical_series_row(db, CV_SKIPPED) is None
    assert not (tmp_path / "candidates.csv").exists(), "a skipped pass wrote a file"
    assert not spent_since(db, mark)


def test_a_vanished_target_is_flagged_not_deleted(
    db: psycopg.Connection, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The sweep's own rule, unchanged by D124: orphan the row, never remove it."""
    dump = write_dump(tmp_path / "d124-orphan.db", db, drop_series=ORPHAN_SERIES)
    assert (
        load_gcd.main(
            [
                "--sqlite",
                str(dump),
                "--schema",
                SCRATCH_ORPHAN,
                "--no-pair",
                "--candidates",
                str(tmp_path / "candidates.csv"),
            ]
        )
        == 0
    )
    out = capsys.readouterr().out

    assert orphaned_volumes(db) == {CV_ORPHAN}, out
    with db.cursor() as cur:
        cur.execute(
            "select gcd_series_id, orphaned_at is not null from volume_crosswalk"
            " where cv_volume_id = %s",
            (CV_ORPHAN,),
        )
        row = cur.fetchone()
    assert row is not None, "the sweep deleted the crosswalk row"
    assert int(row[0]) == ORPHAN_SERIES, "the sweep rewrote the target"
    assert row[1] is True

    # And the projection rule around it holds: an orphaned pair is not a live pair.
    assert crosswalk_row(db, CV_ORPHAN) is None
