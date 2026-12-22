from __future__ import annotations

import os

import psycopg
import pytest
from longbox.comicvine.client import ComicVineClient, RecordedTransport, RecordingBudget
from longbox.comicvine.fetch import OwnedFetch, fetch_series, planned_calls


TEST_VOLUME = 990001
GCD_SERIES = 224468  # Batman (2025): issue 2 exists, issue 9999 does not
KNOWN_CV_ISSUE = 9900001
MISSING_CV_ISSUE = 9900002


def page() -> dict:
    return {
        "status_code": 1,
        "error": "OK",
        "limit": 100,
        "offset": 0,
        "number_of_page_results": 2,
        "number_of_total_results": 2,
        "results": [
            {
                "id": KNOWN_CV_ISSUE,
                "issue_number": "2",
                "cover_date": "2025-12-01",
                "store_date": "2025-10-01",
                "name": "Synthetic known issue",
                "image": {"super_url": "https://example.test/known.jpg"},
            },
            {
                "id": MISSING_CV_ISSUE,
                "issue_number": "9999",
                "cover_date": "2026-01-01",
                "store_date": None,
                "name": "Synthetic gap",
                "image": {"super_url": "https://example.test/img_broken.png"},
            },
        ],
    }


def client() -> ComicVineClient:
    return ComicVineClient(
        "recorded",
        transport=RecordedTransport([page()]),
        budget=RecordingBudget(),
    )


def cleanup(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "delete from notification_event where cv_volume_id = %s", (TEST_VOLUME,)
        )
        cur.execute("delete from cv.issue where cv_volume_id = %s", (TEST_VOLUME,))
        cur.execute(
            "delete from cv.issue_status where cv_volume_id = %s", (TEST_VOLUME,)
        )
    conn.commit()


@pytest.fixture
def conn():
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    with psycopg.connect(url) as connection:
        with connection.cursor() as cur:
            cur.execute("select to_regclass('cv.issue')")
            if cur.fetchone()[0] is None:
                pytest.skip("cv schema is not migrated")
        cleanup(connection)
        yield connection
        cleanup(connection)


def test_second_run_inserts_zero_rows(conn: psycopg.Connection) -> None:
    first = fetch_series(conn, client(), TEST_VOLUME, GCD_SERIES)
    assert first.fetched == 2
    assert first.new_issues == 2
    assert first.new_statuses == 2
    assert first.in_gcd == 1
    assert first.missing == 1
    assert first.in_gcd_examples == [(KNOWN_CV_ISSUE, "2", 2773333)]
    assert first.covers == 1
    assert first.cover_sentinels == 1
    assert first.titles == 2

    second = fetch_series(conn, client(), TEST_VOLUME, GCD_SERIES)
    assert second.fetched == 2
    assert second.new_issues == 0
    assert second.new_statuses == 0
    assert second.in_gcd == 1
    assert second.missing == 1

    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from cv.issue where cv_volume_id = %s", (TEST_VOLUME,)
        )
        assert cur.fetchone()[0] == 2
        cur.execute(
            "select count(*) from cv.issue_status where cv_volume_id = %s",
            (TEST_VOLUME,),
        )
        assert cur.fetchone()[0] == 2
        cur.execute(
            "select state from cv.issue_status where cv_issue_id = %s",
            (MISSING_CV_ISSUE,),
        )
        assert cur.fetchone()[0] == "missing"
        cur.execute(
            "select cover_url from cv.issue where cv_issue_id = %s",
            (KNOWN_CV_ISSUE,),
        )
        assert cur.fetchone()[0] == "https://example.test/known.jpg"
        cur.execute(
            "select cover_url from cv.issue where cv_issue_id = %s",
            (MISSING_CV_ISSUE,),
        )
        assert cur.fetchone()[0] is None


def test_planned_calls_counts_one_call_per_page() -> None:
    plan = [
        OwnedFetch(1, 10, 716),
        OwnedFetch(2, 11, 100),
        OwnedFetch(3, 12, 101),
        OwnedFetch(4, 13, 0),
    ]
    assert planned_calls(plan, page_size=100) == 8 + 1 + 2 + 1
