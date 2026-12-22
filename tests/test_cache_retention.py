"""P5 done-check: a covered write keeps the bodies it did not change.

The spec (frontend/src/cache_retention.test.tsx) drives real client writes
against a real uvicorn — notification read/dismiss, and ordinary reading-list
edits (create, rename, delete, add, remove, reorder, group) — and asserts what
the store keeps, what it forgets, and what a raced read delivers. This module
supplies the rows the spec writes, names every one of them for the restore
(D42), and gate-checks the P5-MEASURE numbers the spec prints.
"""

from __future__ import annotations

import json
import os
import subprocess
import uuid

import httpx
import psycopg

from tests.user_state import restoring

from support import jsdom, printed, token as _token

SECRET = "p5-cache-retention-secret"

#: The tables this block's writes touch, named for the restore.
TABLES = (
    "user_reading_list",
    "user_reading_list_issue",
    "user_reading_list_group",
    "notification_event",
)

SERVER_SECRET = SECRET
SERVER_ENV = {"COMICVINE_API_KEY": None}


def request_log_mark(db: psycopg.Connection) -> tuple[int, int]:
    with db.cursor() as cur:
        cur.execute("select count(*), coalesce(max(id), 0) from cv.request_log")
        count, newest = cur.fetchone()
    return int(count), int(newest)


def run_vitest(
    client: httpx.Client, files: list[str], extra: dict[str, str] | None = None
) -> "subprocess.CompletedProcess[str]":
    """Run the spec and answer its result unasserted, so a failing run still
    reaches the row collection below: a spec that dies mid-write must not leave
    its rows behind (D42)."""
    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
        }
    )
    env.update(extra or {})
    return jsdom(*files, env=env, timeout=900)


def test_covered_writes_keep_unrelated_bodies(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    tag = f"p5-{uuid.uuid4().hex[:8]}"
    # Three shelf issues the spec adds, removes and reorders inside its own lists.
    library = client.get("/library", timeout=120.0).json()
    issues = [int(issue["canonical_issue_id"]) for issue in library.get("issues", [])]
    assert len(issues) >= 3, "the Library draws fewer than three issues"
    issue_a, issue_b, issue_c = issues[0], issues[1], issues[2]

    before = request_log_mark(db)
    with restoring(db, TABLES) as touched:
        # One notification event to read and dismiss, named before the run. The
        # volume id is synthetic: the table carries no foreign key by design.
        volume_id = 980_000_000 + uuid.uuid4().int % 1_000_000
        newest_id = volume_id + 1
        with db.cursor() as cur:
            cur.execute(
                "insert into notification_event "
                "(kind, cv_volume_id, canonical_series_id, newest_cv_issue_id, payload) "
                "values (%s, %s, %s, %s, %s::jsonb) returning id",
                (
                    "new_issues",
                    volume_id,
                    None,
                    newest_id,
                    json.dumps(
                        {
                            "cv_volume_id": volume_id,
                            "volume_name": f"P5 {tag}",
                            "canonical_series_id": None,
                            "new_issues": [
                                {"cv_issue_id": newest_id, "issue_number": "1"}
                            ],
                        }
                    ),
                ),
            )
            event_id = int(cur.fetchone()[0])
        touched.add("notification_event", event_id)
        db.commit()

        result = run_vitest(
            client,
            ["src/cache_retention.test.tsx"],
            {
                "LONGBOX_TEST_SECRET": SECRET,
                "LONGBOX_TEST_TAG": tag,
                "LONGBOX_TEST_EVENT_ID": str(event_id),
                "LONGBOX_TEST_ISSUE_A": str(issue_a),
                "LONGBOX_TEST_ISSUE_B": str(issue_b),
                "LONGBOX_TEST_ISSUE_C": str(issue_c),
            },
        )

        # Name every row the spec printed, so the restore puts back exactly
        # those — even when the run failed, which is when the collection
        # matters most. The tag sweep is the backstop for a print a crash lost;
        # deleting a list cascades to its entries and groups.
        for line in printed(result, "P5-TOUCHED"):
            for entry in json.loads(line.split("P5-TOUCHED", 1)[1].strip()):
                touched.add(entry[0], *entry[1:])
        with db.cursor() as cur:
            cur.execute(
                "select id from user_reading_list where name like %s", (f"%{tag}%",)
            )
            for (list_id,) in cur.fetchall():
                touched.add("user_reading_list", int(list_id))
        db.commit()

        # The measurement the spec printed, captured here and asserted after
        # the restore so a failing run still puts its rows back first.
        lines = printed(result, "P5-MEASURE")
        measure = (
            json.loads(lines[-1].split("P5-MEASURE", 1)[1].strip()) if lines else None
        )

    assert result.returncode == 0, result.stdout + result.stderr
    assert measure is not None, "the spec printed no P5-MEASURE line"
    # Gate-checked rather than eyeballed: the avoided requests are numbers.
    assert measure["retainedAfterNotification"] == measure["warmedCount"]
    assert measure["servedWithoutRoundTrip"] is True
    assert measure["avoidedIntentAfterNotification"] == 0
    assert measure["ordinaryRevalidations"] == 3
    assert measure["retainedAfterListEdit"] == measure["unrelatedCount"]
    assert measure["avoidedIntentAfterListEdit"] == 0
    assert measure["affectedRefetched"] == measure["affectedCount"]
    assert request_log_mark(db) == before, "a view asked a source for something"
