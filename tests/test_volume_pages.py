"""M17 done-check: one volume's issues, and the budgeted fetch that fills them."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import psycopg
import pytest
import user_state

from support import FRONTEND, ROOT, free_port, jsdom, read_log, token
RECORDED = ROOT / "fixtures" / "comicvine" / "volume-sample.json"

# 52 (2006): owned, enriched, 52 stored issues, and every one of them read.
OWNED_VOLUME = 18053
# In the catalogue, not on the shelf, no issue rows: the fetch target.
UNFETCHED_VOLUME = 771
# A second unfetched volume, used for the budget refusal so the two tests cannot
# stand on each other's rows.
BUDGET_VOLUME = 773
# The volume the UI test opens: owned, few issues, all of them read.
UI_VOLUME = 3979
UNKNOWN_ID = 999_999_999
RECORDED_ISSUES = (900001, 900002, 900003)
SENTINEL = "test/m17-rolling-hour"
# D83: the gate's secret for the module's second server.
SECRET = "d83-refresh-secret"

#: conftest's `client` signs in with this, and this file's own fixture
#: builds the server with it.
SERVER_SECRET = SECRET

GUARDED = ("user_issue_read", "canonical_issue", "issue_crosswalk")


@pytest.fixture(scope="module")
def recorded_issues(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """D82: one replayed page per issue the volume recording stores."""
    pages = {
        f"issue/4000-{issue_id}": {
            "status_code": 1,
            "error": "OK",
            "results": {
                "id": issue_id,
                "deck": None,
                "description": None,
                "character_credits": [],
                "person_credits": [],
                "team_credits": [],
                "story_arc_credits": [],
                "_comment": "D82: a replayed page, not ComicVine's copy.",
            },
        }
        for issue_id in RECORDED_ISSUES
    }
    path = tmp_path_factory.mktemp("d82") / "issue-pages.json"
    path.write_text(json.dumps({"pages": pages}, indent=2), encoding="utf-8")
    return path


@contextmanager
def serve(recorded_issues: Path, extra: dict[str, str]) -> Iterator[str]:
    """One uvicorn over the recorded pages, with `extra` in its environment."""
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT / "backend"), env.get("PYTHONPATH", "")]
    )
    # Recorded pages: the fetch endpoint answers offline and spends no real
    # budget. Same mode as `python -m longbox.comicvine.fetch --recorded`.
    env["LONGBOX_CV_RECORDED"] = str(RECORDED)
    # D82: the deep fetch's own pages, keyed by issue id, so the pairing has issues
    # to pair and the page has cards to link.
    env["LONGBOX_CV_RECORDED_ISSUES"] = str(recorded_issues)
    env.update(extra)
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
        deadline = time.monotonic() + 30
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


@pytest.fixture(scope="module")
def server(recorded_issues: Path) -> Iterator[str]:
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    with serve(recorded_issues, {}) as base:
        yield base


@pytest.fixture(scope="module")
def gated(recorded_issues: Path) -> Iterator[str]:
    """M27's gate live, so every mutating call below carries the session cookie."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    with serve(
        recorded_issues,
        {"LONGBOX_SESSION_SECRET": SECRET, "LONGBOX_COOKIE_SECURE": "0"},
    ) as base:
        yield base


@pytest.fixture(scope="module")
def gated_client(gated: str) -> Iterator[httpx.Client]:
    """A client that holds the session token, as the browser does after /session."""
    with httpx.Client(base_url=gated, timeout=120.0) as http:
        response = http.post("/session", json={"secret": SECRET})
        assert response.status_code == 200, response.text
        assert token(http), "the session response set no token"
        # /health is the one route outside the gate.
        assert httpx.get(f"{gated}/health", timeout=5.0).status_code == 200
        assert http.get("/volumes/18053").status_code == 200, "the gate refused us"
        yield http


def digest(conn: psycopg.Connection, table: str, order: str) -> tuple[int, str]:
    """Row count and a byte-level fingerprint of a whole table."""
    with conn.cursor() as cur:
        cur.execute(
            f"select count(*), md5(coalesce(string_agg(t::text, '|' "
            f"order by {order}), '')) from {table} t"
        )
        return cur.fetchone()


def request_log_count(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return cur.fetchone()[0]


@pytest.fixture(scope="module", autouse=True)
def guard(db):
    """Nothing this module does may touch user state, canonical rows or the log."""
    before = {
        "user_issue_read": digest(db, "user_issue_read", "t.canonical_issue_id"),
        "canonical_issue": digest(db, "canonical_issue", "t.id"),
        "issue_crosswalk": digest(db, "issue_crosswalk", "t.cv_issue_id"),
    }
    before_log = request_log_count(db)
    yield
    after = {
        "user_issue_read": digest(db, "user_issue_read", "t.canonical_issue_id"),
        "canonical_issue": digest(db, "canonical_issue", "t.id"),
        "issue_crosswalk": digest(db, "issue_crosswalk", "t.cv_issue_id"),
    }
    for table in GUARDED:
        assert after[table] == before[table], f"{table} moved during the run"
    assert request_log_count(db) == before_log, "cv.request_log gained rows"


def stored_flags(conn: psycopg.Connection, cv_volume_id: int) -> dict[int, tuple]:
    """Shelf and read, derived independently of the module under test."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select i.cv_issue_id,
                   (ci.id is not null) as shelf,
                   (r.canonical_issue_id is not null) as read,
                   ci.id
            from cv.issue i
            left join issue_crosswalk ic
                   on ic.cv_issue_id = i.cv_issue_id and ic.orphaned_at is null
            left join canonical_issue ci on ci.gcd_issue_id = ic.gcd_issue_id
            left join user_issue_read r on r.canonical_issue_id = ci.id
            where i.cv_volume_id = %s
            """,
            (cv_volume_id,),
        )
        return {row[0]: (row[1], row[2], row[3]) for row in cur.fetchall()}


def test_volume_reads_are_local_and_their_flags_are_derived(
    server: str, db: psycopg.Connection
) -> None:
    before_log = request_log_count(db)

    first = httpx.get(f"{server}/volumes/{OWNED_VOLUME}", timeout=30.0)
    second = httpx.get(f"{server}/volumes/{OWNED_VOLUME}", timeout=30.0)
    assert first.status_code == second.status_code == 200
    # Deterministic: same order, same payload, twice.
    assert first.json() == second.json()

    body = first.json()
    assert body["cv_volume_id"] == OWNED_VOLUME
    assert body["name"] == "52"
    assert body["owned"] is True
    assert body["enriched"] is True
    assert body["count_of_issues"] == 52
    assert body["start_year"] == 2006
    assert body["cover_url"]
    assert body["fetched"] is True
    # D98: the cover's colour. Computed on the first read, served from the column on
    # the second — `first.json() == second.json()` above is that rule's proof, and the
    # shape here is the one CSS takes: `hsl(<this>)`.
    assert body["tint"] is None or re.fullmatch(
        r"\d{1,3} \d{1,3}% \d{1,3}%", body["tint"]
    ), body["tint"]
    assert len(body["issues"]) == 52

    # Numeric-aware order: a text sort would put #10 after #1 and #2 after #19.
    numbers = [issue["issue_number"] for issue in body["issues"]]
    assert numbers == [str(number) for number in range(1, 53)]

    expected = stored_flags(db, OWNED_VOLUME)
    assert len(expected) == 52
    for issue in body["issues"]:
        shelf, read, canonical_issue_id = expected[issue["cv_issue_id"]]
        assert issue["shelf"] is shelf
        assert issue["read"] is read
        assert issue["canonical_issue_id"] == canonical_issue_id
    assert all(issue["shelf"] for issue in body["issues"])
    assert all(issue["read"] for issue in body["issues"])

    unknown = httpx.get(f"{server}/volumes/{UNKNOWN_ID}", timeout=30.0)
    assert unknown.status_code == 404

    # Serving volumes is a database read: not one request row appears.
    assert request_log_count(db) == before_log


def test_recorded_fetch_stores_issues_and_a_second_post_re_pulls(
    server: str, db: psycopg.Connection
) -> None:
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.issue where cv_volume_id = %s",
            (UNFETCHED_VOLUME,),
        )
        assert cur.fetchone()[0] == 0
        cur.execute(
            "select count(*) from cv.issue where cv_issue_id = any(%s)",
            (list(RECORDED_ISSUES),),
        )
        assert cur.fetchone()[0] == 0, "the recorded ids must be free"

    with db.cursor() as cur:
        cur.execute("select count(*) from cv.issue")
        issues_before = cur.fetchone()[0]
        cur.execute("select count(*) from cv.issue_status")
        statuses_before = cur.fetchone()[0]
    log_before = request_log_count(db)

    empty = httpx.get(f"{server}/volumes/{UNFETCHED_VOLUME}", timeout=30.0).json()
    assert empty["fetched"] is False
    assert empty["issues"] == []

    first = httpx.post(f"{server}/volumes/{UNFETCHED_VOLUME}/fetch", timeout=30.0)
    assert first.status_code == 202
    plan = first.json()
    assert plan["queued"] is True
    assert plan["planned_calls"] == 1

    # D144: the answer carries what the pass's own pairing step decided, so the page
    # can say it. This volume has no GCD series of its own, so the verdict is a refusal
    # — and a refusal now has a reason, which is the half the owner was missing.
    outcome = plan["pairing"]
    assert outcome is not None, "the fetch answered without its pairing outcome"
    assert outcome["cv_volume_id"] == UNFETCHED_VOLUME
    assert outcome["decision"] and outcome["reason"], outcome
    assert outcome["paired"] is False, outcome
    assert outcome["gcd_series_id"] is None and outcome["gcd_series_name"] is None
    for candidate in outcome["candidates"]:
        assert candidate["gcd_series_id"] and candidate["name"], candidate

    with db.cursor() as cur:
        cur.execute(
            "select cv_issue_id, issue_number from cv.issue "
            "where cv_volume_id = %s order by cv_issue_id",
            (UNFETCHED_VOLUME,),
        )
        stored = cur.fetchall()
    assert [row[0] for row in stored] == list(RECORDED_ISSUES)
    assert [row[1] for row in stored] == ["1", "2", "3"]

    filled = httpx.get(f"{server}/volumes/{UNFETCHED_VOLUME}", timeout=30.0).json()
    assert filled["fetched"] is True
    assert [issue["issue_number"] for issue in filled["issues"]] == ["1", "2", "3"]
    assert [issue["cv_issue_id"] for issue in filled["issues"]] == list(
        RECORDED_ISSUES
    )
    # Not on the library's shelf, but `shelf` in this payload is not that claim:
    # since D13 it means "this issue has a canonical row" (a ComicVine-only issue the
    # library imported a read for reports `shelf: true` — `test_cv_only_reads.py`
    # pins it). D83 creates exactly that row, so all three are true here and nothing
    # is read.
    assert all(issue["shelf"] is True for issue in filled["issues"])
    assert all(issue["read"] is False for issue in filled["issues"])
    # D83: the refresh route now creates the canonical row each read keys on, so a
    # refreshed volume's cards are doors before any deep fetch runs.
    assert all(issue["canonical_issue_id"] is not None for issue in filled["issues"])
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from canonical_issue where cv_issue_id = any(%s)",
            (list(RECORDED_ISSUES),),
        )
        assert cur.fetchone()[0] == 3
        # cv-only: no crosswalk row, so the gcd target and the series stay null.
        cur.execute(
            "select count(*) from canonical_issue "
            "where cv_issue_id = any(%s) and gcd_issue_id is null "
            "and canonical_series_id is null",
            (list(RECORDED_ISSUES),),
        )
        assert cur.fetchone()[0] == 3
        cur.execute(
            "select count(*) from issue_crosswalk where cv_issue_id = any(%s)",
            (list(RECORDED_ISSUES),),
        )
        assert cur.fetchone()[0] == 0, "D83 creates canonical rows, it pairs nothing"

    missing = httpx.post(f"{server}/volumes/{UNKNOWN_ID}/fetch", timeout=30.0)
    assert missing.status_code == 404

    # D120: the second click is a pull, not a refusal. The list is asked for again —
    # the recorded transport has no page left, so this run stores nothing new — and the
    # plan it reports is the same `ceil(count/100)` the first one cost.
    repeat = httpx.post(f"{server}/volumes/{UNFETCHED_VOLUME}/fetch", timeout=30.0)
    assert repeat.status_code == 202
    again = repeat.json()
    assert again["queued"] is True, again
    assert again["planned_calls"] == 1, again
    assert again["reason"] is None, again
    # The page's sentence about the two populations is still there; it is the menu's
    # hint now, not a sentence the route refuses with.
    state = httpx.get(f"{server}/volumes/{UNFETCHED_VOLUME}/page", timeout=30.0).json()[
        "cv_state"
    ]
    assert "volume record" in state["refresh_hint"], state["refresh_hint"]
    assert (
        f"issue pages {state['issues_on_file']} of {state['count_of_issues']} on file"
        in state["refresh_hint"]
    ), state["refresh_hint"]

    with db.cursor() as cur:
        cur.execute("select count(*) from cv.issue")
        assert cur.fetchone()[0] == issues_before + 3
    # A recorded run keeps its calls in memory: the real budget did not move.
    assert request_log_count(db) == log_before

    # The rows this test created are its own to remove — including the canonical
    # rows the refresh route now writes (D83).
    clear_volume(db, UNFETCHED_VOLUME)
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.issue")
        assert cur.fetchone()[0] == issues_before
        cur.execute("select count(*) from cv.issue_status")
        assert cur.fetchone()[0] == statuses_before


def test_a_full_rolling_hour_refuses_to_queue(server: str, db: psycopg.Connection) -> None:
    log_before = request_log_count(db)
    # Fill the hour with our own sentinel rows, committed so the server sees them.
    with db.cursor() as cur:
        cur.execute(
            "insert into cv.request_log (endpoint, status) "
            "select %s, 200 from generate_series(1, 200)",
            (SENTINEL,),
        )
    db.commit()
    try:
        response = httpx.post(f"{server}/volumes/{BUDGET_VOLUME}/fetch", timeout=30.0)
        assert response.status_code == 202
        plan = response.json()
        assert plan["queued"] is False
        assert plan["planned_calls"] >= 1
        assert plan["reason"] and "rolling hour" in plan["reason"]

        # Refused before calling: no issue rows and no log rows.
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from cv.issue where cv_volume_id = %s",
                (BUDGET_VOLUME,),
            )
            assert cur.fetchone()[0] == 0
        assert request_log_count(db) == log_before + 200
    finally:
        with db.cursor() as cur:
            cur.execute("delete from cv.request_log where endpoint = %s", (SENTINEL,))
        db.commit()
    assert request_log_count(db) == log_before


def test_the_volume_view_in_the_ui(server: str, db: psycopg.Connection) -> None:
    with db.cursor() as cur:
        cur.execute(
            """
            select c.name,
                   (select count(*) from cv.issue i where i.cv_volume_id = c.cv_volume_id),
                   (select count(*)
                    from cv.issue i
                    join issue_crosswalk ic
                      on ic.cv_issue_id = i.cv_issue_id and ic.orphaned_at is null
                    join canonical_issue ci on ci.gcd_issue_id = ic.gcd_issue_id
                    join user_issue_read r on r.canonical_issue_id = ci.id
                    where i.cv_volume_id = c.cv_volume_id)
            from cv.catalog_volume c where c.cv_volume_id = %s
            """,
            (UI_VOLUME,),
        )
        name, issues, reads = cur.fetchone()
        cur.execute(
            "select name from cv.catalog_volume where cv_volume_id = %s",
            (UNFETCHED_VOLUME,),
        )
        unfetched_name = cur.fetchone()[0]
    assert issues > 0

    log_before = request_log_count(db)
    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": server,
            "LONGBOX_TEST_VOLUME": str(UI_VOLUME),
            "LONGBOX_TEST_VOLUME_NAME": name,
            "LONGBOX_TEST_VOLUME_ISSUES": str(issues),
            "LONGBOX_TEST_VOLUME_READS": str(reads),
            "LONGBOX_TEST_UNFETCHED": str(UNFETCHED_VOLUME),
            "LONGBOX_TEST_UNFETCHED_NAME": unfetched_name,
        }
    )
    result = jsdom("src/volume.test.tsx", env=env, timeout=300)
    requests: list[dict] = []
    for line in result.stdout.splitlines():
        if "REQUESTS" in line:
            print(line.strip())
            payload = line.split("REQUESTS", 1)[1].strip()
            requests = json.loads(payload)
    assert result.returncode == 0, result.stdout + result.stderr

    urls = [call["url"] for call in requests]
    # D4: the page is one aggregate read per volume.
    assert any(url.endswith(f"/volumes/{UI_VOLUME}/page") for url in urls)
    assert any(url.endswith(f"/volumes/{UNFETCHED_VOLUME}/page") for url in urls)
    assert not any("/fetch" in url for url in urls), "the UI must not fetch by itself"

    # Browsing volumes in the UI is reads only; no request row exists for it.
    assert request_log_count(db) == log_before


def test_a_fetched_volumes_issues_link_and_it_says_what_it_could_not_pair(
    server: str, db: psycopg.Connection
) -> None:
    """D82's done-check through the real job: canonical rows, then the UI."""
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.issue where cv_volume_id = %s",
            (UNFETCHED_VOLUME,),
        )
        assert cur.fetchone()[0] == 0, "the earlier test left its issues behind"
        cur.execute(
            "select count(*) from volume_pairing where cv_volume_id = %s",
            (UNFETCHED_VOLUME,),
        )
        assert cur.fetchone()[0] == 0, "a pairing verdict is already recorded"
    log_before = request_log_count(db)
    try:
        check_the_fetched_volume(server, db, log_before)
    finally:
        clear_volume(db, UNFETCHED_VOLUME)
    assert request_log_count(db) == log_before, "a replay spent real budget"


def check_the_fetched_volume(
    server: str, db: psycopg.Connection, log_before: int
) -> None:
    """Fetch, deep-fetch, and read the page the pairing wrote its verdict onto."""
    listed = httpx.post(f"{server}/volumes/{UNFETCHED_VOLUME}/fetch", timeout=60.0)
    assert listed.status_code == 202
    assert listed.json()["queued"] is True

    deep = httpx.post(
        f"{server}/volumes/{UNFETCHED_VOLUME}/deep-fetch", timeout=60.0
    )
    assert deep.status_code == 202, deep.text
    assert deep.json()["queued"] is True

    # The pass runs off the request; the page polls the counter it feeds.
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        status = httpx.get(f"{server}/fetches/status", timeout=10.0).json()
        if status["current"] is None and status["last"] is not None:
            assert status["last"]["state"] == "done", status["last"]["reason"]
            break
        time.sleep(0.2)
    else:
        raise AssertionError("the deep fetch never finished")

    page = httpx.get(
        f"{server}/volumes/{UNFETCHED_VOLUME}/page", timeout=60.0
    ).json()
    assert [issue["number"] for issue in page["issues"]] == ["1", "2", "3"]
    assert all(
        issue["canonical_issue_id"] is not None for issue in page["issues"]
    ), "an issue the fetch stored cannot be opened"
    assert page["pairing"] is not None
    # The verdict is a decline: this volume has no name, no publisher and no start
    # year, so nothing about it can be paired. Which *kind* of decline the matcher
    # records depends on GCD's data rather than on this milestone — D81 added a tier
    # that names candidates from the issues' own numbers and dates, and the three
    # synthetic issues this test stores (1-3, dated 2025) match enough series to be
    # "review" where the file used to pin "no candidate". So the pin is the two facts
    # that cannot drift: nothing was paired, and whatever the decision is, the page
    # prints it with its candidates named.
    assert page["pairing"]["paired"] is False
    assert page["pairing"]["decision"] in {"no_candidate", "review"}
    for candidate in page["pairing"]["candidates"]:
        assert candidate["name"], "a candidate with no name is not printability"
        assert 0.0 <= candidate["name_score"] <= 1.0
    assert request_log_count(db) == log_before

    # The UI half. The record is restated with candidates so the page has
    # something to print whatever the matcher decided: this pins the sentence,
    # while the recording itself is pinned by the verdict above and by
    # `test_volume_matching.py`'s fixture.
    with db.cursor() as cur:
        cur.execute(
            "insert into volume_pairing "
            "(cv_volume_id, decision, paired, candidates) "
            "values (%s, 'ambiguous', false, %s::jsonb) "
            "on conflict (cv_volume_id) do update set "
            "decision = excluded.decision, "
            "paired = excluded.paired, "
            "candidates = excluded.candidates",
            (
                UNFETCHED_VOLUME,
                json.dumps(
                    [
                        {"gcd_series_id": id_, "name": name, "name_score": 1.0}
                        for id_, name in ((4208, "Robin II"), (4207, "Robin"))
                    ]
                ),
            ),
        )
    db.commit()

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": server,
            "LONGBOX_TEST_VOLUME": str(UNFETCHED_VOLUME),
            "LONGBOX_TEST_VOLUME_ISSUES": str(len(RECORDED_ISSUES)),
            "LONGBOX_TEST_CANDIDATES": "2",
            "LONGBOX_TEST_DECISION": "ambiguous",
        }
    )
    result = jsdom("src/volume_pairing.test.tsx", env=env, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr


def clear_volume(db: psycopg.Connection, cv_volume_id: int) -> None:
    """Remove the rows a recorded fetch of one volume wrote, named row for row."""
    # A failure above may have left the connection in a failed transaction; the
    # cleanup is the one thing that must still run.
    db.rollback()
    with db.cursor() as cur:
        cur.execute(
            "delete from cv.credit_fetch where kind = 'issue' and target_id in "
            "(select cv_issue_id from cv.issue where cv_volume_id = %s)",
            (cv_volume_id,),
        )
        cur.execute(
            "select id from canonical_issue where cv_issue_id in "
            "(select cv_issue_id from cv.issue where cv_volume_id = %s)",
            (cv_volume_id,),
        )
        canonical_ids = [row[0] for row in cur.fetchall()]
        if canonical_ids:
            cur.execute(
                "delete from user_issue_read where canonical_issue_id = any(%s)",
                (canonical_ids,),
            )
            cur.execute(
                "delete from canonical_issue where id = any(%s)", (canonical_ids,)
            )
        cur.execute(
            "delete from volume_pairing where cv_volume_id = %s", (cv_volume_id,)
        )
        cur.execute(
            "delete from notification_event where cv_volume_id = %s", (cv_volume_id,)
        )
        cur.execute("delete from cv.issue where cv_volume_id = %s", (cv_volume_id,))
        cur.execute(
            "delete from cv.issue_status where cv_volume_id = %s", (cv_volume_id,)
        )
    db.commit()
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.issue where cv_volume_id = %s", (cv_volume_id,)
        )
        assert cur.fetchone()[0] == 0, "the test left issues behind"


def test_a_refreshed_volume_links_its_issues_before_any_deep_fetch(
    gated_client: httpx.Client, db: psycopg.Connection
) -> None:
    """D83's done-check: one refresh, no deep fetch, and the cards are doors."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.issue where cv_volume_id = %s", (BUDGET_VOLUME,)
        )
        assert cur.fetchone()[0] == 0, "an earlier test left this volume's issues"
    log_before = request_log_count(db)
    try:
        refresh = gated_client.post(f"/volumes/{BUDGET_VOLUME}/fetch", timeout=60.0)
        assert refresh.status_code == 202, refresh.text
        assert refresh.json()["queued"] is True
        check_the_refreshed_volume(gated_client, db)
    finally:
        clear_volume(db, BUDGET_VOLUME)
    assert request_log_count(db) == log_before, "a replay spent real budget"


def check_the_refreshed_volume(client: httpx.Client, db: psycopg.Connection) -> None:
    page = client.get(f"/volumes/{BUDGET_VOLUME}/page", timeout=60.0).json()
    assert [issue["number"] for issue in page["issues"]] == ["1", "2", "3"]
    canonical_ids = [issue["canonical_issue_id"] for issue in page["issues"]]
    assert all(canonical_ids), "a refreshed issue has no canonical row to open"
    # Nothing paired it and nothing deep-fetched it: those are the two ways the
    # page could have got links before D83. D117 makes the refresh *ask* the matcher,
    # so the verdict exists — and it is the closed gate, not a pair.
    verdict = page["pairing"]
    assert verdict is not None, "the refresh left no pairing verdict (D117)"
    assert verdict["paired"] is False
    assert verdict["decision"] != "auto"
    assert verdict["candidates"], "an unpaired verdict with no evidence behind it"
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.credit_fetch where kind = 'issue' "
            "and target_id = any(%s)",
            (list(RECORDED_ISSUES),),
        )
        assert cur.fetchone()[0] == 0, "the refresh deep-fetched its issues"
        # D117: one verdict, written by the refresh, and it is not a pair — the
        # crosswalk rows below stay absent, which is the claim this test makes.
        cur.execute(
            "select decision, paired from volume_pairing where cv_volume_id = %s",
            (BUDGET_VOLUME,),
        )
        recorded = cur.fetchall()
        assert len(recorded) == 1, f"the refresh wrote {len(recorded)} verdicts"
        assert recorded[0][1] is False and recorded[0][0] != "auto"
        cur.execute(
            "select count(*) from issue_crosswalk where cv_issue_id = any(%s)",
            (list(RECORDED_ISSUES),),
        )
        assert cur.fetchone()[0] == 0

    # The read toggle: the id the page hands the browser is the id the API takes.
    issue_id = canonical_ids[0]
    with user_state.restoring(db, ("user_issue_read",)) as touched:
        touched.add("user_issue_read", issue_id)
        read = client.put(f"/issues/{issue_id}/read", timeout=30.0)
        assert read.status_code == 200, read.text
        assert read.json()["read"] is True
        fetched = client.get(f"/volumes/{BUDGET_VOLUME}/page", timeout=30.0).json()
        assert fetched["issues"][0]["read"] is True
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from user_issue_read where canonical_issue_id = %s",
            (issue_id,),
        )
        assert cur.fetchone()[0] == 0, "the read mark was not put back"

    # The UI half: the real page, on this server, through the gate.
    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": token(client),
            "LONGBOX_TEST_VOLUME": str(BUDGET_VOLUME),
            "LONGBOX_TEST_VOLUME_ISSUES": str(len(RECORDED_ISSUES)),
        }
    )
    result = jsdom("src/volume_refresh.test.tsx", env=env, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr


#: D88: a small volume for the picker — 12 issues, two of them already stored, so the
#: picker has ten to offer and the band below has two to choose.
PICKER_VOLUME = 11239
PICKER_FROM, PICKER_TO = "6", "7"


def picker_queue(db: psycopg.Connection) -> list[tuple[int, str]]:
    """The volume's unfetched issues, in the order `plan_volume_details` uses."""
    with db.cursor() as cur:
        cur.execute(
            "select i.cv_issue_id, i.issue_number from cv.issue i"
            " where i.cv_volume_id = %s and not exists ("
            "   select 1 from cv.credit_fetch f"
            "   where f.kind = 'issue' and f.target_id = i.cv_issue_id)"
            " order by case when i.issue_number ~ '^[0-9]' then 0 else 1 end,"
            "   nullif(substring(i.issue_number from '^[0-9]+'), '')::numeric,"
            "   lower(i.issue_number), i.cv_issue_id",
            (PICKER_VOLUME,),
        )
        return [(row[0], row[1]) for row in cur.fetchall()]


def test_the_deep_fetch_picker_in_the_ui(
    db: psycopg.Connection, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """D88's done-check, the browser half: ten issues offered, two chosen, two calls."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    queue = picker_queue(db)
    assert len(queue) == 10, f"the picker volume offers {len(queue)} unfetched issues"
    chosen = [issue_id for issue_id, number in queue if number in (PICKER_FROM, PICKER_TO)]
    assert len(chosen) == 2, f"the band #{PICKER_FROM}-#{PICKER_TO} names {chosen}"

    pages = {
        f"issue/4000-{issue_id}": {
            "status_code": 1,
            "error": "OK",
            "results": {
                "id": issue_id,
                "deck": None,
                "description": None,
                "character_credits": [],
                "person_credits": [],
                "team_credits": [],
                "story_arc_credits": [],
                "_comment": "D88: a replayed page for one issue of the chosen band.",
            },
        }
        for issue_id in chosen
    }
    fixture = tmp_path_factory.mktemp("d88") / "issue-pages.json"
    fixture.write_text(json.dumps({"pages": pages}, indent=2), encoding="utf-8")

    try:
        with serve(
            fixture,
            {"LONGBOX_SESSION_SECRET": SECRET, "LONGBOX_COOKIE_SECURE": "0"},
        ) as base, httpx.Client(base_url=base, timeout=120.0) as http:
            response = http.post("/session", json={"secret": SECRET})
            assert response.status_code == 200, response.text
            assert token(http), "the session response set no token"
            assert httpx.get(f"{base}/health", timeout=5.0).status_code == 200
            listed = http.get(f"/volumes/{PICKER_VOLUME}", timeout=60.0).json()
            # D118: the picker draws the page's whole run, so the spec is given both
            # numbers: everything listed, and the part of it a pass can be told to do.
            assert len(listed["issues"]) >= len(queue)
            assert sum(1 for issue in listed["issues"] if issue["fetchable"]) == len(
                queue
            ) + sum(1 for issue in listed["issues"] if issue["page_stored"])

            binary = shutil.which("node")
            assert binary, "node is not installed"
            runner = FRONTEND / "node_modules" / "vitest" / "vitest.mjs"
            assert runner.exists(), "frontend dependencies are not installed"
            env = os.environ.copy()
            env.update(
                {
                    "NODE_ENV": "test",
                    "LONGBOX_API_BASE": base,
                    "LONGBOX_TEST_TOKEN": token(http),
                    "LONGBOX_TEST_PICKER_VOLUME": str(PICKER_VOLUME),
                    "LONGBOX_TEST_PICKER_ROWS": str(len(listed["issues"])),
                    "LONGBOX_TEST_PICKER_UNFETCHED": str(len(queue)),
                    "LONGBOX_TEST_PICKER_FROM": PICKER_FROM,
                    "LONGBOX_TEST_PICKER_TO": PICKER_TO,
                    "LONGBOX_TEST_PICKER_IDS": json.dumps(chosen),
                }
            )
            result = jsdom("src/volume_deep_range.test.tsx", env=env, timeout=300)
            assert result.returncode == 0, result.stdout + result.stderr

            # The pass stored exactly the two the band chose; the other eight issues
            # of the queue were never asked for.
            assert picker_queue(db) == [
                (issue_id, number) for issue_id, number in queue if issue_id not in chosen
            ], "the picker fetched something the band did not name"
    finally:
        # D42: put the two markers back the way they were found, run or not.
        with db.cursor() as cur:
            cur.execute(
                "delete from cv.credit_fetch where kind = 'issue'"
                " and target_id = any(%s)",
                (chosen,),
            )
        db.commit()


# --- D103: the entity pages wear their own colour ---------------------------------

#: A colour no cover would ever compute, so a page that prints it is printing the
#: column rather than the bytes.
TINT_VALUE = "49 70% 44%"
#: The portrait's, on the character fixture.
PORTRAIT_TINT = "210 40% 45%"


def a_character_without_a_portrait(db: psycopg.Connection) -> int:
    """A character with nothing to draw: no portrait, no override, no members."""
    with db.cursor() as cur:
        cur.execute(
            "select cc.id from canonical_character cc"
            " where cc.cv_character_id is null"
            "   and not exists (select 1 from character_member m"
            "                    where m.canonical_id = cc.id)"
            "   and not exists (select 1 from character_cover ov"
            "                    where ov.canonical_character_id = cc.id)"
            " order by cc.id limit 1"
        )
        row = cur.fetchone()
    assert row is not None, "no character is portraitless; the fixture cannot be built"
    return int(row[0])


def test_the_entity_pages_wear_their_own_colour(
    server: str, db: psycopg.Connection
) -> None:
    """D103's done-check, the browser half: three real pages, one contextual colour."""
    log_before = request_log_count(db)
    with db.cursor() as cur:
        cur.execute(
            "select cv_volume_id, cover_url, tint from cv.catalog_volume"
            " where cv_volume_id = any(%s)",
            ([UI_VOLUME, UNFETCHED_VOLUME],),
        )
        volumes = {int(row[0]): (row[1], row[2]) for row in cur.fetchall()}
        assert UI_VOLUME in volumes and UNFETCHED_VOLUME in volumes, "fixtures missing"
        cur.execute(
            "select ci.id from canonical_issue ci"
            "  join issue_crosswalk ic on ic.gcd_issue_id = ci.gcd_issue_id"
            "   and ic.orphaned_at is null"
            "  join cv.issue i on i.cv_issue_id = ic.cv_issue_id"
            " where i.cv_volume_id = %s order by ci.id limit 1",
            (UI_VOLUME,),
        )
        issue = int(cur.fetchone()[0])
        cur.execute("select id, tint from canonical_character order by id limit 1")
        row = cur.fetchone()
        tinted_character, character_before = int(row[0]), row[1]
    bare_character = a_character_without_a_portrait(db)
    with db.cursor() as cur:
        cur.execute(
            "select tint from canonical_character where id = %s", (bare_character,)
        )
        bare_before = cur.fetchone()[0]

    try:
        with db.cursor() as cur:
            cur.execute(
                "update cv.catalog_volume set tint = %s where cv_volume_id = %s",
                (TINT_VALUE, UI_VOLUME),
            )
            # No cover is no colour: the fallback branch, built rather than hoped for.
            # It has to be this volume — the one with no stored issues — because a
            # volume with issues derives a cover from its first one (D18) and would be
            # tinted from that.
            cur.execute(
                "update cv.catalog_volume set tint = null, cover_url = null"
                " where cv_volume_id = %s",
                (UNFETCHED_VOLUME,),
            )
            cur.execute(
                "update canonical_character set tint = %s where id = %s",
                (PORTRAIT_TINT, tinted_character),
            )
            cur.execute(
                "update canonical_character set tint = null where id = %s",
                (bare_character,),
            )
        db.commit()

        env = os.environ.copy()
        env.update(
            {
                "NODE_ENV": "test",
                "LONGBOX_API_BASE": server,
                "LONGBOX_TEST_TINT_VOLUME": str(UI_VOLUME),
                "LONGBOX_TEST_TINT_VOLUME_TINT": TINT_VALUE,
                "LONGBOX_TEST_PLAIN_VOLUME": str(UNFETCHED_VOLUME),
                "LONGBOX_TEST_TINT_ISSUE": str(issue),
                "LONGBOX_TEST_ISSUE_TINT": TINT_VALUE,
                "LONGBOX_TEST_TINT_CHARACTER": str(tinted_character),
                "LONGBOX_TEST_CHARACTER_TINT": PORTRAIT_TINT,
                "LONGBOX_TEST_PLAIN_CHARACTER": str(bare_character),
            }
        )
        result = jsdom("src/entity_tint.test.tsx", env=env, timeout=300)
        assert result.returncode == 0, result.stdout + result.stderr
        # A colour is not a call: no cover was fetched and the log did not move.
        assert request_log_count(db) == log_before, "a tint spent ComicVine budget"
    finally:
        with db.cursor() as cur:
            for volume_id, (cover_url, tint) in volumes.items():
                cur.execute(
                    "update cv.catalog_volume set cover_url = %s, tint = %s"
                    " where cv_volume_id = %s",
                    (cover_url, tint, volume_id),
                )
            cur.execute(
                "update canonical_character set tint = %s where id = %s",
                (character_before, tinted_character),
            )
            cur.execute(
                "update canonical_character set tint = %s where id = %s",
                (bare_before, bare_character),
            )
        db.commit()


def test_the_mobile_hero_is_two_rows_and_the_thumbnail_opens_a_lightbox(
    server: str, db: psycopg.Connection
) -> None:
    """D170/D160's done-check, the jsdom half: the header a phone gets, mounted for real."""
    log_before = request_log_count(db)
    env = os.environ.copy()
    env.update({"NODE_ENV": "test", "LONGBOX_API_BASE": server})
    result = jsdom("src/entity_header_mobile.test.tsx", env=env, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "17 passed" in result.stdout, result.stdout
    # A layout is not a source call.
    assert request_log_count(db) == log_before, "the header spent ComicVine budget"


# --- D127: an ambiguous pairing settled from the page -----------------------------

#: Three GCD series are called "Drawing Book" at Kaufmann & Strauss in 1906 — one name,
#: one publisher, one year — so the matcher has three equal candidates and no rule to
#: choose between them. That is cv 25959's shape in the dump's own data, and the volume's
#: own issue is series 35's, so a pick of 35 pairs 1 of 1 while either namesake pairs 0.
D127_VOLUME = 993825
D127_NAME = "Drawing Book"
D127_PUBLISHER = "Kaufmann & Strauss Co."
D127_YEAR = 1906
D127_CANDIDATES = (34, 35, 229559)
D127_PICK = 35
D127_ISSUES = (
    (993825001, '[nn - T. Hersom / "Best" Soap and Italian Sapone]', "1906-00-00"),
)


def d127_cleanup(db: psycopg.Connection) -> None:
    """Remove the fixture row for row: a pick writes five tables, not one."""
    db.rollback()
    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_issue where cv_issue_id in "
            "(select cv_issue_id from cv.issue where cv_volume_id = %s)",
            (D127_VOLUME,),
        )
        canonical = [int(row[0]) for row in cur.fetchall()]
        if canonical:
            cur.execute(
                "delete from user_issue_read where canonical_issue_id = any(%s)",
                (canonical,),
            )
            cur.execute(
                "delete from edition_issue where canonical_issue_id = any(%s)",
                (canonical,),
            )
            cur.execute("delete from canonical_issue where id = any(%s)", (canonical,))
        cur.execute(
            "delete from issue_crosswalk where cv_issue_id in "
            "(select cv_issue_id from cv.issue where cv_volume_id = %s)",
            (D127_VOLUME,),
        )
        cur.execute(
            "delete from volume_crosswalk where cv_volume_id = %s", (D127_VOLUME,)
        )
        cur.execute("delete from volume_pairing where cv_volume_id = %s", (D127_VOLUME,))
        cur.execute(
            "delete from canonical_series where cv_volume_id = %s", (D127_VOLUME,)
        )
        cur.execute("delete from cv.issue where cv_volume_id = %s", (D127_VOLUME,))
        cur.execute(
            "delete from cv.issue_status where cv_volume_id = %s", (D127_VOLUME,)
        )
        cur.execute(
            "delete from cv.catalog_volume where cv_volume_id = %s", (D127_VOLUME,)
        )
    db.commit()


def d127_seed(db: psycopg.Connection) -> None:
    """The catalogue volume and its fetched issue, committed so uvicorn can see them."""
    d127_cleanup(db)
    with db.cursor() as cur:
        cur.execute(
            "insert into cv.catalog_volume "
            "(cv_volume_id, name, publisher_name, start_year) values (%s, %s, %s, %s)",
            (D127_VOLUME, D127_NAME, D127_PUBLISHER, D127_YEAR),
        )
        for cv_issue_id, number, cover_date in D127_ISSUES:
            cur.execute(
                "insert into cv.issue "
                "(cv_issue_id, cv_volume_id, issue_number, cover_date) "
                "values (%s, %s, %s, %s)",
                (cv_issue_id, D127_VOLUME, number, cover_date),
            )
    db.commit()


def test_d127_an_ambiguous_pairing_is_settled_on_the_page(
    gated_client: httpx.Client, gated: str, db: psycopg.Connection
) -> None:
    """D127's done-check: read the candidates, pick one in the UI, and see it written."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    d127_seed(db)
    mark = request_log_count(db)
    try:
        base = str(gated_client.base_url).rstrip("/")
        before = gated_client.get(f"/volumes/{D127_VOLUME}/pairing", timeout=60.0)
        assert before.status_code == 200, before.text
        assert before.json()["decision"] == "", "a verdict nobody wrote"
        assert before.json()["candidates"] == []
        assert before.json()["paired"] is False

        # D121's button with no pick: the matcher runs, declines to guess, and the
        # verdict is left where the page can read it. This is the trap D127 fixes.
        blind = gated_client.post(f"/volumes/{D127_VOLUME}/pair", timeout=60.0)
        assert blind.status_code == 200, blind.text
        declined = blind.json()
        assert declined["paired"] is False
        assert declined["volume_paired"] is False
        assert declined["decision"] == "ambiguous"
        assert declined["gcd_series_id"] is None
        assert declined["issues_crosswalked"] == 0
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from volume_crosswalk where cv_volume_id = %s",
                (D127_VOLUME,),
            )
            assert cur.fetchone()[0] == 0, "the undecided matcher wrote a pair"

        listed = gated_client.get(
            f"/volumes/{D127_VOLUME}/pairing", timeout=60.0
        ).json()
        assert listed["decision"] == "ambiguous"
        assert listed["paired"] is False
        assert listed["checked_at"] is not None, "a recorded verdict with no timestamp"
        assert listed["gcd_series_id"] is None
        assert {c["gcd_series_id"] for c in listed["candidates"]} == set(D127_CANDIDATES)
        by_id = {c["gcd_series_id"]: c for c in listed["candidates"]}
        assert by_id[D127_PICK]["pair_issues"] == 1
        assert by_id[D127_PICK]["series_issues"] == 1
        assert sum(c["pair_issues"] for c in listed["candidates"]) == 1
        assert all(c["year_began"] == D127_YEAR for c in listed["candidates"])
        assert all(c["name_score"] == 1.0 for c in listed["candidates"])
        assert all(c["name"] == D127_NAME for c in listed["candidates"])

        # M27: the pick is a write, so it is behind the cookie like every other one.
        bare = httpx.post(
            f"{gated}/volumes/{D127_VOLUME}/pair",
            json={"gcd_series_id": D127_PICK},
            timeout=30.0,
        )
        assert bare.status_code == 401, bare.status_code

        # The browser half: the real page, on this server, through the gate.
        env = os.environ.copy()
        env.update(
            {
                "NODE_ENV": "test",
                "LONGBOX_API_BASE": base,
                "LONGBOX_TEST_TOKEN": token(gated_client),
                "LONGBOX_TEST_VOLUME": str(D127_VOLUME),
                "LONGBOX_TEST_CANDIDATES": str(len(listed["candidates"])),
                "LONGBOX_TEST_PICK": str(D127_PICK),
                "LONGBOX_TEST_PICK_NAME": D127_NAME,
            }
        )
        result = jsdom("src/volume_pair_pick.test.tsx", env=env, timeout=300)
        assert result.returncode == 0, result.stdout + result.stderr

        # The click was the route: the pair exists, the issues link, and the record says
        # a person decided rather than a rule.
        after = gated_client.get(f"/volumes/{D127_VOLUME}/pairing", timeout=60.0).json()
        assert after["paired"] is True
        assert after["decision"] == "manual"
        assert after["gcd_series_id"] == D127_PICK
        volume = gated_client.get(f"/volumes/{D127_VOLUME}", timeout=60.0).json()
        assert volume["paired"] is True, "the payload still calls the volume CV only"
        with db.cursor() as cur:
            cur.execute(
                "select gcd_series_id, method from volume_crosswalk "
                "where cv_volume_id = %s and orphaned_at is null",
                (D127_VOLUME,),
            )
            assert cur.fetchall() == [(D127_PICK, "manual")]
            cur.execute(
                "select count(*) from issue_crosswalk where orphaned_at is null "
                "and cv_issue_id in (select cv_issue_id from cv.issue "
                "where cv_volume_id = %s)",
                (D127_VOLUME,),
            )
            assert cur.fetchone()[0] == len(D127_ISSUES)
            cur.execute(
                "select gcd_issue_id from canonical_issue where cv_issue_id = %s",
                (D127_ISSUES[0][0],),
            )
            assert cur.fetchone()[0] is not None, "the pick left a cv-only issue"
    finally:
        d127_cleanup(db)
    assert request_log_count(db) == mark, "a pairing pick spent ComicVine budget"
