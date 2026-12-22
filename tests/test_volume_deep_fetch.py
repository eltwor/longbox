"""D14 done-check: a volume's issue pages, fetched from the UI, and the copy they carry."""

from __future__ import annotations

import os
from collections.abc import Iterator

import fetches
import httpx
import psycopg
import pytest

from support import ROOT, jsdom

SECRET = "d14-deep-fetch-secret"

#: A real two-issue shelf volume, with neither of its issue pages stored yet.
VOLUME = 176896
VOLUME_NAME = "Batman: Bad Seeds - Gotham Central"
#: cv 1192025 -> canonical 2405 (#1, the fixture gives it a deck);
#: cv 1196600 -> canonical 2406 (#2, the fixture gives it only a HTML description).
ISSUE_ONE_CV, ISSUE_ONE = 1192025, 2405
ISSUE_TWO_CV, ISSUE_TWO = 1196600, 2406
ISSUE_ONE_DECK = (
    "A body in the Gotham streets pulls two detectives into a case nobody wants."
)
#: The fallback, after the tags go and the entity comes back.
ISSUE_TWO_SUMMARY = (
    "Rain falls on a city that will not answer, & the second part of the story runs "
    "to its end."
)
VOLUME_DECK = (
    "Two detectives, one body, and a precinct that would rather not look."
)
RECORDED = ROOT / "fixtures" / "comicvine" / "issue-detail-sample.json"
BUDGET_ENDPOINT = "d14-test-budget"


SERVER_SECRET = SECRET
SERVER_ENV = {"LONGBOX_CV_RECORDED_ISSUES": str(RECORDED)}


def issue_pages(db: psycopg.Connection) -> set[int]:
    with db.cursor() as cur:
        cur.execute(
            "select target_id from cv.credit_fetch where kind = 'issue' "
            "and target_id = any(%s)",
            ([ISSUE_ONE_CV, ISSUE_TWO_CV],),
        )
        return {row[0] for row in cur.fetchall()}


def unfetched(db: psycopg.Connection) -> int:
    """One queue entry per issue of the volume with no stored page."""
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.issue i "
            "where i.cv_volume_id = %s and not exists ("
            "  select 1 from cv.credit_fetch f "
            "  where f.kind = 'issue' and f.target_id = i.cv_issue_id)",
            (VOLUME,),
        )
        return cur.fetchone()[0]


def request_log_count(db: psycopg.Connection) -> int:
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return cur.fetchone()[0]


def copy_of(db: psycopg.Connection, cv_issue_id: int) -> tuple[str | None, str | None]:
    with db.cursor() as cur:
        cur.execute(
            "select deck, description from cv.issue where cv_issue_id = %s",
            (cv_issue_id,),
        )
        return cur.fetchone()


def clear_pages(db: psycopg.Connection) -> None:
    """Put the volume back in the state the plan describes: nothing stored."""
    with db.cursor() as cur:
        cur.execute(
            "delete from cv.credit_fetch where kind = 'issue' and target_id = any(%s)",
            ([ISSUE_ONE_CV, ISSUE_TWO_CV],),
        )
        cur.execute(
            "update cv.issue set deck = null, description = null "
            "where cv_issue_id = any(%s)",
            ([ISSUE_ONE_CV, ISSUE_TWO_CV],),
        )
    db.commit()


@pytest.fixture(scope="module", autouse=True)
def restored(db: psycopg.Connection) -> Iterator[None]:
    """Snapshot the four non-user facts this module touches, then put them back."""
    before_pages = issue_pages(db)
    before_one = copy_of(db, ISSUE_ONE_CV)
    before_two = copy_of(db, ISSUE_TWO_CV)
    with db.cursor() as cur:
        cur.execute(
            "select deck from cv.catalog_volume where cv_volume_id = %s", (VOLUME,)
        )
        row = cur.fetchone()
        before_catalog_deck = row[0] if row is not None else None
        cur.execute("select count(*) from user_issue_read")
        before_reads = cur.fetchone()[0]

    # The volume page's deck is the catalogue's; the live row has none, so the test
    # seeds one rather than depending on a 36-in-9,735 coincidence.
    with db.cursor() as cur:
        cur.execute(
            "update cv.catalog_volume set deck = %s where cv_volume_id = %s",
            (VOLUME_DECK, VOLUME),
        )
    db.commit()
    clear_pages(db)

    yield

    with db.cursor() as cur:
        cur.execute(
            "update cv.catalog_volume set deck = %s where cv_volume_id = %s",
            (before_catalog_deck, VOLUME),
        )
        cur.execute("delete from cv.request_log where endpoint = %s", (BUDGET_ENDPOINT,))
        cur.execute(
            "delete from cv.credit_fetch where kind = 'issue' and target_id = any(%s)",
            ([ISSUE_ONE_CV, ISSUE_TWO_CV],),
        )
        for cv_issue_id in (ISSUE_ONE_CV, ISSUE_TWO_CV):
            deck, description = (
                before_one if cv_issue_id == ISSUE_ONE_CV else before_two
            )
            cur.execute(
                "update cv.issue set deck = %s, description = %s where cv_issue_id = %s",
                (deck, description, cv_issue_id),
            )
        if before_pages:
            cur.execute(
                "insert into cv.credit_fetch (kind, target_id, credits) "
                "select 'issue', unnest(%s::bigint[]), 0 on conflict do nothing",
                (list(before_pages),),
            )
        cur.execute("select count(*) from user_issue_read")
        assert cur.fetchone()[0] == before_reads, "the test wrote a read mark"
    db.commit()


def test_the_plan_is_the_volumes_unfetched_issues(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    expected = unfetched(db)
    assert expected == 2, f"the fixture covers two issues, the plan says {expected}"
    log_before = request_log_count(db)

    # D43: the request answers with the plan and the pass runs off it, so the rows
    # land a moment later — the wait is the same `/fetches/status` the page polls.
    plan, job = fetches.post_and_wait(client, f"/volumes/{VOLUME}/deep-fetch")
    assert plan["planned_calls"] == expected
    assert plan["queued"] is True
    assert plan["reason"] is None
    assert job is not None
    assert job["state"] == "done"
    assert (job["total"], job["done"], job["fetched"]) == (expected, expected, expected)

    # The run stored both pages, so the queue is empty and a second click plans
    # nothing: the proof lives in cv.credit_fetch, not in a queue table.
    assert issue_pages(db) == {ISSUE_ONE_CV, ISSUE_TWO_CV}
    assert unfetched(db) == 0
    again = client.post(f"/volumes/{VOLUME}/deep-fetch").json()
    # D144: with no issue left to fetch no pass runs, and no volume-pairing step
    # with it, so `pairing` answers None.
    assert again == {
        "planned_calls": 0,
        "queued": False,
        "reason": "every issue of this volume has detail stored",
        "pairing": None,
    }
    # A recorded run keeps its calls in memory: the live budget is untouched.
    assert request_log_count(db) == log_before


def test_the_stored_copy_reaches_the_pages(client: httpx.Client, db: psycopg.Connection) -> None:
    # The deck is what the fixture's issue page said, and it wins over the
    # description sitting on the same page.
    one = client.get(f"/issues/{ISSUE_ONE}/detail").json()
    assert one["summary"] == ISSUE_ONE_DECK
    # The second issue has no deck, so the HTML description is used: tags gone,
    # the entity back, the whitespace collapsed.
    two = client.get(f"/issues/{ISSUE_TWO}/detail").json()
    assert two["summary"] == ISSUE_TWO_SUMMARY
    assert "<" not in two["summary"]

    log_before = request_log_count(db)
    page = client.get(f"/volumes/{VOLUME}/page").json()
    assert page["header"]["deck"] == VOLUME_DECK
    assert page["header"]["name"] == VOLUME_NAME
    # Rendering is local: a page view never logs a ComicVine request.
    assert request_log_count(db) == log_before


def test_the_rolling_hour_refuses_the_pass(
    server: str, client: httpx.Client, db: psycopg.Connection
) -> None:
    """A refusal is a 202 with a reason, not an error, and it writes nothing."""
    clear_pages(db)
    expected = unfetched(db)
    assert expected == 2

    # Fill the rolling hour the way a long fetch would: 200 logged requests.
    with db.cursor() as cur:
        cur.execute(
            "insert into cv.request_log (endpoint, status) "
            "select %s, 200 from generate_series(1, 200)",
            (BUDGET_ENDPOINT,),
        )
    db.commit()
    try:
        response = client.post(f"/volumes/{VOLUME}/deep-fetch")
        assert response.status_code == 202
        plan = response.json()
        assert plan["planned_calls"] == expected
        assert plan["queued"] is False
        assert "rolling hour" in plan["reason"]
        # Nothing was stored and nothing was spent.
        assert issue_pages(db) == set()
        assert copy_of(db, ISSUE_ONE_CV) == (None, None)
    finally:
        with db.cursor() as cur:
            cur.execute(
                "delete from cv.request_log where endpoint = %s", (BUDGET_ENDPOINT,)
            )
        db.commit()


def test_the_route_needs_the_session_and_knows_its_volumes(server: str) -> None:
    # M27: no cookie, no answer. The token header is the same credential.
    assert httpx.post(f"{server}/volumes/{VOLUME}/deep-fetch", timeout=30.0).status_code == 401
    assert (
        httpx.post(
            f"{server}/volumes/999999999/deep-fetch",
            timeout=30.0,
            headers={"X-Longbox-Token": _token_from_env(server)},
        ).status_code
        == 404
    )


def _token_from_env(server: str) -> str:
    with httpx.Client(base_url=server, timeout=30.0) as http:
        response = http.post("/session", json={"secret": SECRET})
        assert response.status_code == 200, response.text
        return str(response.cookies.get("longbox_session") or "")


def test_the_page_prints_both_decks(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The real VolumeView and IssueView in jsdom, against this server."""
    # Put the copy back if the refusal test cleared it, then read it back through
    # the API the page will use.
    if unfetched(db):
        plan, _ = fetches.post_and_wait(client, f"/volumes/{VOLUME}/deep-fetch")
        assert plan["queued"] is True
    assert client.get(f"/issues/{ISSUE_ONE}/detail").json()["summary"] == ISSUE_ONE_DECK

    token = ""
    for cookie in client.cookies.jar:
        if cookie.name == "longbox_session":
            token = str(cookie.value)
    assert token, "the session response set no token"

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": token,
            "LONGBOX_TEST_VOLUME": str(VOLUME),
            "LONGBOX_TEST_VOLUME_NAME": VOLUME_NAME,
            "LONGBOX_TEST_DECK": VOLUME_DECK,
            "LONGBOX_TEST_ISSUE": str(ISSUE_ONE),
            "LONGBOX_TEST_ISSUE_DECK": ISSUE_ONE_DECK,
        }
    )
    result = jsdom("src/deep_fetch.test.tsx", env=env, timeout=600)
    assert result.returncode == 0, result.stdout + result.stderr
