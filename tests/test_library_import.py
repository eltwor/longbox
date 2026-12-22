from __future__ import annotations

import json
import os

import psycopg
import pytest
from dotenv import load_dotenv
from longbox.library_import import import_library

ROOT = os.path.dirname(os.path.dirname(__file__))
load_dotenv(os.path.join(ROOT, ".env"))

VOLUMES = [991011, 991012, 991013, 991014, 991015]
ISSUE = 9910011
CREATOR = 99121

SNAPSHOT = {
    "volumes": {
        "991011": {"tags": ["post_crisis", " new52 "], "reading": True},
        "991012": {"tags": ["event"], "reading": True, "ignored": True},
        "991013": {
            "tags": ["main_run"],
            "ongoing": True,
            "nextRelease": {"issue": "12"},
        },
        "991014": {},
    },
    "issues": {"9910011": {"readAt": "2026-08-22"}},
    "favourites": {"volumes": [991011, 991015], "creators": [99121]},
}


def cleanup(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute("select id from canonical_issue where cv_issue_id = %s", (ISSUE,))
        for (issue_id,) in cur.fetchall():
            cur.execute(
                "delete from user_issue_read where canonical_issue_id = %s", (issue_id,)
            )
            cur.execute("delete from canonical_issue where id = %s", (issue_id,))
        cur.execute(
            "select id from canonical_series where cv_volume_id = any(%s)", (VOLUMES,)
        )
        for (series_id,) in cur.fetchall():
            cur.execute(
                "delete from user_series_reading where canonical_series_id = %s",
                (series_id,),
            )
            cur.execute(
                "delete from user_series_favourite where canonical_series_id = %s",
                (series_id,),
            )
            cur.execute(
                "delete from user_series_tag where canonical_series_id = %s",
                (series_id,),
            )
            cur.execute("delete from canonical_series where id = %s", (series_id,))
        cur.execute(
            "select id from canonical_creator where cv_creator_id = %s", (CREATOR,)
        )
        for (creator_id,) in cur.fetchall():
            cur.execute(
                "delete from user_creator_favourite where canonical_creator_id = %s",
                (creator_id,),
            )
            cur.execute("delete from canonical_creator where id = %s", (creator_id,))
    conn.commit()


@pytest.fixture
def conn(tmp_path):
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    snapshot = tmp_path / "library.json"
    snapshot.write_text(json.dumps(SNAPSHOT), encoding="utf-8")
    with psycopg.connect(url) as connection:
        with connection.cursor() as cur:
            cur.execute("select to_regclass('user_series_tag')")
            if cur.fetchone()[0] is None:
                pytest.skip("user state tables are not migrated")
        cleanup(connection)
        try:
            yield connection, snapshot
        finally:
            cleanup(connection)


def test_import_is_idempotent_and_skips_out_of_scope_fields(conn) -> None:
    connection, snapshot = conn
    first = import_library(connection, snapshot)
    assert first.read_marks == 1
    assert first.read_issues_created == 1
    assert first.series_created == 3
    assert first.reading == 1
    assert first.tags == 3
    assert first.favourite_series == 2
    assert first.favourite_creators == 1
    assert first.ignored_volumes_skipped == 1
    assert first.ongoing_flags_skipped == 1
    assert first.next_release_skipped == 1

    second = import_library(connection, snapshot)
    assert second.read_marks == 0
    assert second.read_issues_created == 0
    assert second.series_created == 0
    assert second.reading == 0
    assert second.tags == 0
    assert second.favourite_series == 0
    assert second.favourite_creators == 0

    with connection.cursor() as cur:
        cur.execute(
            "select read_at from user_issue_read r join canonical_issue i "
            "on i.id = r.canonical_issue_id where i.cv_issue_id = %s",
            (ISSUE,),
        )
        assert cur.fetchone()[0].isoformat() == "2026-08-22"
        cur.execute("select count(*) from canonical_series where cv_volume_id = 991012")
        assert cur.fetchone()[0] == 0
        cur.execute(
            "select array_agg(tag order by tag) from user_series_tag t "
            "join canonical_series s on s.id = t.canonical_series_id "
            "where s.cv_volume_id = 991011"
        )
        assert cur.fetchone()[0] == ["new52", "post_crisis"]
        cur.execute(
            "select count(*) from user_series_tag t join canonical_series s "
            "on s.id = t.canonical_series_id where s.cv_volume_id = 991013"
        )
        assert cur.fetchone()[0] == 1

#: D200: a paired volume of this file's own, and the issue the import creates a row
#: for. Synthetic and far from any real row, because the pin deletes what it names.
D200_VOLUME = 991016
D200_ISSUE = 9910016


def test_d200_an_imported_read_joins_its_volume_series(conn) -> None:
    """D200: the import's row is born with its series too."""
    connection, snapshot = conn
    with connection.cursor() as cur:
        cur.execute(
            "insert into canonical_series (cv_volume_id, name) values (%s, %s) "
            "returning id",
            (D200_VOLUME, "Synthetic D200 import"),
        )
        series_id = int(cur.fetchone()[0])
        cur.execute(
            "insert into cv.issue (cv_issue_id, cv_volume_id, issue_number) "
            "values (%s, %s, '1')",
            (D200_ISSUE, D200_VOLUME),
        )
    connection.commit()
    try:
        own = snapshot.parent / "d200-library.json"
        own.write_text(
            json.dumps({"issues": {str(D200_ISSUE): {"readAt": "2026-08-22"}}}),
            encoding="utf-8",
        )
        report = import_library(connection, own)
        assert report.read_issues_created == 1, report

        with connection.cursor() as cur:
            cur.execute(
                "select canonical_series_id from canonical_issue where cv_issue_id = %s",
                (D200_ISSUE,),
            )
            row = cur.fetchone()
        assert row is not None, "the import created no canonical row"
        assert row[0] == series_id, "the imported row was born without its series"
        # The series-less case stays that way: an unpaired volume has no series to join.
        with connection.cursor() as cur:
            cur.execute(
                "insert into canonical_issue (cv_issue_id) values (%s) returning id",
                (D200_ISSUE + 100,),
            )
            stray = int(cur.fetchone()[0])
        with connection.cursor() as cur:
            cur.execute(
                "select canonical_series_id from canonical_issue where id = %s",
                (stray,),
            )
            assert cur.fetchone()[0] is None
    finally:
        with connection.cursor() as cur:
            cur.execute(
                "delete from user_issue_read where canonical_issue_id in "
                "(select id from canonical_issue where cv_issue_id = any(%s))",
                ([D200_ISSUE, D200_ISSUE + 100],),
            )
            cur.execute(
                "delete from canonical_issue where cv_issue_id = any(%s)",
                ([D200_ISSUE, D200_ISSUE + 100],),
            )
            cur.execute("delete from cv.issue where cv_volume_id = %s", (D200_VOLUME,))
            cur.execute(
                "delete from canonical_series where cv_volume_id = %s", (D200_VOLUME,)
            )
        connection.commit()

