"""D4 done-check: a 716-issue volume opens as a page, not a wall."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from collections.abc import Iterator
from datetime import date

import httpx
import psycopg
import pytest
from longbox.character_stats import characters_on, drift, refresh_reads
from gcd_pairing_fixture import DerivedRestore
from user_state import Touched, load, problems

from support import FRONTEND, token as _token

SECRET = "d4-volume-secret"

#: Batman (1940): 716 fetched issues, 37 read, the volume the claim names.
BATMAN = 796
#: Solo (2011): 12 shelf issues, 2 of them read — small enough to write to.
SMALL = 11239
#: Batman (1940) #2: 57 fetched issues, 39 of them read — the volume that had no
#: Jump group because it fits one row (D89).
SHORT = 42721
#: The edition holding all twelve of Solo's issues.
SMALL_EDITION = 2350

#: D118: a synthetic run, because the owner's case is a shape the real shelf has only
#: once (`#/volumes/3816`) and a test may only write the rows it names. Seven rows, one
#: of each kind the page has to draw:
#:
#: - 9918001-9918003 the dump's run: a canonical row and a GCD identity, no page;
#: - 9918004 a cv-only canonical row, with a fetched issue row and no page;
#: - 9918005 fetched, its page stored;
#: - 9918006 fetched, no page (the pass's job);
#: - 9918007 a fetched issue with no canonical row at all — the union's other half.
D118_VOLUME = 991800
D118_GCD_PUBLISHER = 9918001
D118_GCD_SERIES = 991800000
D118_GCD_ISSUES = (991800001, 991800002, 991800003)
D118_CV_ISSUES = (
    9918001,
    9918002,
    9918003,
    9918004,
    9918005,
    9918006,
    9918007,
)

#: D209: two synthetic unpaired volumes whose names and publisher match nothing in the
#: GCD catalog, so the matcher's verdict for each is ZERO candidates — the shape the
#: pairing modal's "pair by id" row exists for. One is paired through the UI, the other
#: takes the 404 refusal. The issue numbers match no GCD number, so a pair crosswalks
#: the volume row and zero issues, deterministically.
D209_VOLUME = 993826
D209_REFUSAL_VOLUME = 993827
D209_NAME = "D209 Pair By Id Run"
D209_REFUSAL_NAME = "D209 Refusal Run"
D209_PUBLISHER = "D209 Test Press"
D209_ISSUES = (993826001, 993827001)

#: Every user table this page can write, snapshotted and restored.
MARK_TABLES = (
    "user_issue_read",
    "user_series_reading",
    "user_series_favourite",
    "user_series_hidden",
    "user_series_tag",
    # D113: the ongoing override the menu writes.
    "user_series_ongoing",
    "user_edition_owned",
    "user_reading_list",
    "user_reading_list_issue",
    "user_edition_issue",
    "user_edition",
)

#: The word the page's tag input types, from `frontend/src/volume_page.test.tsx`.
TAG_WORD = "d4_check"

#: The page is one aggregate read; a slow one is the failure the claim names.
PAGE_BUDGET_MS = 2_000


SERVER_SECRET = SECRET


def stats_digest(conn: psycopg.Connection) -> tuple[int, str]:
    """character_stats over its value columns, so a stale count cannot hide.

    updated_at is deliberately absent: it is a D97 write timestamp that every
    refresh re-stamps, and the owner accepted that churn as a class. The
    counts are what the cleanup must bring back byte-exact.
    """
    with conn.cursor() as cur:
        cur.execute(
            "select count(*), md5(coalesce(string_agg(t::text, '|' "
            "order by t.canonical_id), '')) from ("
            "select canonical_id, catalog_issues, owned_issues, read_issues,"
            " persona_shelf_issues from character_stats) t"
        )
        return cur.fetchone()


@pytest.fixture(scope="module")
def client(server: str) -> Iterator[httpx.Client]:
    with httpx.Client(base_url=server, timeout=120.0) as http:
        response = http.post("/session", json={"secret": SECRET})
        assert response.status_code == 200, response.text
        assert _token(http), "the session response set no token"
        # The gate is live, so this proves the cookie works before anything else
        # depends on it.
        assert http.get(f"/volumes/{BATMAN}/page").status_code == 200
        yield http


#: The ComicVine ids of the two volumes this file renders. A new `cv.request_log` row
#: naming one of them in a volume/issue fetch is this file spending budget; anything
#: else in the window is the owner's own traffic, which a count cannot tell apart.
WATCHED: set[str] = set()


@pytest.fixture(scope="module", autouse=True)
def restore_user_state(db: psycopg.Connection) -> Iterator[Touched]:
    """Put back the marks this page wrote, and only those (D42).

    T43: the restore re-converges character_stats in the same transaction,
    before the commit — the same D97 maintenance the app's own mark writes
    perform on their own connection — for exactly the touched issues whose
    mark existence the restore changes, and the value-column fingerprint is
    asserted against the module's start so restoration is proven on every
    run. This inlines what user_state.restoring did (snapshot, restore the
    touched keys, assert) because the refresh must share the restore's
    transaction, which restoring's own commit would already have closed.
    """
    with db.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        log_mark = cur.fetchone()[0]
    snapshots = {table: load(db, table) for table in MARK_TABLES}
    touched = Touched(MARK_TABLES)
    touched.arities = {table: len(s.key) for table, s in snapshots.items()}
    stats_before = stats_digest(db)
    try:
        yield touched
    finally:
        with db.cursor() as cur:
            # The marks as the run left them, before the restore: the refresh
            # covers exactly the touched issues whose existence changes.
            read_keys = sorted(touched.keys["user_issue_read"])
            current_ids: set[int] = set()
            if read_keys:
                cur.execute(
                    "select canonical_issue_id from user_issue_read "
                    "where canonical_issue_id = any(%s)",
                    ([key[0] for key in read_keys],),
                )
                current_ids = {row[0] for row in cur.fetchall()}
        for table, keys in touched.keys.items():
            if keys:
                snapshots[table].restore(db, keys)
        restored_ids = {
            key[0]
            for key in touched.keys["user_issue_read"]
            if key in snapshots["user_issue_read"].rows
        }
        # T43: re-converge character_stats in the same transaction as the
        # restore, before the commit (D97) — refresh_reads maps each canonical
        # issue to its gcd issue and recomputes the characters appearing in it.
        refresh_reads(db, sorted(current_ids ^ restored_ids))
        db.commit()
        assert stats_digest(db) == stats_before, (
            "character_stats moved during the module"
        )
    found = problems(db, snapshots, touched)
    assert not found, "; ".join(found)
    with db.cursor() as cur:
        # Marked, not counted: the owner's own --live runs move a count.
        cur.execute("select endpoint from cv.request_log where id > %s", (log_mark,))
        added = [row[0] for row in cur.fetchall()]
    scoped = [endpoint for endpoint in added if "issue/" in endpoint or "volume/" in endpoint]
    offenders = [e for e in scoped if any(value in e for value in WATCHED)]
    assert not offenders, f"the volume page spent ComicVine budget: {offenders}"


def first_unread_range(client: httpx.Client) -> str:
    """The range tab "Next unread" must select, measured from the payload."""
    issues = client.get(f"/volumes/{BATMAN}/page").json()["issues"]

    def counted(number: str) -> int | None:
        return int(number) if re.fullmatch(r"[1-9]\d*", number) else None

    whole = [issue for issue in issues if counted(issue["number"]) is not None]
    rest = [issue for issue in issues if counted(issue["number"]) is None]
    ordered = sorted(whole, key=lambda issue: counted(issue["number"]) or 0) + rest

    index = next((spot for spot, issue in enumerate(ordered) if not issue["read"]), 0)
    chunk = index // 100
    first = ordered[chunk * 100]["number"]
    last = ordered[min(len(ordered) - 1, chunk * 100 + 99)]["number"]
    return f"{first}–{last}"


def _edition_field(page: dict, field: str) -> str:
    """One field of the edition the UI half opens, straight from the payload."""
    for edition in page["editions"]:
        if edition["edition_id"] == SMALL_EDITION:
            return edition[field] or ""
    raise AssertionError(f"edition {SMALL_EDITION} is not in Collected in")


def _range_label(first: str, last: str) -> str:
    """The card's own wording: `#1–#52`, `#7`, or nothing."""
    if not first:
        return ""
    if not last or last == first:
        return f"#{first}"
    return f"#{first}–#{last}"


def vitest(
    files: list[str], env_extra: dict[str, str], *args: str
) -> subprocess.CompletedProcess:
    binary = shutil.which("node")
    assert binary, "node is not installed"
    runner = FRONTEND / "node_modules" / "vitest" / "vitest.mjs"
    assert runner.exists(), "frontend dependencies are not installed; run npm install"
    env = os.environ.copy()
    env["NODE_ENV"] = "test"
    env.update(env_extra)
    return subprocess.run(
        [binary, str(runner), "run", *args, *files],
        cwd=FRONTEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )


def test_the_page_answers_for_seven_hundred_issues_in_one_read(
    client: httpx.Client,
) -> None:
    """One payload, and fast: 716 issues, 639 editions, 427 characters, credits."""
    started = time.monotonic()
    response = client.get(f"/volumes/{BATMAN}/page")
    elapsed_ms = (time.monotonic() - started) * 1000

    assert response.status_code == 200, response.text
    page = response.json()
    header = page["header"]

    assert header["name"] == "Batman"
    assert header["start_year"] == 1940
    assert header["issue_total"] == 716
    assert header["on_shelf"] is True
    assert header["series_id"] is not None
    assert header["read_total"] >= 1
    assert len(page["issues"]) == 716
    # The aggregate carries the sections below the scroller too.
    # D196: this read 2,818 before M18's DC-only slim load, which drops reprint links
    # whose collected edition is not DC-published — the cut M18's own rules describe.
    # Measured 2026-11-29 on the slim database: 639. The claim under test is "the
    # payload carries a large Collected in, not just the first page of it", so the
    # threshold follows the database rather than a number that predated the cut.
    assert page["edition_total"] > 500, page["edition_total"]
    assert len(page["editions"]) == 12
    assert page["characters"], "no character credit for Batman"
    assert {"Writer", "Artist"} & {line["group"] for line in page["creators"]}
    assert header["tag_suggestions"], "no tag suggestions to offer"
    # Editorial roles are credits, not reasons to read: never in a group.
    assert not {line["group"] for line in page["creators"]} - {
        "Writer",
        "Artist",
        "Cover",
        "Other",
    }
    assert elapsed_ms < PAGE_BUDGET_MS, f"the page took {elapsed_ms:.0f} ms"

    assert client.get("/volumes/999999999/page").status_code == 404


def test_the_volume_page_in_the_ui(
    client: httpx.Client,
    db: psycopg.Connection,
    restore_user_state: Touched,
    d209_run: int,
    synthetic_run: None,
) -> None:
    """The real page in jsdom: one range of cards, Next unread, and every section."""
    batman = client.get(f"/volumes/{BATMAN}/page").json()["header"]
    small = client.get(f"/volumes/{SMALL}/page").json()
    series_id = small["header"]["series_id"]
    assert series_id is not None, "Solo is not on the shelf"
    # Every row the page half can write, named before it writes it. "Mark all read"
    # stamps Solo's own issues; Own stays on; Reading, the star and the tag net out.
    restore_user_state.add("user_edition_owned", SMALL_EDITION)
    for table in ("user_series_reading", "user_series_favourite"):
        restore_user_state.add(table, series_id)
    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_issue where canonical_series_id = %s", (series_id,)
        )
        restore_user_state.add_all("user_issue_read", [(row[0],) for row in cur.fetchall()])
        # A tag row is keyed by (series, tag): the page re-sends the list it was given
        # plus its own word, so both the list it started from and the word are named.
        cur.execute(
            "select tag from user_series_tag where canonical_series_id = %s", (series_id,)
        )
        restore_user_state.add_all(
            "user_series_tag",
            [(series_id, row[0]) for row in cur.fetchall()] + [(series_id, TAG_WORD)],
        )
    WATCHED.update(
        {str(SMALL), str(BATMAN), str(SHORT), str(D118_VOLUME), str(D209_VOLUME), str(D209_REFUSAL_VOLUME)}
    )

    env = {
        "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
        "LONGBOX_TEST_TOKEN": _token(client),
        "LONGBOX_TEST_BATMAN": str(BATMAN),
        "LONGBOX_TEST_BATMAN_NAME": batman["name"],
        "LONGBOX_TEST_BATMAN_ISSUES": str(batman["issue_total"]),
        "LONGBOX_TEST_BATMAN_READS": str(batman["read_total"]),
        "LONGBOX_TEST_BATMAN_CHARACTERS": str(
            client.get(f"/volumes/{BATMAN}/page").json()["character_total"]
        ),
        "LONGBOX_TEST_BATMAN_EDITIONS": str(
            client.get(f"/volumes/{BATMAN}/page").json()["edition_total"]
        ),
        "LONGBOX_TEST_FIRST_UNREAD_RANGE": first_unread_range(client),
        "LONGBOX_TEST_VOLUME": str(SMALL),
        "LONGBOX_TEST_VOLUME_NAME": small["header"]["name"],
        "LONGBOX_TEST_SERIES": str(small["header"]["series_id"]),
        "LONGBOX_TEST_VOLUME_ISSUES": str(small["header"]["issue_total"]),
        "LONGBOX_TEST_VOLUME_READS": str(small["header"]["read_total"]),
        # D89: the fifty-seven issue volume, the page that had no jump controls.
        "LONGBOX_TEST_SHORT": str(SHORT),
        "LONGBOX_TEST_EDITION": str(SMALL_EDITION),
        "LONGBOX_TEST_EDITION_NAME": next(
            (
                edition["name"]
                for edition in small["editions"]
                if edition["edition_id"] == SMALL_EDITION
            ),
            "",
        ),
        # D36: the two facts the card gained, read from the payload the page gets
        # rather than spelled here, so a relabelled or re-ranged book moves both.
        "LONGBOX_TEST_EDITION_KIND": _edition_field(small, "kind_label"),
        "LONGBOX_TEST_EDITION_RANGE": _range_label(
            _edition_field(small, "first_number"),
            _edition_field(small, "last_number"),
        ),
        # D208: the synthetic run, whose seventh issue has no canonical row —
        # the null-checkbox pin's fixture.
        "LONGBOX_TEST_D208_VOLUME": str(D118_VOLUME),
        "LONGBOX_TEST_D208_NAME": "Synthetic Run",
        "LONGBOX_TEST_D208_ISSUES": "7",
        "LONGBOX_TEST_D208_SELECTABLE": "6",
        "LONGBOX_TEST_D208_NULL_CV_ISSUE": str(D118_CV_ISSUES[6]),
        # D209: the two zero-candidate volumes and the catalog series id the by-id
        # pin pairs by — outside the computed candidates by construction.
        "LONGBOX_TEST_D209_VOLUME": str(D209_VOLUME),
        "LONGBOX_TEST_D209_NAME": D209_NAME,
        "LONGBOX_TEST_D209_REFUSAL_VOLUME": str(D209_REFUSAL_VOLUME),
        "LONGBOX_TEST_D209_REFUSAL_NAME": D209_REFUSAL_NAME,
        "LONGBOX_TEST_D209_GCD_ID": str(d209_run),
    }
    # The pure half of the same claim: the range wording, and the card's
    # subtitle fallback, run beside the page (D36).
    # D136: the overflow panel's placement is arithmetic, so it runs beside the page too.
    result = vitest(
        [
            "src/volume_page.test.tsx",
            "src/lib/volume.test.ts",
            "src/overflow_placement.test.ts",
        ],
        env,
    )
    for line in result.stdout.splitlines():
        if "REQUESTS" in line:
            print(line.strip())
    assert result.returncode == 0, result.stdout + result.stderr

#: D153: the canonical id nothing is stored under — the one fixture the refusal test
#: writes against, so the API's 404 is real rather than a stub's.
D153_MISSING = 999_999_999


def test_d153_the_pointer_warms_one_read_and_a_refusal_says_so(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D55's pointer intent and D58's page-level refusal, re-homed from the dead wall."""
    with db.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        log_mark = cur.fetchone()[0]

    result = vitest(
        ["src/volume_page.test.tsx"],
        {
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_VOLUME": str(SMALL),
        },
        "-t",
        "D153",
    )
    render_calls: list[dict] = []
    intent_calls: list[dict] = []
    refusal_calls: list[dict] = []
    hovered: int | None = None
    method = ""
    for line in result.stdout.splitlines():
        if "D153_RENDER_REQUESTS" in line:
            render_calls = json.loads(line.split("D153_RENDER_REQUESTS", 1)[1].strip())
        elif "D153_INTENT_REQUESTS" in line:
            intent_calls = json.loads(line.split("D153_INTENT_REQUESTS", 1)[1].strip())
        elif "D153_REFUSAL_REQUESTS" in line:
            refusal_calls = json.loads(line.split("D153_REFUSAL_REQUESTS", 1)[1].strip())
        elif "D153_INTENT_ISSUE" in line:
            hovered = int(line.split("D153_INTENT_ISSUE", 1)[1].strip())
        elif "D153_REFUSAL_METHOD" in line:
            method = line.split("D153_REFUSAL_METHOD", 1)[1].strip()
    for line in result.stdout.splitlines():
        if "D153_" in line:
            print(line.strip()[:400])
    assert result.returncode == 0, result.stdout + result.stderr
    assert hovered is not None, "the intent test did not report the card it hovered"
    assert render_calls, "the intent test did not report the page's plain render"
    assert refusal_calls, "the refusal test did not report its calls"

    def warms(calls: list[dict]) -> list[dict]:
        return [
            call
            for call in calls
            if call["method"] == "GET" and call["url"].endswith("/detail")
        ]

    # D55, first half: on its own the page reads the catalogue, and no issue page. A
    # page that warmed a hundred cards on load would fail here, which is the point.
    assert not warms(render_calls), (
        "the page read an issue page before it was asked to: "
        + str([call["url"] for call in warms(render_calls)])
    )
    assert all(call["method"] == "GET" for call in render_calls), (
        "the page wrote something before it was asked to"
    )

    # D55, second half: one rest on one card is one GET, for that card's address.
    warmed = warms(intent_calls)
    assert len(warmed) == 1, f"the rest bought {len(warmed)} issue reads: {warmed}"
    assert warmed[0]["url"].endswith(f"/issues/{hovered}/detail"), warmed[0]["url"]

    # D58: the refusal is the server's own — one write, answered 404 — on the id the
    # spec re-pointed at the wire. The visible half is the spec's; this is the traffic.
    # The verb is the card's own state (`PUT` for a mark, `DELETE` for an unmark), so the
    # spec names it and this asserts the write went out exactly once under that name.
    assert method in {"PUT", "DELETE"}, f"the refusal test reported no verb: {method!r}"
    writes = [
        call
        for call in refusal_calls
        if call["method"] == method and call["url"].endswith(f"/issues/{D153_MISSING}/read")
    ]
    assert len(writes) == 1, f"the refused press sent {writes}"
    assert writes[0]["status"] == 404, writes[0]

    with db.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        assert cur.fetchone()[0] == log_mark, "a warm and a refusal spent ComicVine budget"


def test_d113_the_ongoing_override_wins_over_the_catalogue(
    client: httpx.Client, db: psycopg.Connection, restore_user_state: Touched
) -> None:
    """D113: the owner's on/off is a row, and it is what the page prints."""
    page = client.get(f"/volumes/{SMALL}/page").json()["header"]
    series_id = page["series_id"]
    assert series_id is not None, "Solo has no series to hang the flag on"
    # Named before the first assertion, not after: a row an earlier run left behind
    # fails the baseline check, and a teardown that only learns the key on the way to
    # the write would then leave it there for the next run.
    restore_user_state.add("user_series_ongoing", series_id)

    # The computed answer, from the catalogue: a closed run, no override.
    assert page["ongoing"] is False
    assert page["ongoing_override"] is None

    wrote = client.put(f"/series/{series_id}/ongoing", json={"ongoing": True})
    assert wrote.status_code == 200, wrote.text
    assert wrote.json() == {
        "canonical_series_id": series_id,
        "ongoing": True,
        "override": True,
    }

    with db.cursor() as cur:
        cur.execute(
            "select ongoing from user_series_ongoing where canonical_series_id = %s",
            (series_id,),
        )
        assert cur.fetchone() == (True,), "the override was not written"

    after = client.get(f"/volumes/{SMALL}/page").json()["header"]
    assert after["ongoing"] is True, "the page still prints the catalogue's flag"
    assert after["ongoing_override"] is True

    # The other direction is the same route.
    flipped = client.put(f"/series/{series_id}/ongoing", json={"ongoing": False})
    assert flipped.json()["ongoing"] is False
    assert flipped.json()["override"] is False
    assert client.get(f"/volumes/{SMALL}/page").json()["header"]["ongoing"] is False

    # `null` in the body and the DELETE mean one thing: no override, ask the catalogue.
    client.put(f"/series/{series_id}/ongoing", json={"ongoing": True})
    cleared = client.put(f"/series/{series_id}/ongoing", json={"ongoing": None})
    assert cleared.json() == {
        "canonical_series_id": series_id,
        "ongoing": False,
        "override": None,
    }
    client.put(f"/series/{series_id}/ongoing", json={"ongoing": True})
    gone = client.delete(f"/series/{series_id}/ongoing")
    assert gone.json() == {
        "canonical_series_id": series_id,
        "ongoing": False,
        "override": None,
    }
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from user_series_ongoing where canonical_series_id = %s",
            (series_id,),
        )
        assert cur.fetchone() == (0,), "the override row outlived the clear"

    # An unknown series is a 404, not a row against a made-up id.
    assert client.put("/series/999999999/ongoing", json={"ongoing": True}).status_code == 404


def test_d113_the_ongoing_route_needs_the_session_cookie(server: str) -> None:
    """M27: the gate answers for every path but /health."""
    with httpx.Client(base_url=server, timeout=60.0) as anonymous:
        assert anonymous.put("/series/17/ongoing", json={"ongoing": True}).status_code == 401
        assert anonymous.delete("/series/17/ongoing").status_code == 401


def test_d96_both_fetch_jobs_get_a_row() -> None:
    """D96: the volume page's two passes each report how far along they are."""
    source = (FRONTEND / "src" / "VolumeView.tsx").read_text(encoding="utf-8")
    assert '<VolumeJob job={deepJob} scope="deep-fetch"' in source
    assert '<VolumeJob job={refreshJob} scope="refresh"' in source
    # The refresh pass used to say only that it had started. It follows its job now,
    # which is what gives the bar counters and a failure to report.
    assert "const job = await watchFetch(setRefreshJob);" in source
    assert 'flashJob("refresh")' in source
    assert 'flashJob("deep-fetch")' in source


def d118_cleanup(db: psycopg.Connection) -> None:
    with db.cursor() as cur:
        cur.execute(
            "delete from user_issue_read where canonical_issue_id in "
            "(select id from canonical_issue where cv_issue_id = any(%s))",
            (list(D118_CV_ISSUES),),
        )
        cur.execute(
            "delete from cv.credit_fetch where kind = 'issue' and target_id = any(%s)",
            (list(D118_CV_ISSUES),),
        )
        # Keyed on the series, not on the ids: seven rows of one synthetic series are
        # the whole footprint, and a run row that somehow lost its id is still taken
        # back (D118).
        cur.execute(
            "delete from canonical_issue where canonical_series_id in "
            "(select id from canonical_series where cv_volume_id = %s)",
            (D118_VOLUME,),
        )
        cur.execute(
            "delete from cv.issue where cv_issue_id = any(%s)", (list(D118_CV_ISSUES),)
        )
        cur.execute(
            "delete from canonical_series where cv_volume_id = %s", (D118_VOLUME,)
        )
        cur.execute("delete from cv.volume where cv_volume_id = %s", (D118_VOLUME,))
        cur.execute(
            "delete from cv.catalog_volume where cv_volume_id = %s", (D118_VOLUME,)
        )
        cur.execute(
            "delete from gcd.gcd_issue where id = any(%s)", (list(D118_GCD_ISSUES),)
        )
        cur.execute(
            "delete from gcd.gcd_series where id = %s", (D118_GCD_SERIES,)
        )
        cur.execute(
            "delete from gcd.gcd_publisher where id = %s", (D118_GCD_PUBLISHER,)
        )
    db.commit()


@pytest.fixture
def synthetic_run(db: psycopg.Connection) -> Iterator[None]:
    """D118's seven-row run, written and taken back by id."""
    d118_cleanup(db)
    with db.cursor() as cur:
        cur.execute(
            "insert into gcd.gcd_publisher (id, name) values (%s, 'Synthetic D118')",
            (D118_GCD_PUBLISHER,),
        )
        cur.execute(
            "insert into gcd.gcd_series (id, name, publisher_id, year_began) "
            "values (%s, 'Synthetic Run', %s, 1990)",
            (D118_GCD_SERIES, D118_GCD_PUBLISHER),
        )
        for index, issue_id in enumerate(D118_GCD_ISSUES):
            cur.execute(
                "insert into gcd.gcd_issue (id, series_id, number, key_date) "
                "values (%s, %s, %s, %s)",
                (issue_id, D118_GCD_SERIES, str(index + 1), f"199{index}-0{index + 1}-00"),
            )
        cur.execute(
            "insert into cv.volume (cv_volume_id, name, cv_publisher_id, "
            "publisher_name, count_of_issues) values (%s, 'Synthetic Run', 10, "
            "'DC Comics', 7)",
            (D118_VOLUME,),
        )
        # The catalogue record, so the menu has a sentence to print: enriched, seven
        # declared issues, and one page on file.
        cur.execute(
            "insert into cv.catalog_volume (cv_volume_id, name, publisher_name, "
            "start_year, count_of_issues, enriched) values (%s, 'Synthetic Run', "
            "'DC Comics', 1990, 7, true)",
            (D118_VOLUME,),
        )
        cur.execute(
            "insert into canonical_series (cv_volume_id, gcd_series_id, name) "
            "values (%s, %s, 'Synthetic Run') returning id",
            (D118_VOLUME, D118_GCD_SERIES),
        )
        series_id = cur.fetchone()[0]
        # The dump's three, with ComicVine ids and no `cv.issue` row of their own —
        # exactly the shape of `#/volumes/3816`'s 223 un-fetched pages: the id comes
        # from the crosswalk, the page was never asked for.
        cur.execute(
            "insert into canonical_issue (cv_issue_id, gcd_issue_id, "
            "canonical_series_id) values (%s, %s, %s), (%s, %s, %s), (%s, %s, %s)",
            (
                D118_CV_ISSUES[0],
                D118_GCD_ISSUES[0],
                series_id,
                D118_CV_ISSUES[1],
                D118_GCD_ISSUES[1],
                series_id,
                D118_CV_ISSUES[2],
                D118_GCD_ISSUES[2],
                series_id,
            ),
        )
        cur.execute(
            "insert into canonical_issue (cv_issue_id, canonical_series_id) "
            "values (%s, %s), (%s, %s), (%s, %s)",
            (
                D118_CV_ISSUES[3],
                series_id,
                D118_CV_ISSUES[4],
                series_id,
                D118_CV_ISSUES[5],
                series_id,
            ),
        )
        cur.execute(
            "insert into cv.issue (cv_issue_id, cv_volume_id, issue_number) values "
            "(%s, %s, '4'), (%s, %s, '5'), (%s, %s, '6'), (%s, %s, '7')",
            (
                D118_CV_ISSUES[4],
                D118_VOLUME,
                D118_CV_ISSUES[5],
                D118_VOLUME,
                D118_CV_ISSUES[6],
                D118_VOLUME,
                D118_CV_ISSUES[3],
                D118_VOLUME,
            ),
        )
        cur.execute(
            "insert into cv.credit_fetch (kind, target_id) values ('issue', %s)",
            (D118_CV_ISSUES[4],),
        )
    db.commit()
    yield
    d118_cleanup(db)


def d209_cleanup(db: psycopg.Connection) -> None:
    """Remove the D209 fixture rows: a pick writes five tables, not one (as D127's)."""
    db.rollback()
    volumes = [D209_VOLUME, D209_REFUSAL_VOLUME]
    with db.cursor() as cur:
        # The matcher's post-fetch pass gives the seed issues cv-only canonical rows
        # (canonical_series_id null while unpaired), so the delete is keyed on the
        # seed's own cv_issue_ids, not only on the volume's canonical series.
        cur.execute(
            "select id from canonical_issue where cv_issue_id = any(%s)",
            (list(D209_ISSUES),),
        )
        canonical = [int(row[0]) for row in cur.fetchall()]
        cur.execute(
            "select id from canonical_issue where canonical_series_id in "
            "(select id from canonical_series where cv_volume_id = any(%s))",
            (volumes,),
        )
        canonical += [int(row[0]) for row in cur.fetchall()]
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
            "delete from issue_crosswalk where cv_issue_id = any(%s)",
            (list(D209_ISSUES),),
        )
        cur.execute(
            "delete from volume_crosswalk where cv_volume_id = any(%s)", (volumes,)
        )
        cur.execute(
            "delete from volume_pairing where cv_volume_id = any(%s)", (volumes,)
        )
        cur.execute(
            "delete from canonical_series where cv_volume_id = any(%s)", (volumes,)
        )
        cur.execute(
            "delete from cv.issue where cv_issue_id = any(%s)", (list(D209_ISSUES),)
        )
        cur.execute(
            "delete from cv.issue_status where cv_volume_id = any(%s)", (volumes,)
        )
        cur.execute(
            "delete from cv.catalog_volume where cv_volume_id = any(%s)", (volumes,)
        )
    db.commit()


@pytest.fixture
def d209_run(db: psycopg.Connection) -> Iterator[int]:
    """The two zero-candidate volumes (D209), committed so uvicorn can see them.

    A successful by-id pair runs ``after_pairing``, which recomputes the whole
    ``character_stats`` table (T29: the first green D209 run moved every
    ``updated_at``).  ``DerivedRestore`` snapshots every derived table — full
    rows, every timestamp included — before the initial cleanup below, so the
    snapshot predates this fixture's seed, the ``synthetic_run`` seed (this
    fixture is ordered first in the focused test), and every UI write; teardown
    restores only the rows whose values moved, after both synthetic cleanups.
    """
    restoration = DerivedRestore(db)
    d209_cleanup(db)
    with db.cursor() as cur:
        for volume, name, issue in (
            (D209_VOLUME, D209_NAME, D209_ISSUES[0]),
            (D209_REFUSAL_VOLUME, D209_REFUSAL_NAME, D209_ISSUES[1]),
        ):
            cur.execute(
                "insert into cv.catalog_volume "
                "(cv_volume_id, name, publisher_name, start_year, count_of_issues) "
                "values (%s, %s, %s, 2001, 1)",
                (volume, name, D209_PUBLISHER),
            )
            cur.execute(
                "insert into cv.issue (cv_issue_id, cv_volume_id, issue_number) "
                "values (%s, %s, 'D209-1')",
                (issue, volume),
            )
        cur.execute(
            "select s.id from gcd.gcd_series s "
            "where coalesce(s.deleted, 0) = 0 and not exists ("
            "    select 1 from volume_crosswalk vc "
            "    where vc.gcd_series_id = s.id and vc.orphaned_at is null"
            ") order by s.id limit 1"
        )
        gcd_id = int(cur.fetchone()[0])
    db.commit()
    yield gcd_id
    d209_cleanup(db)
    restoration.restore(db)


def test_d118_the_page_lists_the_whole_run_and_its_numbers_agree(
    client: httpx.Client,
    db: psycopg.Connection,
    synthetic_run: None,
) -> None:
    """The owner's case, built: four fetched pages and a card that said 227."""
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        log_before = cur.fetchone()[0]

    page = client.get(f"/volumes/{D118_VOLUME}/page", timeout=60.0)
    assert page.status_code == 200, page.text
    body = page.json()
    issues = body["issues"]

    # Seven rows: three the dump knows, a cv-only row, a stored page, an unfetched
    # issue, and one ComicVine row the crosswalk has not reached.
    assert len(issues) == 7, f"the run lists {len(issues)} rows"
    assert [issue["number"] for issue in issues] == ["1", "2", "3", "4", "5", "6", "7"]
    # The header's denominator is the list, and the shelf count is the same population.
    header = body["header"]
    assert header["issue_total"] == len(issues)
    assert header["shelf_total"] == len(issues)

    stored = [issue for issue in issues if issue["page_stored"]]
    fetchable = [issue for issue in issues if issue["fetchable"]]
    unfetchable = [issue for issue in issues if not issue["fetchable"]]
    assert [issue["number"] for issue in stored] == ["4"]
    # Every row of the run is fetchable: `canonical_issue.cv_issue_id` is NOT NULL, so
    # a shelf issue has its ComicVine id before its page is ever asked for. The id is
    # the page's key, not the page — which is why the dump's three can be fetched now.
    assert [issue["number"] for issue in fetchable] == [
        "1",
        "2",
        "3",
        "4",
        "5",
        "6",
        "7",
    ]
    assert unfetchable == []
    # The cv-only row kept its number and its key; the fetched issue with no canonical
    # row is keyed by the ComicVine id, which is what the page draws it by.
    lone = next(issue for issue in issues if issue["number"] == "6")
    assert lone["canonical_issue_id"] is None
    assert lone["cv_issue_id"] == D118_CV_ISSUES[6]

    # (b) The plan is rows minus stored minus what cannot be fetched — and nothing in
    # this schema can be unfetchable — so it is the queue the deep fetch would plan.
    plan = len([issue for issue in fetchable if not issue["page_stored"]])
    assert plan == 6, f"the page plans {plan} of the run"
    with db.cursor() as cur:
        cur.execute(
            "with run as ("
            "  select ci.cv_issue_id as cv_issue_id from canonical_issue ci "
            "  join canonical_series cs on cs.id = ci.canonical_series_id "
            "  where cs.cv_volume_id = %(volume)s and ci.cv_issue_id is not null "
            "  union "
            "  select i.cv_issue_id from cv.issue i where i.cv_volume_id = %(volume)s"
            ") "
            "select count(*) from run r where not exists ("
            "  select 1 from cv.credit_fetch f "
            "  where f.kind = 'issue' and f.target_id = r.cv_issue_id)",
            {"volume": D118_VOLUME},
        )
        assert cur.fetchone()[0] == plan, "the page's plan and the queue disagree"

    # (c) One sentence for two populations, and it is the menu's now: D120 removed the
    # route's refusal, so the hint describes the state rather than a sentence the route
    # would repeat back. The re-pull itself is pinned in test_volume_pages.py, which
    # runs a server with a recorded transport — this one has none, and a POST here
    # would be a live call.
    state = body["cv_state"]
    assert state["enriched"] is True
    assert state["issues_on_file"] == 1
    assert state["count_of_issues"] == 7
    assert state["refresh_hint"] == "volume record fetched; issue pages 1 of 7 on file"

    # Nothing above spent a call: the run is a read, and the two routes that could
    # spend one (the refresh and the deep fetch) were never asked.
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        assert cur.fetchone()[0] == log_before, "the run spent ComicVine budget"

#: D196: a volume the catalogue does not have — the 404 has to be the real route's.
D196_MISSING = 999_999_998


def test_d196_mark_all_then_unmark_all_gives_the_volume_back(
    client: httpx.Client, db: psycopg.Connection, restore_user_state: Touched
) -> None:
    """D196: the bulk read has a bulk way back, and it is bigger than the click."""
    page = client.get(f"/volumes/{SMALL}/page").json()
    series_id = page["header"]["series_id"]
    assert series_id is not None, "Solo is not on the shelf"
    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_issue where canonical_series_id = %s order by id",
            (series_id,),
        )
        ids = [row[0] for row in cur.fetchall()]
        assert ids, "Solo has no canonical issues to mark"
        restore_user_state.add_all("user_issue_read", [(issue,) for issue in ids])
        cur.execute(
            "select canonical_issue_id, read_at from user_issue_read "
            "where canonical_issue_id = any(%s)",
            (ids,),
        )
        original = dict(cur.fetchall())
        cur.execute("select count(*) from user_issue_read")
        total_before = cur.fetchone()[0]

    # One mark that predates the click: the accidents the owner hit were on volumes
    # that were already read, and a recovery that only undid its own insert would
    # leave the volume exactly as wrong as it was.
    with db.cursor() as cur:
        cur.execute(
            "insert into user_issue_read (canonical_issue_id, read_at) "
            "select id, %s::date from canonical_issue where id = %s "
            "on conflict (canonical_issue_id) do update set read_at = %s::date",
            ("2020-01-02", ids[0], "2020-01-02"),
        )
    # T43: re-converge character_stats in the same transaction (D97) — this
    # direct-SQL seed is a mark write like any app write, and the app refreshes
    # inside every one it commits on its own connection.
    refresh_reads(db, [ids[0]])
    db.commit()
    seeded = len(original) + (0 if ids[0] in original else 1)

    before = client.get(f"/volumes/{SMALL}/page").json()["header"]
    batman = client.get(f"/volumes/{BATMAN}/page").json()["header"]
    assert before["read_total"] == seeded, (before["read_total"], seeded)

    marked = client.post(f"/volumes/{SMALL}/read-all", json={"read_at": "2026-03-04"})
    assert marked.status_code == 200, marked.text
    after_mark = marked.json()
    assert after_mark["marked"] == before["issue_total"] - before["read_total"]
    assert after_mark["read_total"] == after_mark["issue_total"] == before["issue_total"]
    # This is the state the accident happened in: a volume with nothing left to mark.
    at_rest = client.get(f"/volumes/{SMALL}/page").json()["header"]
    assert at_rest["read_total"] == at_rest["issue_total"]

    unmarked = client.delete(f"/volumes/{SMALL}/read-all")
    assert unmarked.status_code == 200, unmarked.text
    result = unmarked.json()
    # The asymmetry is the point. Mark-all *adds* only the marks that were missing;
    # unmark-all *takes* every mark the volume has, so the volume's read line comes
    # back to zero — the whole way back, not just the click that was regretted.
    assert result["unmarked"] == before["issue_total"]
    assert result["read_total"] == 0
    assert result["issue_total"] == before["issue_total"]
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from user_issue_read where canonical_issue_id = any(%s)",
            (ids,),
        )
        assert cur.fetchone()[0] == 0, "the DELETE left marks on the volume it named"
        # ... and nothing outside the volume lost a mark: the owner's other reads
        # are not collateral.
        cur.execute("select count(*) from user_issue_read")
        assert cur.fetchone()[0] == total_before - len(original)

    # The neighbour never moved: a volume-scoped write is scoped.
    assert (
        client.get(f"/volumes/{BATMAN}/page").json()["header"]["read_total"]
        == batman["read_total"]
    )
    # ... and the second DELETE has nothing to take, which is an answer, not an error.
    again = client.delete(f"/volumes/{SMALL}/read-all")
    assert again.status_code == 200
    assert again.json() == {
        "unmarked": 0,
        "read_total": 0,
        "issue_total": before["issue_total"],
    }

    # An unknown volume is a 404 on the same path the POST answers 404 on.
    missing = client.delete(f"/volumes/{D196_MISSING}/read-all")
    assert missing.status_code == 404, missing.text
    assert client.post(f"/volumes/{D196_MISSING}/read-all").status_code == 404

    # Put back the marks that were here, with their own dates.
    with db.cursor() as cur:
        for issue_id, read_at in original.items():
            cur.execute(
                "insert into user_issue_read (canonical_issue_id, read_at) "
                "values (%s, %s) on conflict (canonical_issue_id) do nothing",
                (issue_id, read_at),
            )
    # T43: same re-convergence for this direct-SQL restore (D97) — without it
    # read_issues stays at the value the app last computed with the marks absent.
    refresh_reads(db, sorted(original))
    db.commit()
    assert (
        client.get(f"/volumes/{SMALL}/page").json()["header"]["read_total"]
        == len(original)
    )


#: D208: a volume the catalogue does not have — the 404 has to be the real route's.
D208_MISSING = 999_999_997


def test_d208_mark_selected_read_on_one_date(
    client: httpx.Client, db: psycopg.Connection, restore_user_state: Touched
) -> None:
    """D208: the table's checkboxes mark exactly the rows they name, on one date."""
    page = client.get(f"/volumes/{SMALL}/page").json()
    series_id = page["header"]["series_id"]
    assert series_id is not None, "Solo is not on the shelf"
    with db.cursor() as cur:
        cur.execute(
            "select ci.id, r.read_at from canonical_issue ci "
            "left join user_issue_read r on r.canonical_issue_id = ci.id "
            "where ci.canonical_series_id = %s order by ci.id",
            (series_id,),
        )
        rows = cur.fetchall()
        ids = [row[0] for row in rows]
        original = {row[0]: row[1] for row in rows if row[1] is not None}
        assert 0 < len(original) < len(ids), "Solo needs both read and unread rows"
        restore_user_state.add_all("user_issue_read", [(issue,) for issue in ids])

        # A canonical issue of ANOTHER volume, currently unread: the bar sends what
        # the table shows, and the volume scoping is the server's to keep.
        cur.execute(
            "select id from canonical_series where cv_volume_id = %s", (BATMAN,)
        )
        batman_series = cur.fetchone()[0]
        cur.execute(
            "select ci.id from canonical_issue ci "
            "where ci.canonical_series_id = %s and not exists ("
            "    select 1 from user_issue_read r where r.canonical_issue_id = ci.id"
            ") order by ci.id limit 1",
            (batman_series,),
        )
        foreign = cur.fetchone()[0]

    unread = [issue for issue in ids if issue not in original]
    already = min(original)
    selection = unread[:3] + [already, foreign]
    before = page["header"]
    # D97's pin is relative: an earlier test in this file re-inserts marks straight
    # into the table without a recount, so the copy may carry drift before this
    # route runs. What read_selected must not do is add to it — and the characters
    # on the newly marked issues must read consistent outright.
    drift_before = drift(db)

    response = client.post(
        f"/volumes/{SMALL}/read",
        json={"issue_ids": selection, "read_at": "2026-03-05"},
    )
    assert response.status_code == 200, response.text
    result = response.json()
    # Only the three unread, in-volume ids were marked: the already-read one kept
    # its mark, and the foreign one was ignored.
    assert result["marked"] == 3, result
    assert result["issue_total"] == before["issue_total"], result
    assert result["read_total"] == before["read_total"] + 3, result

    with db.cursor() as cur:
        cur.execute(
            "select canonical_issue_id, read_at from user_issue_read "
            "where canonical_issue_id = any(%s)",
            (selection,),
        )
        marks = dict(cur.fetchall())
    for issue in unread[:3]:
        assert marks[issue] == date(2026, 3, 5), (issue, marks.get(issue))
    # An existing mark keeps its own date — the reader picked a subset and a day,
    # not a rewrite of the volume's history.
    assert marks[already] == original[already]
    assert foreign not in marks, "an id from another volume was marked"

    # The page's own header agrees with the route's count.
    after = client.get(f"/volumes/{SMALL}/page").json()["header"]
    assert after["read_total"] == before["read_total"] + 3

    # D97: the recount ran in the same transaction. The pin is the characters on
    # the newly marked issues reading consistent outright (Solo's issues carry
    # 251 characters, so a missing recount would show here); the whole-table drift
    # may only move down, because an earlier test in this file re-inserts marks
    # without a recount and my recount can repair rows it left stale.
    with db.cursor() as cur:
        cur.execute(
            "select gcd_issue_id from canonical_issue where id = any(%s)",
            (unread[:3],),
        )
        gcd_ids = [row[0] for row in cur.fetchall() if row[0] is not None]
    touched = characters_on(db, gcd_ids)
    assert touched, "the D97 pin is vacuous: no character appears on the marked issues"
    with db.cursor() as cur:
        cur.execute(
            "select s.canonical_id from character_stats s "
            "join (select vi.canonical_id, count(*) filter (where vi.read) as read_issues "
            "        from v_character_issue vi group by vi.canonical_id) t "
            "  on t.canonical_id = s.canonical_id "
            "where s.canonical_id = any(%s) and s.read_issues <> t.read_issues",
            (touched,),
        )
        assert cur.fetchall() == [], "read_selected left a touched character stale"
    assert drift(db).changed <= drift_before.changed, (
        "read_selected added drift to character_stats"
    )

    # An unknown volume is a 404 on the new route, as on read-all's.
    missing = client.post(
        f"/volumes/{D208_MISSING}/read",
        json={"issue_ids": [ids[0]], "read_at": None},
    )
    assert missing.status_code == 404, missing.text

    # Put the marks back to how they were: the three inserts leave, the original
    # marks stay.
    with db.cursor() as cur:
        cur.execute(
            "delete from user_issue_read where canonical_issue_id = any(%s)",
            (unread[:3],),
        )
    # T43: re-converge character_stats in the same transaction (D97) for the
    # three deleted marks.
    refresh_reads(db, unread[:3])
    db.commit()
    assert (
        client.get(f"/volumes/{SMALL}/page").json()["header"]["read_total"]
        == len(original)
    )


def test_d209_a_pair_by_an_id_outside_the_computed_candidates_writes_a_manual_crosswalk(
    client: httpx.Client, db: psycopg.Connection, d209_run: int
) -> None:
    """D209's backend pin: the pairing modal's by-id row relies on the catalog fallback."""
    with db.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        log_mark = cur.fetchone()[0]

    blind = client.post(f"/volumes/{D209_VOLUME}/pair")
    assert blind.status_code == 200, blind.text
    assert blind.json()["paired"] is False
    listed = client.get(f"/volumes/{D209_VOLUME}/pairing").json()
    candidate_ids = {c["gcd_series_id"] for c in listed["candidates"]}
    assert d209_run not in candidate_ids, "the pin's id must be outside the computed candidates"

    picked = client.post(
        f"/volumes/{D209_VOLUME}/pair", json={"gcd_series_id": d209_run}
    )
    assert picked.status_code == 200, picked.text
    result = picked.json()
    assert result["volume_paired"] is True
    assert result["decision"] == "manual"
    assert result["gcd_series_id"] == d209_run

    after = client.get(f"/volumes/{D209_VOLUME}/pairing").json()
    assert after["paired"] is True
    assert after["decision"] == "manual"
    assert after["gcd_series_id"] == d209_run
    with db.cursor() as cur:
        cur.execute(
            "select gcd_series_id, method from volume_crosswalk "
            "where cv_volume_id = %s and orphaned_at is null",
            (D209_VOLUME,),
        )
        assert cur.fetchall() == [(d209_run, "manual")]
        cur.execute("select endpoint from cv.request_log where id > %s", (log_mark,))
        assert cur.fetchall() == [], "a by-id pairing pick spent ComicVine budget"
