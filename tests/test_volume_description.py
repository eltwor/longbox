"""D44 done-check: what a volume has fetched, and the line it prints."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest

from support import BACKEND, ROOT, database_url, free_port, jsdom, read_log


from longbox.api.descriptions import (
    PROSE_CHARS,
    effective_prose,
    first_paragraph,
)

SECRET = "d44-volume-description-secret"

#: conftest's `client` signs in with this, and this file's own fixture
#: builds the server with it.
SERVER_SECRET = SECRET

#: The owner's case: never enriched, fifteen issues fetched of fifteen, one series.
VOLUME = 166619
SERIES = 85
#: A volume with a way to go: 57 issues on file of 60.
PARTIAL = 42594
#: A volume the pass already reached: three issues, all three of them detailed.
DETAILED = 6166
#: T34: a finished run with no details on file — an enriched catalogue row with no
#: deck and no description, three of three issue pages stored ('Teen Titans', on
#: shelf with a series, unreferenced in tests/ and frontend/src/).
NO_DETAILS_FINISHED = 176699
UNKNOWN_SERIES = 999_999_999

FIRST_PARAGRAPH = "The first paragraph says what the run is & who makes it."
SECOND_PARAGRAPH = "SECOND-PARAGRAPH-SENTENCE the page must never print."
#: The deck, which the description outranks while it exists.
DECK = "The one-line deck, which the paragraph replaces."
OWNER_TEXT = "The owner's own sentence about this run."

RECORDED_DETAIL = {
    "status_code": 1,
    "error": "OK",
    "results": {
        "id": VOLUME,
        "name": "Batman",
        "count_of_issues": 15,
        "start_year": 2016,
        "date_last_updated": "2026-11-20 10:00:00",
        "image": {
            "medium_url": "https://comicvine.gamespot.com/a/uploads/scale_large/d44.jpg"
        },
        "deck": DECK,
        # Two paragraphs, one escaped tag and one entity: the line is the first only.
        "description": (
            f"<p>The <i>first</i> paragraph says what the run is &amp; who makes it.</p>"
            f"<p>{SECOND_PARAGRAPH}</p>"
        ),
        "publisher": {"id": 10, "name": "DC Comics"},
    },
}


def catalog_state(db: psycopg.Connection, volume: int) -> dict[str, Any]:
    """The catalogue row's columns, so the fixture can put them back by name."""
    with db.cursor() as cur:
        cur.execute("select * from cv.catalog_volume where cv_volume_id = %s", (volume,))
        row = cur.fetchone()
        if row is None:
            return {}
        names = [column.name for column in cur.description]
    return dict(zip(names, row, strict=True))


#: D118: the issues of a volume's run, as ComicVine ids — the canonical rows of its
#: series, unioned with its fetched `cv.issue` rows. Replicated inside the test from
#: `backend/longbox/api/volumes.py` (RUN_IDS_SQL) so the expectation below is counted
#: from the live tables; the application's own helpers are never called (circular).
RUN_IDS_SQL = """
    select ci.cv_issue_id as cv_issue_id
    from canonical_issue ci
    join canonical_series cs on cs.id = ci.canonical_series_id
    where cs.cv_volume_id = %(volume)s and ci.cv_issue_id is not null
    union
    select i.cv_issue_id
    from cv.issue i
    where i.cv_volume_id = %(volume)s
"""


def expected_state(db: psycopg.Connection, volume: int) -> dict[str, Any]:
    """What `cv_state` must say, counted from the live tables rather than assumed.

    D118: an independent replica of the page's current rules — the whole-run union
    population for the pages on file, the declared-count fallback, and the refresh
    hint — mirroring the application's exact query semantics: both reads go from
    cv.catalog_volume left join cv.volume, so no catalogue row means no state row
    and the list state answers (False, 0, 0).
    """
    with db.cursor() as cur:
        # CV_STATE_SQL semantics (volume_page.py): the catalogue row, left-joined
        # to the stub; no catalogue row means no state row.
        cur.execute(
            "select coalesce(cv.enriched, false),"
            "       nullif(btrim(cv.deck), '') is not null,"
            "       nullif(btrim(cv.description), '') is not null,"
            "       coalesce(cv.count_of_issues, v.count_of_issues)"
            " from cv.catalog_volume cv"
            " left join cv.volume v on v.cv_volume_id = cv.cv_volume_id"
            " where cv.cv_volume_id = %s",
            (volume,),
        )
        state_row = cur.fetchone()
        # issue_list_state semantics (volumes.py): the pages on file counted over
        # the whole run's ids, and the run's own declared count.
        cur.execute(
            f"""
            select coalesce(cv.enriched, false),
                   (select count(*)
                      from ({RUN_IDS_SQL}) r
                      join cv.credit_fetch f
                        on f.kind = 'issue' and f.target_id = r.cv_issue_id),
                   coalesce(cv.count_of_issues, v.count_of_issues, 0)
            from cv.catalog_volume cv
            left join cv.volume v on v.cv_volume_id = cv.cv_volume_id
            where cv.cv_volume_id = %(volume)s
            """,
            {"volume": volume},
        )
        list_row = cur.fetchone()
    # load_volume_page's rules (volume_page.py): no state row means the record is
    # missing and the list state answered (False, 0, 0).
    if list_row is None:
        on_file, run_declared = 0, 0
    else:
        on_file, run_declared = int(list_row[1]), int(list_row[2] or 0)
    if state_row is None:
        enriched = has_deck = has_description = False
        declared = run_declared
    else:
        enriched = bool(state_row[0])
        has_deck = bool(state_row[1])
        has_description = bool(state_row[2])
        # The catalogue's own total, or the run's when it declares none.
        declared = int(state_row[3] or run_declared)
    record = "volume record fetched" if enriched else "volume record missing"
    return {
        "enriched": enriched,
        "has_deck": has_deck,
        "has_description": has_description,
        "issues_on_file": on_file,
        "count_of_issues": declared,
        "refresh_hint": f"{record}; issue pages {on_file} of {declared} on file",
    }


def series_of(db: psycopg.Connection, volume: int) -> int:
    with db.cursor() as cur:
        cur.execute("select id from canonical_series where cv_volume_id = %s", (volume,))
        row = cur.fetchone()
    assert row is not None, f"{volume} has no series"
    return int(row[0])


def log_mark(db: psycopg.Connection) -> int:
    """The newest `cv.request_log` id, so a later read can tell what was added (D42)."""
    with db.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        return int(cur.fetchone()[0])


def volume_calls_since(db: psycopg.Connection, mark: int) -> int:
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.request_log"
            " where id > %s and endpoint like 'volume/%%'",
            (mark,),
        )
        return int(cur.fetchone()[0])


@pytest.fixture(scope="module")
def server() -> Iterator[str]:
    database_url()
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(BACKEND), env.get("PYTHONPATH", "")])
    env["LONGBOX_SESSION_SECRET"] = SECRET
    env["LONGBOX_COOKIE_SECURE"] = "0"
    # No live key, and the volume document replayed: the enrich cannot reach ComicVine.
    env.pop("COMICVINE_API_KEY", None)
    with tempfile.TemporaryDirectory() as folder:
        recorded = Path(folder) / "volume.json"
        recorded.write_text(json.dumps({"pages": [RECORDED_DETAIL]}), encoding="utf-8")
        env["LONGBOX_CV_RECORDED"] = str(recorded)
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
                env={**env, "PATH": os.environ.get("PATH", "")},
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


@pytest.fixture(scope="module", autouse=True)
def described(
    db: psycopg.Connection, client: httpx.Client
) -> Iterator[dict[str, Any]]:
    """Fetch the volume document once, and put every row back exactly as found."""
    before_volume = catalog_state(db, VOLUME)
    with db.cursor() as cur:
        cur.execute(
            "select text from user_series_description where canonical_series_id = %s",
            (SERIES,),
        )
        row = cur.fetchone()
    before_override = row[0] if row is not None else None

    with db.cursor() as cur:
        cur.execute(
            "delete from user_series_description where canonical_series_id = %s",
            (SERIES,),
        )
    db.commit()

    response = client.post(f"/volumes/{VOLUME}/enrich")
    assert response.status_code == 202, response.text
    assert response.json()["queued"] is True, response.text

    yield {"before_volume": before_volume}

    with db.cursor() as cur:
        if before_volume:
            columns = sorted(before_volume)
            assignments = ", ".join(f"{column} = %s" for column in columns)
            cur.execute(
                f"update cv.catalog_volume set {assignments} where cv_volume_id = %s",
                (*(before_volume[column] for column in columns), VOLUME),
            )
        cur.execute(
            "delete from user_series_description where canonical_series_id = %s",
            (SERIES,),
        )
        if before_override is not None:
            cur.execute(
                "insert into user_series_description (canonical_series_id, text)"
                " values (%s, %s)",
                (SERIES, before_override),
            )
    db.commit()


def page(client: httpx.Client, volume: int) -> dict:
    response = client.get(f"/volumes/{volume}/page")
    assert response.status_code == 200, response.text
    return response.json()


def test_the_payload_states_what_has_been_fetched(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """`cv_state` is the live count, not a second opinion about it."""
    for volume in (VOLUME, PARTIAL, DETAILED, NO_DETAILS_FINISHED):
        payload = page(client, volume)
        assert payload["cv_state"] == expected_state(db, volume), volume

    # And the menu states this module rests on really differ, mapped one per volume:
    # (True, True) is VOLUME, whose fetch just ran here (details on file, issue pages
    # already stored) — DETAILED 6166 drifted to enriched-with-copy on accepted data
    # and now shares that state; (True, False) is PARTIAL, a volume with a way to go;
    # (False, True) is NO_DETAILS_FINISHED, a finished run with no details on file.
    fetched = page(client, VOLUME)["cv_state"]
    assert fetched["enriched"] is True and fetched["has_description"] is True
    combos = set()
    for volume in (VOLUME, PARTIAL, DETAILED, NO_DETAILS_FINISHED):
        state = page(client, volume)["cv_state"]
        combos.add(
            (
                state["enriched"] and (state["has_deck"] or state["has_description"]),
                state["count_of_issues"] > 0
                and state["issues_on_file"] >= state["count_of_issues"],
            )
        )
    assert combos == {(True, True), (True, False), (False, True)}, combos


def test_the_first_paragraph_is_the_line_and_nothing_else() -> None:
    """The rule the page prints by, as a function: one <p>, decoded, capped."""
    html = RECORDED_DETAIL["results"]["description"]
    assert first_paragraph(html) == FIRST_PARAGRAPH
    # A document with no <p> is not a paragraph: the deck takes over.
    assert first_paragraph("<div>one slab of text</div>") is None
    assert first_paragraph(None) is None
    # The cap holds, and it cuts on a word.
    long = "<p>" + " ".join(["word"] * 200) + "</p>"
    capped = first_paragraph(long)
    assert capped is not None
    assert len(capped) <= PROSE_CHARS + 1
    assert capped.endswith("…")
    assert "wordword" not in capped
    # Precedence, best first.
    assert effective_prose(OWNER_TEXT, html, DECK) == OWNER_TEXT
    assert effective_prose(None, html, DECK) == FIRST_PARAGRAPH
    assert effective_prose(None, "<div>no paragraph</div>", DECK) == DECK
    assert effective_prose(None, None, None) is None


def test_the_fetch_stored_the_description_and_the_line_prints_it(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The D18 call stores the long copy; the page prints its first paragraph."""
    row = catalog_state(db, VOLUME)
    assert row["description"], "the recorded fetch stored no description"
    assert row["enriched"] is True

    payload = page(client, VOLUME)
    assert payload["header"]["prose"] == FIRST_PARAGRAPH
    # The deck is still in the payload, and is not the line while a paragraph exists.
    assert payload["header"]["deck"] == DECK
    assert SECOND_PARAGRAPH not in payload["header"]["prose"]
    assert "<" not in payload["header"]["prose"]
    assert payload["cv_state"]["has_description"] is True
    # Reading a page spends nothing, and the replay spent nothing live: the recorded
    # transport keeps its calls in memory.
    mark = log_mark(db)
    page(client, VOLUME)
    assert volume_calls_since(db, mark) == 0


def test_the_override_wins_and_clear_hands_the_line_back(client: httpx.Client) -> None:
    state = client.get(f"/series/{SERIES}/description").json()
    assert state == {"canonical_series_id": SERIES, "text": None, "source": "none"}

    written = client.put(f"/series/{SERIES}/description", json={"text": OWNER_TEXT})
    assert written.status_code == 200, written.text
    assert written.json() == {
        "canonical_series_id": SERIES,
        "text": OWNER_TEXT,
        "source": "custom",
    }
    # The line is the owner's words, over the catalogue's paragraph.
    assert page(client, VOLUME)["header"]["prose"] == OWNER_TEXT
    assert client.get(f"/series/{SERIES}/description").json()["text"] == OWNER_TEXT

    # A blank clears it exactly as null does: "no row" and "no override" are one state.
    cleared = client.put(f"/series/{SERIES}/description", json={"text": "   "})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["source"] == "none"
    assert page(client, VOLUME)["header"]["prose"] == FIRST_PARAGRAPH

    client.put(f"/series/{SERIES}/description", json={"text": OWNER_TEXT})
    assert client.put(f"/series/{SERIES}/description", json={"text": None}).status_code == 200
    assert page(client, VOLUME)["header"]["prose"] == FIRST_PARAGRAPH


def test_the_override_refuses_what_it_cannot_store(
    server: str, client: httpx.Client
) -> None:
    """M27 guards the write; an unknown series is a 404; endless words are a 422."""
    with httpx.Client(base_url=server, timeout=60.0) as anonymous:
        assert anonymous.get(f"/series/{SERIES}/description").status_code == 401
        refused = anonymous.put(
            f"/series/{SERIES}/description", json={"text": OWNER_TEXT}
        )
        assert refused.status_code == 401
        assert refused.json() == {"detail": "session token required"}

    assert client.get(f"/series/{UNKNOWN_SERIES}/description").status_code == 404
    assert (
        client.put(
            f"/series/{UNKNOWN_SERIES}/description", json={"text": OWNER_TEXT}
        ).status_code
        == 404
    )
    too_long = client.put(
        f"/series/{SERIES}/description", json={"text": "x" * 2001}
    )
    assert too_long.status_code == 422, too_long.text
    # Nothing was written by any refusal.
    assert client.get(f"/series/{SERIES}/description").json()["source"] == "none"


def test_the_page_prints_the_line_and_the_pencil(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The real VolumeView in jsdom: the menu hints, the prose line, the pencil."""
    menus = []
    for volume in (VOLUME, PARTIAL, DETAILED):
        payload = page(client, volume)
        state = payload["cv_state"]
        details_on_file = state["enriched"] and (
            state["has_deck"] or state["has_description"]
        )
        # D118: the deep-fetch hint and disabled state come from the page's own run
        # rows, not from cv_state. runTotals/deepFetchHint are replicated here as an
        # independent expectation, never called from the application: run is the rows
        # the page draws, on_file the rows whose own page is stored, plan the rows
        # fetchable and not stored (a stored row is never planned). The hint says
        # "no fetchable issue left" when the plan is empty, else "{on_file} of {run}
        # issues on file" with the thousands comma grouping (the app's
        # toLocaleString("en-GB"); Python's f"{n:,}" agrees), and the item is
        # disabled when the plan is empty.
        rows = payload["issues"]
        run = len(rows)
        on_file = sum(1 for row in rows if row["page_stored"])
        plan = sum(1 for row in rows if row["fetchable"] and not row["page_stored"])
        menus.append(
            {
                "id": volume,
                "details_hint": "details on file" if details_on_file else "no details on file",
                "details_disabled": details_on_file,
                "deep_hint": "no fetchable issue left"
                if plan == 0
                else f"{on_file:,} of {run:,} issues on file",
                "deep_disabled": plan == 0,
            }
        )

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
            "LONGBOX_TEST_MENUS": json.dumps(menus),
            "LONGBOX_TEST_VOLUME": str(VOLUME),
            "LONGBOX_TEST_SERIES": str(SERIES),
            "LONGBOX_TEST_PROSE": FIRST_PARAGRAPH,
            "LONGBOX_TEST_SECOND": SECOND_PARAGRAPH,
            "LONGBOX_TEST_OVERRIDE": OWNER_TEXT,
        }
    )
    result = jsdom("src/volume_description.test.tsx", env=env, timeout=900)
    assert result.returncode == 0, result.stdout + result.stderr

    # The page's own writes went through the route: nothing is left over.
    assert client.get(f"/series/{SERIES}/description").json()["source"] == "none"
    assert page(client, VOLUME)["header"]["prose"] == FIRST_PARAGRAPH
