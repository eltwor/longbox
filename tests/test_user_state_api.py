from __future__ import annotations

import os

import psycopg
import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient
from longbox.api.app import app

ROOT = os.path.dirname(os.path.dirname(__file__))
load_dotenv(os.path.join(ROOT, ".env"))

CV_SERIES = 991001
CV_ISSUE = 9910001
CV_CREATOR = 99101


def cleanup(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "select id from canonical_issue where cv_issue_id = %s", (CV_ISSUE,)
        )
        issue_rows = cur.fetchall()
        cur.execute(
            "select id from canonical_series where cv_volume_id = %s", (CV_SERIES,)
        )
        series_rows = cur.fetchall()
        cur.execute(
            "select id from canonical_creator where cv_creator_id = %s", (CV_CREATOR,)
        )
        creator_rows = cur.fetchall()
        for (issue_id,) in issue_rows:
            cur.execute(
                "delete from user_issue_read where canonical_issue_id = %s",
                (issue_id,),
            )
        for (series_id,) in series_rows:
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
        for (creator_id,) in creator_rows:
            cur.execute(
                "delete from user_creator_favourite where canonical_creator_id = %s",
                (creator_id,),
            )
        if issue_rows:
            cur.execute(
                "delete from canonical_issue where cv_issue_id = %s", (CV_ISSUE,)
            )
        if series_rows:
            cur.execute(
                "delete from canonical_series where cv_volume_id = %s", (CV_SERIES,)
            )
        if creator_rows:
            cur.execute(
                "delete from canonical_creator where cv_creator_id = %s", (CV_CREATOR,)
            )
    conn.commit()


@pytest.fixture
def state():
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    with psycopg.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute("select to_regclass('user_issue_read')")
            if cur.fetchone()[0] is None:
                pytest.skip("user state tables are not migrated")
        cleanup(conn)
        with conn.cursor() as cur:
            cur.execute(
                "insert into canonical_series (cv_volume_id) values (%s) returning id",
                (CV_SERIES,),
            )
            series_id = cur.fetchone()[0]
            cur.execute(
                "insert into canonical_issue (cv_issue_id, canonical_series_id) "
                "values (%s, %s) returning id",
                (CV_ISSUE, series_id),
            )
            issue_id = cur.fetchone()[0]
            cur.execute(
                "insert into canonical_creator (cv_creator_id) values (%s) returning id",
                (CV_CREATOR,),
            )
            creator_id = cur.fetchone()[0]
        conn.commit()
        try:
            with TestClient(app) as client:
                yield client, series_id, issue_id, creator_id
        finally:
            cleanup(conn)


def test_read_round_trip_and_idempotent_date(state) -> None:
    client, _, issue_id, _ = state
    path = f"/issues/{issue_id}/read"

    # C2 added the explicit "read via" override to the same payload: null means
    # "work the group out from the month", which is what every read mark had
    # before it existed.
    # C2 added the explicit "read via" override to the same payload. A read mark
    # with no override says so: null id, and the default kind it would be stored
    # in. No row at all carries neither.
    via = {"read_via_edition_id": None, "read_via_kind": "edition"}
    no_row = {"read_via_edition_id": None, "read_via_kind": None}
    assert client.get(path).json() == {
        "canonical_issue_id": issue_id,
        "read": False,
        "read_at": None,
        **no_row,
    }
    assert client.put(path, json={"read_at": "2026-08-22"}).json() == {
        "canonical_issue_id": issue_id,
        "read": True,
        "read_at": "2026-08-22",
        **via,
    }
    assert client.put(path, json={"read_at": "2026-09-01"}).json() == {
        "canonical_issue_id": issue_id,
        "read": True,
        "read_at": "2026-08-22",
        **via,
    }
    assert client.delete(path).json() == {
        "canonical_issue_id": issue_id,
        "read": False,
        "read_at": None,
        **no_row,
    }
    assert client.delete(path).json() == {
        "canonical_issue_id": issue_id,
        "read": False,
        "read_at": None,
        **no_row,
    }


def test_series_reading_flag(state) -> None:
    client, series_id, _, _ = state
    path = f"/series/{series_id}/reading"

    assert client.get(path).json() == {
        "canonical_series_id": series_id,
        "reading": False,
    }
    assert client.put(path).json() == {
        "canonical_series_id": series_id,
        "reading": True,
    }
    assert client.put(path).json() == {
        "canonical_series_id": series_id,
        "reading": True,
    }
    assert client.delete(path).json() == {
        "canonical_series_id": series_id,
        "reading": False,
    }


def test_series_favourite(state) -> None:
    client, series_id, _, _ = state
    path = f"/series/{series_id}/favourite"

    assert client.get(path).json() == {
        "canonical_series_id": series_id,
        "favourite": False,
    }
    assert client.put(path).json() == {
        "canonical_series_id": series_id,
        "favourite": True,
    }
    assert client.delete(path).json() == {
        "canonical_series_id": series_id,
        "favourite": False,
    }


def test_creator_favourite(state) -> None:
    client, _, _, creator_id = state
    path = f"/creators/{creator_id}/favourite"

    assert client.get(path).json() == {
        "canonical_creator_id": creator_id,
        "favourite": False,
    }
    assert client.put(path).json() == {
        "canonical_creator_id": creator_id,
        "favourite": True,
    }
    assert client.delete(path).json() == {
        "canonical_creator_id": creator_id,
        "favourite": False,
    }


def test_tags_round_trip_is_sorted_and_deduplicated(state) -> None:
    client, series_id, _, _ = state
    path = f"/series/{series_id}/tags"

    assert client.get(path).json() == {
        "canonical_series_id": series_id,
        "tags": [],
    }
    response = client.put(
        path,
        json={"tags": ["post_crisis", " new52 ", "", "post_crisis", "event"]},
    )
    assert response.json() == {
        "canonical_series_id": series_id,
        "tags": ["event", "new52", "post_crisis"],
    }
    assert client.put(
        path, json={"tags": ["post_crisis", "new52", "event"]}
    ).json() == {
        "canonical_series_id": series_id,
        "tags": ["event", "new52", "post_crisis"],
    }
    assert client.delete(path).json() == {
        "canonical_series_id": series_id,
        "tags": [],
    }


def test_unknown_canonical_ids_are_404(state) -> None:
    client, _, _, _ = state
    assert client.get("/issues/999999999/read").status_code == 404
    assert client.put("/series/999999999/reading").status_code == 404
    assert client.get("/creators/999999999/favourite").status_code == 404
    assert client.get("/series/999999999/tags").status_code == 404
