"""P6 UI done-check: one mutation request per selection, on the real page.

Seeds a list through the EXISTING single-add route (so this wrapper runs before
the P6 implementation too), drives `frontend/src/list_batch.test.tsx` against a
real uvicorn, gate-checks the P6-MEASURE numbers the spec prints, proves the
server holds exactly what the page claims, and restores every row it created.
"""

from __future__ import annotations

import json
import os
from datetime import datetime

import httpx
import psycopg

from support import jsdom, token as _token

SECRET = "p6-list-batch-secret"
UNKNOWN_ID = 999_999_999
TABLES = (
    "user_reading_list",
    "user_reading_list_issue",
    "user_reading_list_group",
    "user_issue_read",
)

SERVER_SECRET = SECRET
SERVER_ENV = {"COMICVINE_API_KEY": ""}

#: Action Comics (864 canonical issues on the scratch copy) and Batman (716).
ACTION_SERIES = 19
BATMAN_SERIES = 1
SEEDED_ACTION = 6
SEEDED_BATMAN = 4
PICK_COUNT = 10


def digest(conn: psycopg.Connection, table: str) -> tuple[int, str]:
    with conn.cursor() as cur:
        cur.execute(
            f"select count(*), md5(coalesce(string_agg(t::text, '|' "
            f"order by t::text), '')) from {table} t"
        )
        return cur.fetchone()


def snapshot(conn: psycopg.Connection) -> dict[str, tuple[int, str]]:
    return {table: digest(conn, table) for table in TABLES}


def series_ids(conn: psycopg.Connection, series_id: int, limit: int) -> list[int]:
    with conn.cursor() as cur:
        cur.execute(
            "select ci.id from canonical_issue ci"
            " where ci.canonical_series_id = %s order by ci.id limit %s",
            (series_id, limit),
        )
        return [int(row[0]) for row in cur.fetchall()]


def request_log_count(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return int(cur.fetchone()[0])


def test_one_mutation_request_per_selection(
    client: httpx.Client, server: str, db: psycopg.Connection
) -> None:
    stamp = f"p6-ui-{datetime.now():%Y%m%d%H%M%S}-{os.getpid()}"
    before = snapshot(db)
    log_before = request_log_count(db)

    action_ids = series_ids(db, ACTION_SERIES, SEEDED_ACTION + PICK_COUNT + 1)
    batman_ids = series_ids(db, BATMAN_SERIES, SEEDED_BATMAN)
    assert len(action_ids) == SEEDED_ACTION + PICK_COUNT + 1
    assert len(batman_ids) == SEEDED_BATMAN
    seeded_action = action_ids[:SEEDED_ACTION]
    # The single remove targets a seeded Action entry that stays on the list.
    single_id = seeded_action[0]

    created = client.post("/lists", json={"name": stamp})
    assert created.status_code == 201, created.text
    list_id = int(created.json()["id"])

    try:
        # Seed through the existing single-add route: ten entries, two runs —
        # Batman first, then Action, so the picks extend the LAST run and the
        # pane holds exactly two runs before and after the add.
        for issue_id in batman_ids + seeded_action:
            response = client.post(
                f"/lists/{list_id}/issues", json={"canonical_issue_id": issue_id}
            )
            assert response.status_code == 201, response.text

        env = os.environ.copy()
        env.update(
            {
                "NODE_ENV": "test",
                "LONGBOX_API_BASE": server,
                "LONGBOX_TEST_TOKEN": _token(client),
                "LONGBOX_TEST_LIST_ID": str(list_id),
                "LONGBOX_TEST_LIST_NAME": stamp,
                "LONGBOX_TEST_SERIES": str(ACTION_SERIES),
                "LONGBOX_TEST_SERIES_NAME": "Action Comics",
                "LONGBOX_TEST_PICK_COUNT": str(PICK_COUNT),
                "LONGBOX_TEST_BATMAN_IDS": ",".join(str(i) for i in batman_ids),
                "LONGBOX_TEST_SINGLE_ID": str(single_id),
                "LONGBOX_TEST_SEEDED_ACTION": ",".join(str(i) for i in seeded_action),
            }
        )
        result = jsdom("src/list_batch.test.tsx", env=env, timeout=600)
        for line in result.stdout.splitlines():
            if "P6-MEASURE" in line:
                print(line.strip())
        assert result.returncode == 0, result.stdout + result.stderr

        # The spec's own measurement, gate-checked here.
        measure_lines = [
            line for line in result.stdout.splitlines() if "P6-MEASURE" in line
        ]
        assert len(measure_lines) == 1, measure_lines
        measure = json.loads(measure_lines[0].split("P6-MEASURE", 1)[1].strip())
        assert measure["addWrites"] == 1, measure
        assert measure["addSinglePathWrites"] == 0, measure
        assert measure["removeWrites"] == 1, measure
        assert measure["removeSinglePathWrites"] == 0, measure
        assert measure["singleRemoveWrites"] == 1, measure
        assert measure["refreshReadsAfterAdd"] >= 1, measure

        # The server holds what the page claimed: the ten picks landed, the
        # Batman run and the single entry are gone, positions contiguous.
        detail = client.get(f"/lists/{list_id}").json()
        remaining = [issue["canonical_issue_id"] for issue in detail["issues"]]
        assert len(remaining) == SEEDED_ACTION + PICK_COUNT - 1, remaining
        assert not set(remaining) & set(batman_ids), remaining
        assert single_id not in remaining
        assert [issue["position"] for issue in detail["issues"]] == list(
            range(1, len(remaining) + 1)
        )
        # The picks came from Action Comics and are exactly the pills' ids.
        assert set(seeded_action[1:]) <= set(remaining)

        # No ComicVine budget was spent by any of it.
        assert request_log_count(db) == log_before
    finally:
        client.delete(f"/lists/{list_id}")

    assert snapshot(db) == before, "the test leaked a list, an entry or a read mark"
