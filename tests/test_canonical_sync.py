from __future__ import annotations

import os

import psycopg
import pytest
from dotenv import load_dotenv
from longbox.canonical import (
    backfill_cv_only_rows,
    fold_cv_only_duplicates,
    sync_canonical,
)

ROOT = os.path.dirname(os.path.dirname(__file__))
load_dotenv(os.path.join(ROOT, ".env"))

CV_VOLUME = 991002
CV_ISSUE = 9910002
GCD_SERIES = 991234567
GCD_ISSUE = 991234568

#: D83: a volume fetched by the issue-list route, so it has `cv.issue` rows and no
#: `volume_crosswalk` row — the shape the backfill exists for.
CV_ONLY_VOLUME = 991003
CV_ONLY_ISSUES = (9910003, 9910004)
#: An issue the *paired* volume has no crosswalk row for, which the backfill must
#: leave alone: a pair is D81/D82's business, and this milestone pairs nothing.
UNLINKED_IN_PAIRED_VOLUME = 9910005

#: D117: one printing, two canonical rows. `MERGED_ISSUE_OLDER` carries the GCD identity
#: and the read mark; `MERGED_ISSUE_CV_ONLY` is the row a fetch made, with a read of its
#: own and an edition link. Pairing the volume gives the second row the same identity, so
#: the projection must fold it into the first rather than leave two rows for one issue.
#: `FILLED_ISSUE` is the other half of the claim: a cv-only row nothing competes with
#: keeps its id and simply gains the identity.
MERGED_VOLUME = 991006
MERGED_ISSUE_OLDER = 9910006
MERGED_ISSUE_CV_ONLY = 9910007
FILLED_ISSUE = 9910008
GCD_MERGED_SERIES = 991234580
GCD_MERGED_ISSUE = 991234581
GCD_FILLED_ISSUE = 991234582
MERGE_EDITION = 991234590
MERGED_READS = {
    MERGED_ISSUE_OLDER: "2026-01-01",
    MERGED_ISSUE_CV_ONLY: "2026-02-02",
    FILLED_ISSUE: "2026-03-03",
}
D117_ISSUES = (MERGED_ISSUE_OLDER, MERGED_ISSUE_CV_ONLY, FILLED_ISSUE)

#: D84: a paired volume the catalogue names and `cv.volume` does not — the shape cv 4564
#: has, and the reason the projection needed a second name source.
NAMED_BY_CATALOGUE = 991004
GCD_FOR_CATALOGUE = 991234570
CATALOGUE_NAME = "Synthetic Catalogue Volume"
#: D84: a row that already carries a real name, whose sources are gone — the square a
#: bare fallback would rename to `CV volume <id>`.
ALREADY_NAMED = 991005
GCD_FOR_NAMED = 991234571
KEPT_NAME = "Synthetic Kept Volume"


def cleanup(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "select id from canonical_issue where cv_issue_id = %s", (CV_ISSUE,)
        )
        issue = cur.fetchone()
        if issue:
            cur.execute(
                "delete from user_issue_read where canonical_issue_id = %s", (issue[0],)
            )
            cur.execute(
                "delete from canonical_issue where cv_issue_id = %s", (CV_ISSUE,)
            )
        cur.execute(
            "delete from canonical_series where cv_volume_id = %s", (CV_VOLUME,)
        )
        cur.execute("delete from issue_crosswalk where cv_issue_id = %s", (CV_ISSUE,))
        cur.execute(
            "delete from volume_crosswalk where cv_volume_id = %s", (CV_VOLUME,)
        )
        cur.execute("delete from cv.issue where cv_issue_id = %s", (CV_ISSUE,))
    conn.commit()


@pytest.fixture
def conn():
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    with psycopg.connect(url) as connection:
        with connection.cursor() as cur:
            cur.execute("select to_regclass('canonical_issue')")
            if cur.fetchone()[0] is None:
                pytest.skip("canonical tables are not migrated")
        cleanup(connection)
        with connection.cursor() as cur:
            cur.execute(
                "insert into volume_crosswalk "
                "(cv_volume_id, gcd_series_id, method, confidence) "
                "values (%s, %s, 'manual', 1.0)",
                (CV_VOLUME, GCD_SERIES),
            )
            cur.execute(
                "insert into issue_crosswalk "
                "(cv_issue_id, gcd_issue_id, method, confidence) "
                "values (%s, %s, 'manual', 1.0)",
                (CV_ISSUE, GCD_SERIES),
            )
            cur.execute(
                "insert into cv.issue (cv_issue_id, cv_volume_id, issue_number) "
                "values (%s, %s, '1')",
                (CV_ISSUE, CV_VOLUME),
            )
        connection.commit()
        yield connection
        cleanup(connection)


def state(conn: psycopg.Connection) -> tuple[int, int, int | None]:
    with conn.cursor() as cur:
        cur.execute(
            "select i.id, i.gcd_issue_id, s.id from canonical_issue i "
            "join canonical_series s on s.id = i.canonical_series_id "
            "where i.cv_issue_id = %s",
            (CV_ISSUE,),
        )
        return cur.fetchone()


def read_count(conn: psycopg.Connection, canonical_id: int) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from user_issue_read where canonical_issue_id = %s",
            (canonical_id,),
        )
        return cur.fetchone()[0]


def test_read_mark_survives_refetch_gcd_change_and_orphan(
    conn: psycopg.Connection,
) -> None:
    sync_canonical(conn)
    issue_id, gcd_id, series_id = state(conn)
    assert gcd_id == GCD_SERIES
    with conn.cursor() as cur:
        cur.execute(
            "insert into user_issue_read (canonical_issue_id, read_at) "
            "values (%s, '2026-08-22')",
            (issue_id,),
        )
    conn.commit()

    # 1. A refetch updates the raw CV row. The canonical id and read mark stay.
    with conn.cursor() as cur:
        cur.execute(
            "update cv.issue set issue_name = 'Refetched' where cv_issue_id = %s",
            (CV_ISSUE,),
        )
    conn.commit()
    sync_canonical(conn)
    assert state(conn) == (issue_id, GCD_SERIES, series_id)
    assert read_count(conn, issue_id) == 1

    # 2. A GCD id change updates the link; the canonical id and read mark stay.
    with conn.cursor() as cur:
        cur.execute(
            "update issue_crosswalk set gcd_issue_id = %s where cv_issue_id = %s",
            (GCD_ISSUE, CV_ISSUE),
        )
    conn.commit()
    sync_canonical(conn)
    assert state(conn) == (issue_id, GCD_ISSUE, series_id)
    assert read_count(conn, issue_id) == 1

    # 3. An orphaned crosswalk row clears the GCD link; the read mark stays.
    with conn.cursor() as cur:
        cur.execute(
            "update issue_crosswalk set orphaned_at = now() where cv_issue_id = %s",
            (CV_ISSUE,),
        )
    conn.commit()
    sync_canonical(conn)
    assert state(conn) == (issue_id, None, series_id)
    assert read_count(conn, issue_id) == 1


def test_a_volume_in_the_crosswalk_is_a_volume_with_the_series_row_it_was_paired_for() -> None:
    """D72's invariant, on the live tables: a pair and the page it makes are one act."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    with psycopg.connect(url) as live, live.cursor() as cur:
        cur.execute(
            """
            select vc.cv_volume_id, vc.gcd_series_id, cs.id, cs.gcd_series_id
            from volume_crosswalk vc
            left join canonical_series cs on cs.cv_volume_id = vc.cv_volume_id
            where vc.orphaned_at is null
            order by vc.cv_volume_id
            """
        )
        rows = cur.fetchall()
    assert rows, "no volume is paired at all"
    unpaged = [row[0] for row in rows if row[2] is None]
    assert unpaged == [], f"paired volumes with no canonical series: {unpaged}"
    misnamed = [row[0] for row in rows if row[3] != row[1]]
    assert misnamed == [], f"paired volumes whose series row names another: {misnamed}"


def remove_cv_only_rows(conn: psycopg.Connection) -> None:
    ids = list(CV_ONLY_ISSUES) + [UNLINKED_IN_PAIRED_VOLUME]
    with conn.cursor() as cur:
        cur.execute(
            "delete from user_issue_read where canonical_issue_id in "
            "(select id from canonical_issue where cv_issue_id = any(%s))",
            (ids,),
        )
        cur.execute(
            "delete from canonical_issue where cv_issue_id = any(%s)", (ids,)
        )
        cur.execute("delete from cv.issue where cv_issue_id = any(%s)", (ids,))
    conn.commit()


@pytest.fixture
def cv_only_rows(conn: psycopg.Connection):
    """A fetched-but-unpaired volume, plus one issue of the paired one left unlinked."""
    remove_cv_only_rows(conn)
    with conn.cursor() as cur:
        cur.execute(
            "insert into cv.issue (cv_issue_id, cv_volume_id, issue_number) "
            "values (%s, %s, '1'), (%s, %s, '2'), (%s, %s, '3')",
            (
                CV_ONLY_ISSUES[0],
                CV_ONLY_VOLUME,
                CV_ONLY_ISSUES[1],
                CV_ONLY_VOLUME,
                UNLINKED_IN_PAIRED_VOLUME,
                CV_VOLUME,
            ),
        )
    conn.commit()
    yield conn
    remove_cv_only_rows(conn)


def test_the_backfill_gives_an_unpaired_volumes_issues_their_row_once(
    cv_only_rows: psycopg.Connection,
) -> None:
    """D83's second half: the cv-only rows the refresh route now writes, for volumes fetched before it could."""
    conn = cv_only_rows
    with conn.cursor() as cur:
        cur.execute(
            "select cv_issue_id from canonical_issue where cv_issue_id = any(%s)",
            (list(CV_ONLY_ISSUES) + [UNLINKED_IN_PAIRED_VOLUME],),
        )
        assert cur.fetchall() == [], "the fixture's issues already have canonical rows"

    first = backfill_cv_only_rows(conn, only=(CV_VOLUME, CV_ONLY_VOLUME))
    assert first == {CV_ONLY_VOLUME: 2}

    with conn.cursor() as cur:
        cur.execute(
            "select cv_issue_id, gcd_issue_id, canonical_series_id "
            "from canonical_issue where cv_issue_id = any(%s) "
            "order by cv_issue_id",
            (list(CV_ONLY_ISSUES),),
        )
        rows = cur.fetchall()
        assert [row[0] for row in rows] == list(CV_ONLY_ISSUES)
        assert all(row[1] is None and row[2] is None for row in rows)
        cur.execute(
            "select count(*) from canonical_issue where cv_issue_id = %s",
            (UNLINKED_IN_PAIRED_VOLUME,),
        )
        assert cur.fetchone()[0] == 0, "the backfill touched a paired volume"

    assert backfill_cv_only_rows(conn, only=(CV_VOLUME, CV_ONLY_VOLUME)) == {}


def remove_named_series(conn: psycopg.Connection) -> None:
    volumes = [NAMED_BY_CATALOGUE, ALREADY_NAMED]
    with conn.cursor() as cur:
        cur.execute(
            "delete from canonical_series where cv_volume_id = any(%s)", (volumes,)
        )
        cur.execute(
            "delete from volume_crosswalk where cv_volume_id = any(%s)", (volumes,)
        )
        cur.execute(
            "delete from cv.catalog_volume where cv_volume_id = any(%s)", (volumes,)
        )
    conn.commit()


@pytest.fixture
def named_series(conn: psycopg.Connection):
    """Two paired volumes with no `cv.volume` row: one the catalogue names, one it cannot."""
    remove_named_series(conn)
    with conn.cursor() as cur:
        cur.execute(
            "insert into volume_crosswalk "
            "(cv_volume_id, gcd_series_id, method, confidence) "
            "values (%s, %s, 'manual', 1.0), (%s, %s, 'manual', 1.0)",
            (NAMED_BY_CATALOGUE, GCD_FOR_CATALOGUE, ALREADY_NAMED, GCD_FOR_NAMED),
        )
        cur.execute(
            "insert into cv.catalog_volume (cv_volume_id, name) values (%s, %s)",
            (NAMED_BY_CATALOGUE, CATALOGUE_NAME),
        )
        cur.execute(
            "insert into canonical_series (cv_volume_id, gcd_series_id, name) "
            "values (%s, %s, %s)",
            (ALREADY_NAMED, GCD_FOR_NAMED, KEPT_NAME),
        )
    conn.commit()
    yield conn
    remove_named_series(conn)


def names(conn: psycopg.Connection) -> dict[int, tuple[int, str]]:
    """Every series row's name, by id — the digest the rename rule is judged on."""
    with conn.cursor() as cur:
        cur.execute("select id, cv_volume_id, name from canonical_series order by id")
        return {row[0]: (row[1], row[2]) for row in cur.fetchall()}


def named(conn: psycopg.Connection, cv_volume_id: int) -> str:
    with conn.cursor() as cur:
        cur.execute(
            "select name from canonical_series where cv_volume_id = %s",
            (cv_volume_id,),
        )
        row = cur.fetchone()
    assert row is not None, f"volume {cv_volume_id} has no canonical series row"
    return row[0]


def test_the_projection_names_a_series_from_the_catalogue_and_keeps_a_real_name(
    named_series: psycopg.Connection,
) -> None:
    """D84: the name comes from the catalogue, and only a placeholder is ever renamed."""
    conn = named_series
    sync_canonical(conn)
    assert named(conn, NAMED_BY_CATALOGUE) == CATALOGUE_NAME, (
        "the catalogue has the name, and the projection did not use it"
    )
    assert named(conn, ALREADY_NAMED) == KEPT_NAME, "a real name was overwritten"

    # Put a placeholder back, the way D81's apply left 77,073, and run the pass twice.
    with conn.cursor() as cur:
        cur.execute(
            "update canonical_series set name = 'CV volume ' || cv_volume_id "
            "where cv_volume_id = %s",
            (NAMED_BY_CATALOGUE,),
        )
    conn.commit()
    assert named(conn, NAMED_BY_CATALOGUE) == f"CV volume {NAMED_BY_CATALOGUE}"

    before = names(conn)
    sync_canonical(conn)
    renamed = names(conn)
    assert named(conn, NAMED_BY_CATALOGUE) == CATALOGUE_NAME, (
        "the rename pass did not replace the placeholder"
    )
    # The guard, over the whole column: no name that was not a placeholder moved.
    for series_id, (cv_volume_id, name) in before.items():
        if name in ("", f"CV volume {cv_volume_id}"):
            continue
        assert renamed[series_id][1] == name, (
            f"series {series_id} was renamed from {name!r} to {renamed[series_id][1]!r}"
        )

    # The second run changes 0.
    sync_canonical(conn)
    assert names(conn) == renamed, "the second pass wrote something"


def remove_d117_rows(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "delete from user_issue_read where canonical_issue_id in "
            "(select id from canonical_issue where cv_issue_id = any(%s))",
            (list(D117_ISSUES),),
        )
        cur.execute(
            "delete from edition_issue where canonical_issue_id in "
            "(select id from canonical_issue where cv_issue_id = any(%s))",
            (list(D117_ISSUES),),
        )
        cur.execute(
            "delete from canonical_issue where cv_issue_id = any(%s)",
            (list(D117_ISSUES),),
        )
        cur.execute(
            "delete from issue_crosswalk where cv_issue_id = any(%s)",
            (list(D117_ISSUES),),
        )
        cur.execute(
            "delete from volume_crosswalk where cv_volume_id = %s", (MERGED_VOLUME,)
        )
        cur.execute(
            "delete from canonical_series where cv_volume_id = %s", (MERGED_VOLUME,)
        )
        cur.execute(
            "delete from cv.issue where cv_issue_id = any(%s)", (list(D117_ISSUES),)
        )
        cur.execute(
            "delete from canonical_edition where gcd_issue_id = %s", (MERGE_EDITION,)
        )
    conn.commit()


@pytest.fixture
def paired_volume(conn: psycopg.Connection):
    """The two shapes D117's projection can meet, built from nothing."""
    remove_d117_rows(conn)
    with conn.cursor() as cur:
        cur.execute(
            "insert into cv.issue (cv_issue_id, cv_volume_id, issue_number) "
            "values (%s, %s, '1'), (%s, %s, '2'), (%s, %s, '3')",
            (
                MERGED_ISSUE_OLDER,
                MERGED_VOLUME,
                MERGED_ISSUE_CV_ONLY,
                MERGED_VOLUME,
                FILLED_ISSUE,
                MERGED_VOLUME,
            ),
        )
        cur.execute(
            "insert into canonical_issue (cv_issue_id, gcd_issue_id) "
            "values (%s, %s)",
            (MERGED_ISSUE_OLDER, GCD_MERGED_ISSUE),
        )
        cur.execute(
            "insert into canonical_issue (cv_issue_id) values (%s), (%s)",
            (MERGED_ISSUE_CV_ONLY, FILLED_ISSUE),
        )
        cur.execute(
            "insert into canonical_edition (gcd_issue_id, name, is_collection) "
            "values (%s, 'Synthetic Component', false)",
            (MERGE_EDITION,),
        )
        cur.execute(
            "insert into edition_issue (canonical_edition_id, canonical_issue_id) "
            "select ce.id, ci.id from canonical_edition ce, canonical_issue ci "
            "where ce.gcd_issue_id = %s and ci.cv_issue_id = %s",
            (MERGE_EDITION, MERGED_ISSUE_CV_ONLY),
        )
        cur.execute(
            """
            insert into user_issue_read (canonical_issue_id, read_at)
            select ci.id, %s::date from canonical_issue ci where ci.cv_issue_id = %s
            union all
            select ci.id, %s::date from canonical_issue ci where ci.cv_issue_id = %s
            union all
            select ci.id, %s::date from canonical_issue ci where ci.cv_issue_id = %s
            """,
            (
                MERGED_READS[MERGED_ISSUE_OLDER],
                MERGED_ISSUE_OLDER,
                MERGED_READS[MERGED_ISSUE_CV_ONLY],
                MERGED_ISSUE_CV_ONLY,
                MERGED_READS[FILLED_ISSUE],
                FILLED_ISSUE,
            ),
        )
        cur.execute(
            "insert into volume_crosswalk "
            "(cv_volume_id, gcd_series_id, method, confidence) "
            "values (%s, %s, 'manual', 1.0)",
            (MERGED_VOLUME, GCD_MERGED_SERIES),
        )
        cur.execute(
            "insert into issue_crosswalk "
            "(cv_issue_id, gcd_issue_id, method, confidence) "
            "values (%s, %s, 'manual', 1.0), (%s, %s, 'manual', 1.0), "
            "(%s, %s, 'manual', 1.0)",
            (
                MERGED_ISSUE_OLDER,
                GCD_MERGED_ISSUE,
                MERGED_ISSUE_CV_ONLY,
                GCD_MERGED_ISSUE,
                FILLED_ISSUE,
                GCD_FILLED_ISSUE,
            ),
        )
    conn.commit()
    yield conn
    remove_d117_rows(conn)
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from canonical_issue where cv_issue_id = any(%s)",
            (list(D117_ISSUES),),
        )
        assert cur.fetchone()[0] == 0, "the fixture left canonical rows behind"
        cur.execute(
            "select count(*) from user_issue_read where canonical_issue_id in ("
            "  select id from canonical_issue where cv_issue_id = any(%s))",
            (list(D117_ISSUES),),
        )
        assert cur.fetchone()[0] == 0, "the fixture left read marks behind"


def ids_of(conn: psycopg.Connection, cv_issue_id: int) -> list[int]:
    """Every canonical row this ComicVine issue has right now."""
    with conn.cursor() as cur:
        cur.execute(
            "select id from canonical_issue where cv_issue_id = %s", (cv_issue_id,)
        )
        return [row[0] for row in cur.fetchall()]


def canonical_row(conn: psycopg.Connection, cv_issue_id: int) -> tuple[int, int | None, int]:
    with conn.cursor() as cur:
        cur.execute(
            "select id, gcd_issue_id, canonical_series_id from canonical_issue "
            "where cv_issue_id = %s",
            (cv_issue_id,),
        )
        return cur.fetchone()


def test_a_cv_only_row_keeps_its_id_and_gains_the_identity_it_was_matched_to(
    paired_volume: psycopg.Connection,
) -> None:
    """D117's first half: filling a cv-only row in place, which is the ordinary case."""
    conn = paired_volume
    before, gcd_before, series_before = canonical_row(conn, FILLED_ISSUE)
    assert gcd_before is None and series_before is None

    report = sync_canonical(conn)

    after, gcd_after, series_after = canonical_row(conn, FILLED_ISSUE)
    assert after == before, "the cv-only row was replaced instead of filled"
    assert gcd_after == GCD_FILLED_ISSUE
    assert series_after is not None, "the filled row still has no series"
    assert read_count(conn, before) == 1, "the fill lost the read mark"
    assert report["cv_only_folded"] >= 1, "nothing was folded at all"


def test_a_folded_cv_only_row_leaves_its_read_and_its_books_with_the_older_row(
    paired_volume: psycopg.Connection,
) -> None:
    """D117's second half: the duplicate goes, and what pointed at it moves first."""
    conn = paired_volume
    older, _, _ = canonical_row(conn, MERGED_ISSUE_OLDER)
    duplicate, gcd_before, _ = canonical_row(conn, MERGED_ISSUE_CV_ONLY)
    assert gcd_before is None
    with conn.cursor() as cur:
        # The survivor has no read of its own, so the merge has one to carry.
        cur.execute(
            "delete from user_issue_read where canonical_issue_id = %s", (older,)
        )
    conn.commit()
    assert read_count(conn, older) == 0
    assert read_count(conn, duplicate) == 1

    report = sync_canonical(conn)

    assert ids_of(conn, MERGED_ISSUE_CV_ONLY) == [], "the duplicate survived the fold"
    kept, kept_gcd, kept_series = canonical_row(conn, MERGED_ISSUE_OLDER)
    assert (kept, kept_gcd) == (older, GCD_MERGED_ISSUE), "the survivor changed"
    assert kept_series is not None
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from canonical_issue where gcd_issue_id = %s",
            (GCD_MERGED_ISSUE,),
        )
        assert cur.fetchone()[0] == 1, "two rows still carry one GCD issue"
        cur.execute(
            "select canonical_issue_id from edition_issue "
            "where canonical_edition_id = ("
            "  select id from canonical_edition where gcd_issue_id = %s)",
            (MERGE_EDITION,),
        )
        links = [row[0] for row in cur.fetchall()]
    assert links == [older], f"the edition link did not follow the merge: {links}"
    with conn.cursor() as cur:
        cur.execute(
            "select read_at from user_issue_read where canonical_issue_id = %s",
            (older,),
        )
        row = cur.fetchone()
    assert row is not None, "the duplicate's read mark was not carried across"
    assert str(row[0]) == MERGED_READS[MERGED_ISSUE_CV_ONLY]
    assert report["cv_only_folded"] >= 1
    assert report["reads_moved"] >= 1

    # A second pass over the same tables folds nothing: the state is already one row per
    # identity, which is what makes this safe to run on every projection.
    again = sync_canonical(conn)
    assert again["cv_only_folded"] == 0, "the fold is not idempotent"


def edition_id_for(conn: psycopg.Connection, gcd_edition: int) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "select id from canonical_edition where gcd_issue_id = %s", (gcd_edition,)
        )
        return cur.fetchone()[0]


def test_a_moved_read_keeps_the_edition_the_reader_said_he_read_it_in(
    paired_volume: psycopg.Connection,
) -> None:
    """D136: the fold carries the whole mark, not just its date."""
    conn = paired_volume
    older, _, _ = canonical_row(conn, MERGED_ISSUE_OLDER)
    duplicate, _, _ = canonical_row(conn, MERGED_ISSUE_CV_ONLY)
    edition = edition_id_for(conn, MERGE_EDITION)
    with conn.cursor() as cur:
        # The survivor has no mark of its own, so the merge has one to carry across.
        cur.execute("delete from user_issue_read where canonical_issue_id = %s", (older,))
        cur.execute(
            "update user_issue_read set read_via_edition_id = %s, "
            "read_via_kind = 'edition' where canonical_issue_id = %s",
            (edition, duplicate),
        )
    conn.commit()

    sync_canonical(conn)

    kept, _, _ = canonical_row(conn, MERGED_ISSUE_OLDER)
    assert kept == older, "the survivor changed"
    assert ids_of(conn, MERGED_ISSUE_CV_ONLY) == [], "the duplicate survived the fold"
    with conn.cursor() as cur:
        cur.execute(
            "select read_at, read_via_edition_id, read_via_kind "
            "from user_issue_read where canonical_issue_id = %s",
            (older,),
        )
        row = cur.fetchone()
    assert row is not None, "the duplicate's read mark was not carried across"
    assert str(row[0]) == MERGED_READS[MERGED_ISSUE_CV_ONLY]
    assert row[1] == edition, "the fold dropped the read-via edition"
    assert row[2] == "edition", "the fold dropped the read-via kind"


def test_a_survivor_that_already_has_a_mark_keeps_its_own(
    paired_volume: psycopg.Connection,
) -> None:
    """The other half of D136: the fold never overwrites a statement the reader made."""
    conn = paired_volume
    older, _, _ = canonical_row(conn, MERGED_ISSUE_OLDER)
    duplicate, _, _ = canonical_row(conn, MERGED_ISSUE_CV_ONLY)
    edition = edition_id_for(conn, MERGE_EDITION)
    with conn.cursor() as cur:
        cur.execute(
            "update user_issue_read set read_via_edition_id = %s, "
            "read_via_kind = 'edition' where canonical_issue_id = %s",
            (edition, duplicate),
        )
    conn.commit()
    assert read_count(conn, older) == 1

    sync_canonical(conn)

    with conn.cursor() as cur:
        cur.execute(
            "select read_at, read_via_edition_id from user_issue_read "
            "where canonical_issue_id = %s",
            (older,),
        )
        row = cur.fetchone()
    assert row is not None
    assert str(row[0]) == MERGED_READS[MERGED_ISSUE_OLDER], (
        "the fold overwrote the survivor's own date"
    )
    assert row[1] is None, "the fold wrote the duplicate's override onto the survivor"


def test_the_fold_only_ever_touches_a_row_the_projection_filled(
    conn: psycopg.Connection,
) -> None:
    """Nothing is folded unless the projection just gave a cv-only row its identity."""
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from ("
            "  select gcd_issue_id from canonical_issue"
            "  where gcd_issue_id is not null"
            "  group by gcd_issue_id having count(*) > 1) shared"
        )
        duplicates = cur.fetchone()[0]
        cur.execute("select count(*) from canonical_issue")
        before = cur.fetchone()[0]

    with conn.transaction(), conn.cursor() as cur:
        cur.execute("drop table if exists _canonical_cv_only")
        cur.execute(
            "create temporary table _canonical_cv_only on commit drop as "
            "select id from canonical_issue where gcd_issue_id is null"
        )
        folded = fold_cv_only_duplicates(cur)

    assert folded["duplicates"] == duplicates, (
        "the fold found a different number of duplicates than the table holds"
    )
    with conn.cursor() as cur:
        cur.execute("select count(*) from canonical_issue")
        assert cur.fetchone()[0] == before, "a fold with no projection deleted a row"
