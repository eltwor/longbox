"""D25 done-check: "Deep fetch reads" gives every read its own page, from the UI."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import httpx
import psycopg
import pytest

from longbox.comicvine.identify import plan_identify

from support import BACKEND, ROOT, free_port, jsdom, read_log, token as _token

SECRET = "d25-reads-deep-fetch-secret"

#: conftest's `client` signs in with this, and this file's own fixture
#: builds the server with it.
SERVER_SECRET = SECRET
MONTH = "2026-11"

#: The series and the reads this module makes. ComicVine ids are fake; the read
#: dates are inside #MONTH so History has a month to group them under.
SERIES_CV_ID = 999_100_777
SERIES_NAME = "Synthetic Reads Quarterly"
ISSUES = (999_100_101, 999_100_102, 999_100_103)
READ_DATES = (date(2026, 11, 5), date(2026, 11, 7), date(2026, 11, 9))
#: An issue that already has its own page: identifying it is done, so it is not a
#: target. It sits in a volume no series holds, which is the state the plan ignores.
NAMED_ISSUE = 999_100_104
NAMED_VOLUME = 999_100_778
BUDGET_ENDPOINT = "d25-test-budget"

PENDING_SQL = """
select count(*)
from user_issue_read r
join canonical_issue ci on ci.id = r.canonical_issue_id
where not exists (select 1 from cv.issue i where i.cv_issue_id = ci.cv_issue_id)
"""

COUNT_SQL = {
    "reads": "select count(*) from user_issue_read",
    "canonical_issues": "select count(*) from canonical_issue",
    "series": "select count(*) from canonical_series",
    "volumes": "select count(*) from cv.volume",
    "cv_issues": "select count(*) from cv.issue",
    "request_log": "select count(*) from cv.request_log",
}


def page(cv_issue_id: int, number: str, name: str) -> dict:
    """One `/issue/4000-Y/` page, in the shape the client parses."""
    return {
        "status_code": 1,
        "error": "OK",
        "results": {
            "id": cv_issue_id,
            "issue_number": number,
            "name": name,
            "cover_date": "2026-09-01",
            "store_date": "2026-08-25",
            "image": {"super_url": f"https://example.invalid/{cv_issue_id}.jpg"},
            "volume": {"id": SERIES_CV_ID},
        },
    }


def counts(db: psycopg.Connection) -> dict[str, int]:
    state: dict[str, int] = {}
    with db.cursor() as cur:
        for name, sql in COUNT_SQL.items():
            cur.execute(sql)
            state[name] = cur.fetchone()[0]
    return state


def pending(db: psycopg.Connection) -> int:
    with db.cursor() as cur:
        cur.execute(PENDING_SQL)
        return cur.fetchone()[0]


def wipe(db: psycopg.Connection) -> None:
    """Remove everything this module made, by its fake ids."""
    fake = list(ISSUES) + [NAMED_ISSUE]
    with db.cursor() as cur:
        # The reads point at the issues, so they go first: the restore below puts the
        # owner's own rows back, and this module's four are not among them.
        cur.execute(
            "delete from user_issue_read where canonical_issue_id in"
            " (select id from canonical_issue where cv_issue_id = any(%s))",
            (fake,),
        )
        cur.execute("delete from canonical_issue where cv_issue_id = any(%s)", (fake,))
        cur.execute(
            "delete from canonical_series where cv_volume_id = %s", (SERIES_CV_ID,)
        )
        cur.execute(
            "delete from cv.issue_status where cv_issue_id = any(%s)", (fake,)
        )
        cur.execute("delete from cv.issue where cv_issue_id = any(%s)", (fake,))
        cur.execute("delete from cv.volume where cv_volume_id = %s", (NAMED_VOLUME,))
        cur.execute("delete from cv.request_log where endpoint = %s", (BUDGET_ENDPOINT,))
    db.commit()


@pytest.fixture(scope="module")
def recorded() -> dict[str, dict]:
    """The three pages the queue will ask for, keyed by resource path."""
    return {
        f"issue/4000-{cv_issue_id}": page(cv_issue_id, str(10 + index), f"Part {index + 1}")
        for index, cv_issue_id in enumerate(ISSUES)
    }


@pytest.fixture(scope="module", autouse=True)
def synthetic_reads(db: psycopg.Connection) -> Iterator[dict[str, object]]:
    """Three reads with no page of their own, plus one that has one already."""
    wipe(db)
    reads_before = None
    with db.cursor() as cur:
        cur.execute("select * from user_issue_read")
        reads_before = sorted(cur.fetchall(), key=repr)
    before = counts(db)
    issues: dict[int, int] = {}
    with db.cursor() as cur:
        cur.execute(
            "insert into canonical_series (cv_volume_id, name) values (%s, %s)"
            " returning id",
            (SERIES_CV_ID, SERIES_NAME),
        )
        series_id = cur.fetchone()[0]
        # The issue that already knows itself: its page is not a target.
        cur.execute(
            "insert into cv.volume (cv_volume_id, name, cv_publisher_id,"
            " publisher_name, count_of_issues) values (%s, 'Synthetic Named', 0,"
            " 'Synthetic', 1)",
            (NAMED_VOLUME,),
        )
        cur.execute(
            "insert into cv.issue (cv_issue_id, cv_volume_id, issue_number,"
            " cover_date, store_date, issue_name) values (%s, %s, '12',"
            " '1999-12-01', '1999-11-25', 'Already named')",
            (NAMED_ISSUE, NAMED_VOLUME),
        )
        for cv_issue_id, read_at in zip(ISSUES, READ_DATES, strict=True):
            cur.execute(
                "insert into canonical_issue (cv_issue_id) values (%s) returning id",
                (cv_issue_id,),
            )
            issue_id = cur.fetchone()[0]
            cur.execute(
                "insert into user_issue_read (canonical_issue_id, read_at)"
                " values (%s, %s)",
                (issue_id, read_at),
            )
            issues[cv_issue_id] = issue_id
        # The already-named issue is read too, so it is a read the plan must skip.
        cur.execute(
            "insert into canonical_issue (cv_issue_id) values (%s) returning id",
            (NAMED_ISSUE,),
        )
        named_id = cur.fetchone()[0]
        cur.execute(
            "insert into user_issue_read (canonical_issue_id, read_at)"
            " values (%s, %s)",
            (named_id, date(2026, 11, 11)),
        )
        issues[NAMED_ISSUE] = named_id
    db.commit()
    state: dict[str, object] = {
        "series": series_id,
        "issues": issues,
        "before": before,
        "reads": reads_before,
    }
    try:
        yield state
    finally:
        wipe(db)
        with db.cursor() as cur:
            cur.execute("delete from user_issue_read")
            for row in state["reads"]:
                cur.execute(
                    f"insert into user_issue_read values"
                    f" ({', '.join(['%s'] * len(row))})",
                    row,
                )
        db.commit()
        after = counts(db)
        assert after == before, f"the module left rows behind: {before} -> {after}"
        with db.cursor() as cur:
            cur.execute("select * from user_issue_read")
            assert sorted(cur.fetchall(), key=repr) == state["reads"]


@pytest.fixture(scope="module")
def server(recorded: dict[str, dict]) -> Iterator[str]:
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("DATABASE_URL is not set")
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(BACKEND), env.get("PYTHONPATH", "")])
    # M27 live, plain cookie, and every issue page replayed from the fixture: the
    # endpoint cannot tell a recorded run from a live one, and neither can the budget.
    env["LONGBOX_SESSION_SECRET"] = SECRET
    env["LONGBOX_COOKIE_SECURE"] = "0"
    env.pop("COMICVINE_API_KEY", None)
    with tempfile.TemporaryDirectory() as folder:
        fixture = Path(folder) / "reads.json"
        fixture.write_text(json.dumps({"pages": recorded}), encoding="utf-8")
        env["LONGBOX_CV_RECORDED_ISSUES"] = str(fixture)
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as log:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "longbox.api.app:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--log-level",
                    "warning",
                ],
                cwd=ROOT,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                text=True,
            )
            deadline = time.monotonic() + 60
            try:
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        raise RuntimeError(f"uvicorn exited early:\n{read_log(log)}")
                    try:
                        if httpx.get(f"{base}/health", timeout=1.0).status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(0.1)
                else:
                    raise RuntimeError(f"uvicorn did not start:\n{read_log(log)}")
                yield base
            finally:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)


def test_the_plan_is_every_read_with_no_page_of_its_own(
    db: psycopg.Connection, synthetic_reads: dict
) -> None:
    """Counted in SQL, not from the endpoint's own answer."""
    unsaved = pending(db)
    assert unsaved == len(ISSUES), (
        "the live queue holds only this module's three reads, "
        f"found {unsaved}"
    )
    # The endpoint plans with the module the CLI plans with, and the order is the
    # reads' own: oldest first, with the issue that already has a page skipped.
    planned = [target.cv_issue_id for target in plan_identify(db)]
    assert planned == list(ISSUES)


def test_the_call_refuses_when_the_hour_is_full(
    client: httpx.Client, db: psycopg.Connection, synthetic_reads: dict
) -> None:
    """A full rolling hour is a 202 with a reason, and stores nothing."""
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.request_log"
            " where requested_at > now() - interval '1 hour'"
        )
        hourly = cur.fetchone()[0]
        cur.execute(
            "insert into cv.request_log (endpoint, status)"
            " select %s, 200 from generate_series(1, %s)",
            (BUDGET_ENDPOINT, max(0, 200 - hourly)),
        )
    # The API reads with its own connection: the rows must be committed to fill it.
    db.commit()
    try:
        response = client.post("/reads/deep-fetch")
        assert response.status_code == 202, response.text
        plan = response.json()
        assert plan["queued"] is False
        assert plan["fetched"] == 0
        assert plan["planned_calls"] == len(ISSUES)
        assert plan["reason"] is not None and plan["reason"].startswith(
            "rolling hour cannot hold this pass"
        )
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from cv.issue where cv_issue_id = any(%s)",
                (list(ISSUES),),
            )
            assert cur.fetchone()[0] == 0, "a refusal writes no page"
    finally:
        with db.cursor() as cur:
            cur.execute(
                "delete from cv.request_log where endpoint = %s", (BUDGET_ENDPOINT,)
            )
        db.commit()


def test_the_endpoint_refuses_without_a_token(server: str) -> None:
    with httpx.Client(base_url=server, timeout=60.0) as anonymous:
        refused = anonymous.post("/reads/deep-fetch")
    assert refused.status_code == 401
    assert refused.json() == {"detail": "session token required"}


def test_the_page_deep_fetches_the_reads_from_the_library_header(
    client: httpx.Client, db: psycopg.Connection, synthetic_reads: dict
) -> None:
    """The click, the pages it stores, and the History group it names."""
    log_before = counts(db)["request_log"]
    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_PLANNED": str(len(ISSUES)),
        }
    )
    result = jsdom("src/reads_deep_fetch.test.tsx", env=env, timeout=900)
    assert result.returncode == 0, result.stdout + result.stderr

    # The pages exist, with the numbers the fixture gave them...
    with db.cursor() as cur:
        cur.execute(
            "select cv_issue_id, issue_number, cv_volume_id from cv.issue"
            " where cv_issue_id = any(%s) order by cv_issue_id",
            (list(ISSUES),),
        )
        rows = cur.fetchall()
        assert [row[0] for row in rows] == list(ISSUES)
        assert [row[1] for row in rows] == ["10", "11", "12"]
        assert all(row[2] == SERIES_CV_ID for row in rows)
        # ...and each read found its series, which is what names the History group.
        cur.execute(
            "select canonical_series_id from canonical_issue"
            " where cv_issue_id = any(%s)",
            (list(ISSUES),),
        )
        assert {row[0] for row in cur.fetchall()} == {synthetic_reads["series"]}

    # Reading a page spends nothing, and neither did the replay.
    assert counts(db)["request_log"] == log_before

    # History names the group after the series, and the pills know their numbers.
    history = client.get("/history", params={"month": MONTH})
    assert history.status_code == 200, history.text
    groups = history.json()["groups"]
    named = [
        group
        for group in groups
        if group.get("display_title") == SERIES_NAME or group.get("label") == SERIES_NAME
    ]
    assert named, f"no group named {SERIES_NAME!r} in {[g.get('label') for g in groups]}"
    # Every pill names its number and the day it was read: no bare `#` is left.
    pills = named[0]["issues"]
    assert [pill["issue_number"] for pill in pills] == ["10", "11", "12"]
    assert [pill["read_at"] for pill in pills] == [
        value.isoformat() for value in READ_DATES
    ]


def test_the_second_call_plans_nothing(client: httpx.Client, db: psycopg.Connection) -> None:
    """The queue drains and stays drained: the next click is a no-op, not an error."""
    before = counts(db)
    response = client.post("/reads/deep-fetch")
    assert response.status_code == 202, response.text
    plan = response.json()
    assert plan["queued"] is False
    assert plan["planned_calls"] == 0
    assert plan["reason"] == "every read issue has its own page"
    assert counts(db) == before
