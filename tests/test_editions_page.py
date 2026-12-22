"""D8 done-check: Editions is Owned (master–detail) + Browse (search-first table)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime

import httpx
import psycopg
import pytest
import user_state

from support import FRONTEND, token as _token
from longbox.character_stats import refresh_reads

SECRET = "d8-editions-secret"

# The 52 Omnibus: 52 shelf issues, all of 52 #1-#52, unique display title.
EDITION_ID = 612
EDITION_TITLE = "The 52 Omnibus"
UNKNOWN_ID = 999_999_999

#: The custom books the Owned panel lists whether or not they are owned (D8), so a
#: test that asserts the empty panel has to borrow them.
CUSTOM_TABLES = ("user_edition", "user_edition_issue")

# Every table this milestone can write. Ownership, read marks and custom books are
# user state; the rest of the catalogue is read-only here.
GUARDED = (
    "user_edition_owned",
    "user_edition",
    "user_edition_issue",
    "user_issue_read",
    "canonical_edition",
    "edition_issue",
)


SERVER_SECRET = SECRET
SERVER_DEADLINE = 30.0


@pytest.fixture(scope="module")
def client(server: str):
    with httpx.Client(base_url=server, timeout=180.0) as http:
        response = http.post("/session", json={"secret": SECRET})
        assert response.status_code == 200, response.text
        assert _token(http), "the session response set no token"
        # The gate is live: this fails before anything else depends on the cookie.
        assert http.get("/editions/owned").status_code == 200
        yield http


def digest(conn: psycopg.Connection, table: str, order: str) -> tuple[int, str]:
    with conn.cursor() as cur:
        cur.execute(
            f"select count(*), md5(coalesce(string_agg(t::text, '|' "
            f"order by {order}), '')) from {table} t"
        )
        return cur.fetchone()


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


def snapshot(conn: psycopg.Connection) -> dict[str, tuple[int, str]]:
    return {
        "user_edition_owned": digest(
            conn, "user_edition_owned", "t.canonical_edition_id"
        ),
        "user_edition": digest(conn, "user_edition", "t.id"),
        "user_edition_issue": digest(
            conn, "user_edition_issue", "t.user_edition_id, t.canonical_issue_id"
        ),
        "user_issue_read": digest(conn, "user_issue_read", "t.canonical_issue_id"),
        "canonical_edition": digest(conn, "canonical_edition", "t.id"),
        "edition_issue": digest(
            conn, "edition_issue", "t.canonical_edition_id, t.canonical_issue_id"
        ),
    }


#: The endpoint shapes a selection or book page would leave behind if it went to the
#: API: one volume's detail, one issue's page, a cover or character lookup, a search.
#: The catalogue crawl (`volumes/?field_list=…`) is deliberately absent — it is a
#: Discovery pass's shape, no page in this module can start one, and the owner runs
#: those while these tests run.
WATCHED_ENDPOINTS = ("volume/4050-", "issue/4000-", "search/?", "character/4050-")


def request_log_mark(conn: psycopg.Connection) -> int:
    """The newest log id, so a check names the rows it looks at."""
    with conn.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        return cur.fetchone()[0]


def spent_since(conn: psycopg.Connection, mark: int) -> list[str]:
    """The endpoints logged after `mark` that a page in this module could have caused."""
    with conn.cursor() as cur:
        cur.execute(
            "select endpoint from cv.request_log where id > %s order by id", (mark,)
        )
        endpoints = [row[0] for row in cur.fetchall()]
    return [
        endpoint
        for endpoint in endpoints
        if any(watched in endpoint for watched in WATCHED_ENDPOINTS)
    ]


def owned_rows(conn: psycopg.Connection) -> list[tuple[int, object]]:
    """Ownership as it stands, keyed by the gcd id a rebuild keeps stable."""
    with conn.cursor() as cur:
        cur.execute(
            "select ce.gcd_issue_id, ueo.owned_at"
            " from user_edition_owned ueo"
            " join canonical_edition ce on ce.id = ueo.canonical_edition_id"
            " order by ce.gcd_issue_id"
        )
        return [tuple(row) for row in cur.fetchall()]


def clear_owned(conn: psycopg.Connection) -> None:
    """Start from no ownership, so the counts below are the page's own."""
    with conn.cursor() as cur:
        cur.execute("delete from user_edition_owned")
    conn.commit()


@pytest.fixture()
def borrowed_custom(db):
    """Empty the owner's custom books for one test, and put exactly those rows back."""
    snapshots = {table: user_state.load(db, table) for table in CUSTOM_TABLES}
    try:
        with db.cursor() as cur:
            cur.execute("delete from user_edition_issue")
            cur.execute("delete from user_edition")
        db.commit()
        yield snapshots
    finally:
        for snapshot in snapshots.values():
            snapshot.restore(db, list(snapshot.rows))
        db.commit()


def restore_owned(conn: psycopg.Connection, rows: list[tuple[int, object]]) -> None:
    """Put back the rows this file borrowed the table from."""
    with conn.cursor() as cur:
        cur.execute("delete from user_edition_owned")
        cur.executemany(
            "insert into user_edition_owned (canonical_edition_id, owned_at)"
            " select id, %s from canonical_edition where gcd_issue_id = %s",
            [(owned_at, gcd_issue_id) for gcd_issue_id, owned_at in rows],
        )
    conn.commit()


def remove_custom(conn: psycopg.Connection, names: list[str]) -> None:
    with conn.cursor() as cur:
        cur.execute("delete from user_edition where name = any(%s)", (names,))
    conn.commit()


def shelf_issues(conn: psycopg.Connection, edition_id: int) -> set[int]:
    with conn.cursor() as cur:
        cur.execute(
            "select ei.canonical_issue_id from edition_issue ei "
            "join canonical_issue ci on ci.id = ei.canonical_issue_id "
            "join issue_crosswalk ic on ic.cv_issue_id = ci.cv_issue_id "
            "and ic.orphaned_at is null where ei.canonical_edition_id = %s",
            (edition_id,),
        )
        return {row[0] for row in cur.fetchall()}


def read_issues(conn: psycopg.Connection, edition_id: int) -> set[int]:
    with conn.cursor() as cur:
        cur.execute(
            "select ei.canonical_issue_id from edition_issue ei "
            "join user_issue_read r on r.canonical_issue_id = ei.canonical_issue_id "
            "join canonical_issue ci on ci.id = ei.canonical_issue_id "
            "join issue_crosswalk ic on ic.cv_issue_id = ci.cv_issue_id "
            "and ic.orphaned_at is null where ei.canonical_edition_id = %s",
            (edition_id,),
        )
        return {row[0] for row in cur.fetchall()}


def first_unread_issue(conn: psycopg.Connection, edition_id: int) -> int | None:
    """A shelf issue of the book with no read mark, for the read-check half."""
    unread = shelf_issues(conn, edition_id) - read_issues(conn, edition_id)
    if not unread:
        return None
    with conn.cursor() as cur:
        cur.execute(
            "select ei.canonical_issue_id from edition_issue ei "
            "join canonical_issue ci on ci.id = ei.canonical_issue_id "
            "join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id "
            "join issue_crosswalk ic on ic.cv_issue_id = ci.cv_issue_id "
            "and ic.orphaned_at is null "
            "where ei.canonical_edition_id = %s and ei.canonical_issue_id = any(%s) "
            "order by gi.number, ei.canonical_issue_id limit 1",
            (edition_id, list(unread)),
        )
        row = cur.fetchone()
    return None if row is None else row[0]


def display_title(conn: psycopg.Connection, edition_id: int) -> str:
    with conn.cursor() as cur:
        cur.execute(
            "select display_title from v_edition where edition_id = %s", (edition_id,)
        )
        return cur.fetchone()[0]


def pick_volume(
    conn: psycopg.Connection, edition_id: int
) -> tuple[str, list[int]]:
    """D79's fixture: a volume with two shelf issues the book does not already hold."""
    with conn.cursor() as cur:
        cur.execute(
            """
            with shelf as (
                select ci.id,
                       coalesce(
                           nullif(cs.name, ''),
                           nullif(cv.name, ''),
                           'Unknown series'
                       ) as series_name,
                       coalesce(gi.number, '') as number
                from canonical_issue ci
                join issue_crosswalk ic
                    on ic.cv_issue_id = ci.cv_issue_id and ic.orphaned_at is null
                left join canonical_series cs on cs.id = ci.canonical_series_id
                left join cv.volume cv on cv.cv_volume_id = cs.cv_volume_id
                left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
                where not exists (
                    select 1 from edition_issue ei
                    where ei.canonical_edition_id = %s
                      and ei.canonical_issue_id = ci.id
                )
            )
            select series_name, array_agg(id order by number, id) as ids
            from shelf
            group by series_name
            having count(*) >= 2
            order by count(*) desc, series_name
            limit 1
            """,
            (edition_id,),
        )
        row = cur.fetchone()
    assert row is not None, "the fixture needs a volume with two shelf issues outside the book"
    return str(row[0]), [int(item) for item in row[1][:2]]


def test_the_owned_panel_and_a_books_contents_are_the_database(
    client: httpx.Client, db: psycopg.Connection, borrowed_custom
) -> None:
    owned_digest = digest(db, "user_edition_owned", "t.canonical_edition_id")
    owned = owned_rows(db)
    log_mark = request_log_mark(db)
    shelf = shelf_issues(db, EDITION_ID)
    titles = {
        row[0] for row in _rows(db, "select display_title from v_edition")
    }

    # The owner has a custom book of their own, and the panel lists it whether or not
    # it is owned: borrowed for this test, put back afterwards.
    assert borrowed_custom, "the custom books were not borrowed"
    clear_owned(db)
    try:
        # Nothing is owned now — this file borrowed the tables — so the panel is the
        # two numbers and no rows.
        empty = client.get("/editions/owned").json()
        assert empty["items"] == []
        assert empty["owned_total"] == 0
        # "1,796 touching your shelf": the collections that reprint a shelf issue.
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from canonical_edition e where e.is_collection "
                "and exists (select 1 from edition_issue ei "
                "            join canonical_issue ci on ci.id = ei.canonical_issue_id "
                "            join issue_crosswalk ic on ic.cv_issue_id = ci.cv_issue_id "
                "            and ic.orphaned_at is null "
                "            where ei.canonical_edition_id = e.id)"
            )
            assert empty["shelf_total"] == cur.fetchone()[0]
        assert empty["custom_total"] == 0

        assert client.put(f"/editions/{EDITION_ID}/owned").status_code == 200
        panel = client.get("/editions/owned").json()
        assert panel["owned_total"] == 1
        row = next(item for item in panel["items"] if item["edition_id"] == EDITION_ID)
        assert row["kind"] == "edition"
        assert row["display_title"] == display_title(db, EDITION_ID) == EDITION_TITLE
        assert row["owned"] is True
        # The row's count is read-of-shelf, computed here straight from SQL.
        assert row["issue_count"] == len(shelf)
        assert row["read_issues"] == len(read_issues(db, EDITION_ID))
        assert row["read_issues"] <= row["issue_count"]
        # D12 derives the word from the book: a collection is Omnibus, Compendium or
        # Trade, a single issue keeps its binding, and "Collection" / "Single issue"
        # remain the answers when nothing at all is known.
        assert row["kind_label"] in {
            "Omnibus",
            "Compendium",
            "Trade",
            "Hardcover",
            "Paperback",
            "Squarebound",
            "Stapled",
            "Collection",
            "Single issue",
        }
        # This row is The 52 Omnibus: 52 issues and 1,224 pages, so the title keyword
        # is the only rule that makes it one, and it does.
        assert row["kind_label"] == "Omnibus"
        assert row["subtitle"] and "Collection" in row["subtitle"]

        # The pane: one row per issue, grouped by volume, in reading order.
        contents = client.get(f"/editions/{EDITION_ID}/contents").json()
        assert contents["kind"] == "edition"
        assert contents["display_title"] == EDITION_TITLE
        assert contents["issue_count"] == len(shelf)
        assert contents["read_issues"] == len(read_issues(db, EDITION_ID))
        drawn = [
            issue
            for group in contents["groups"]
            for issue in group["issues"]
        ]
        assert len(drawn) == len(shelf)
        assert {issue["canonical_issue_id"] for issue in drawn} == shelf
        assert all(group["volume_name"] for group in contents["groups"])
        numbers = [issue["number"] for issue in contents["groups"][0]["issues"]]
        assert numbers[:3] == ["1", "2", "3"]
        assert all("read" in issue and "issue_date" in issue for issue in drawn)

        # 404 on both new reads for a book that does not exist.
        assert client.get(f"/editions/{UNKNOWN_ID}/contents").status_code == 404
        assert (
            client.get(f"/user-editions/{UNKNOWN_ID}/contents").status_code == 404
        )
    finally:
        restore_owned(db, owned)

    assert digest(db, "user_edition_owned", "t.canonical_edition_id") == owned_digest
    # Every title the panel could print is unique, which is the view's invariant.
    assert len(titles) == _count(db, "select count(*) from v_edition")
    # Serving the page is a database read, not an API call.
    spent = spent_since(db, log_mark)
    assert not spent, f"serving the page called ComicVine: {spent}"


def test_browse_searches_titles_and_never_dumps_the_catalogue(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    first = client.get("/editions", params={"page_size": 50}).json()
    assert first["page"] == 1
    assert len(first["items"]) == 50
    assert first["total"] == _count(db, "select count(*) from v_edition")
    # The page asks for 50 at a time: 8,587 rows are never one answer.
    assert first["total"] > 1_000

    # The rows carry the unique title, both counts, and the Own flag.
    for item in first["items"]:
        assert item["display_title"] == display_title(db, item["canonical_edition_id"])
        assert item["issue_count"] >= item["shelf_issue_count"] > 0
        assert item["owned"] is False
    assert len({item["display_title"] for item in first["items"]}) == 50

    # A second page shares no row with the first.
    second = client.get("/editions", params={"page_size": 50, "page": 2}).json()
    assert {
        item["canonical_edition_id"] for item in first["items"]
    }.isdisjoint({item["canonical_edition_id"] for item in second["items"]})

    # Search reaches the title, not only the GCD name it was built from: "Vol. 1"
    # is part of a display title and never part of a name.
    volumes = client.get("/editions", params={"q": "vol. 1", "page_size": 100}).json()
    assert volumes["total"] > 0
    assert any(
        "vol. 1" in item["display_title"].lower() for item in volumes["items"]
    )
    assert any(
        "vol. 1" not in item["name"].lower() for item in volumes["items"]
    )

    # The kind select: Collections by default in the UI, and the two halves add up.
    collections = client.get(
        "/editions", params={"collection": "only", "page_size": 1}
    ).json()
    singles = client.get(
        "/editions", params={"collection": "exclude", "page_size": 1}
    ).json()
    assert collections["total"] + singles["total"] == first["total"]
    assert collections["total"] > 1_000

    # Paging past the end is still a well-formed answer; bad pages are 422.
    assert client.get("/editions", params={"page": 10_000}).json()["items"] == []
    for params in ({"page": 0}, {"page_size": 0}, {"page_size": 500}):
        assert client.get("/editions", params=params).status_code == 422


def test_d204_an_unowned_editions_contents_answer_with_its_issues(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D204: GET /editions/{id}/contents needs no ownership — the Browse panel is read-only."""
    listing = client.get("/editions", params={"page_size": 50}).json()
    unowned = [item for item in listing["items"] if not item["owned"]]
    assert unowned, "the first page has no unowned edition to open"
    target = unowned[0]["canonical_edition_id"]
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from user_edition_owned where canonical_edition_id = %s",
            (target,),
        )
        assert cur.fetchone()[0] == 0, "the fixture edition is owned after all"

    response = client.get(f"/editions/{target}/contents")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["edition_id"] == target
    assert payload["kind"] == "edition"
    issues = [issue for group in payload["groups"] for issue in group["issues"]]
    assert issues, "an unowned edition's contents came back empty"
    for issue in issues:
        assert issue["canonical_issue_id"] > 0
        assert isinstance(issue["number"], str)
        assert "cover" in issue and "read" in issue
    # The unknown book is still a 404.
    assert client.get(f"/editions/{UNKNOWN_ID}/contents").status_code == 404


def test_the_page_in_the_ui(client: httpx.Client, db: psycopg.Connection) -> None:
    owned_digest = digest(db, "user_edition_owned", "t.canonical_edition_id")
    owned = owned_rows(db)
    before = snapshot(db)
    stats_before = stats_digest(db)
    log_mark = request_log_mark(db)
    # Edition 612's shelf issues are all read, so borrow one existing read mark for
    # the read-check half: snapshot that exact row (all five columns), delete it
    # before Vitest, and put it back after the UI cleanup. Every other row is left
    # alone.
    read_shelf = sorted(read_issues(db, EDITION_ID))
    assert read_shelf, f"edition {EDITION_ID} has no read shelf issue to borrow"
    borrowed_issue = read_shelf[0]
    borrowed_key = (borrowed_issue,)
    borrowed_rows = user_state.rows_for(db, "user_issue_read", [borrowed_key])
    assert borrowed_rows, (
        f"canonical issue {borrowed_issue} has no read row to borrow"
    )
    with db.cursor() as cur:
        cur.execute("select * from user_issue_read where false")
        read_columns = tuple(description.name for description in cur.description)
    borrowed_read = user_state.Snapshot(
        table="user_issue_read",
        columns=read_columns,
        key=user_state.primary_key(db, "user_issue_read"),
        rows=borrowed_rows,
    )
    unread = borrowed_issue
    # A name unique to this run, so a run that died before teardown cannot confuse
    # the next one.
    stamp = f"{datetime.now():%Y%m%d%H%M%S}-{os.getpid()}"
    custom_name = f"d8-book-{stamp}"
    custom_rename = f"d8-renamed-{stamp}"

    # D79: two shelf issues in one volume outside the book, for the picker's run.
    pick_label, _pick_ids = pick_volume(db, EDITION_ID)
    # The forks this run creates are user_edition rows; only those are deleted.
    books = user_state.load(db, "user_edition")

    # The page half owns and un-owns books of its own and reads the panel from an
    # empty table, so it borrows it: the owner's own marks are put back below.
    clear_owned(db)

    binary = shutil.which("node")
    assert binary, "node is not installed"
    vitest = FRONTEND / "node_modules" / "vitest" / "vitest.mjs"
    assert vitest.exists(), "frontend dependencies are not installed; run npm install"

    try:
        with db.cursor() as cur:
            cur.execute(
                "delete from user_issue_read where canonical_issue_id = %s",
                (borrowed_issue,),
            )
        # T42: re-converge character_stats in the same transaction. The app
        # refreshes inside every read-mark write it commits on its own
        # connection (D97); this direct-SQL write must do the same or
        # read_issues disagrees with the marks.
        refresh_reads(db, [borrowed_issue])
        db.commit()
        env = os.environ.copy()
        env.update(
            {
                "NODE_ENV": "test",
                "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
                "LONGBOX_TEST_TOKEN": _token(client),
                "LONGBOX_TEST_EDITION_ID": str(EDITION_ID),
                "LONGBOX_TEST_EDITION_NAME": EDITION_TITLE,
                "LONGBOX_TEST_EDITION_ISSUES": str(len(shelf_issues(db, EDITION_ID))),
                "LONGBOX_TEST_UNREAD_ISSUE": str(unread or 0),
                "LONGBOX_TEST_CUSTOM_NAME": custom_name,
                "LONGBOX_TEST_CUSTOM_RENAME": custom_rename,
                "LONGBOX_TEST_PICK_LABEL": pick_label,
            }
        )
        result = subprocess.run(
            [
                binary,
                str(vitest),
                "run",
                "src/editions_page.test.tsx",
                "src/lib/editions.test.ts",
            ],
            cwd=FRONTEND,
            env=env,
            capture_output=True,
            text=True,
            timeout=900,
            check=False,
        )
        requests: list[dict] = []
        for line in result.stdout.splitlines():
            if "REQUESTS" in line:
                print(line.strip())
                # D79: three tests log their traffic now, so the logs are merged
                # rather than the last one winning.
                requests.extend(json.loads(line.split("REQUESTS", 1)[1].strip()))
        assert result.returncode == 0, result.stdout + result.stderr

        def hit(method: str, contains: str) -> list[int]:
            return [
                call["status"]
                for call in requests
                if call["method"] == method and contains in call["url"]
            ]

        def ok(method: str, contains: str) -> None:
            """Every call to this route answered 200, and at least one was made."""
            statuses = hit(method, contains)
            assert statuses, f"no {method} {contains} in the run"
            assert set(statuses) == {200}, f"{method} {contains}: {statuses}"

        # Both tabs owned, and every ownership write is the server's 200.
        ok("PUT", f"/editions/{EDITION_ID}/owned")
        ok("DELETE", f"/editions/{EDITION_ID}/owned")
        # The read check wrote and wrote back.
        if unread:
            ok("PUT", f"/issues/{unread}/read")
            ok("DELETE", f"/issues/{unread}/read")
        # The custom book was created, renamed and deleted inline.
        assert any(
            call["method"] == "POST" and call["url"].endswith("/user-editions")
            and call["status"] == 201
            for call in requests
        )
        assert any(
            call["method"] == "PUT" and "/user-editions/" in call["url"]
            and call["status"] == 200
            and custom_rename in (call["body"] or "")
            for call in requests
        )
        assert any(
            call["method"] == "DELETE" and "/user-editions/" in call["url"]
            and call["status"] == 204
            for call in requests
        )
        # D79: the first edit forked the printed book, and the picker's run went as
        # one batched request rather than one per tick.
        assert hit("POST", f"/editions/{EDITION_ID}/fork") == [200]
        assert hit("POST", "/issues/batch") == [200]
        # Not one request went to ComicVine.
        spent = spent_since(db, log_mark)
        assert not spent, f"the page called ComicVine: {spent}"
    finally:
        try:
            restore_owned(db, owned)
            remove_custom(db, [custom_name, custom_rename])
            # D79's forks: the rows this run inserted are named by id against the
            # snapshot, so a book the owner typed in while the file ran is not
            # addressed. Deleting a fork takes its issues with it (cascade) and leaves
            # canonical_edition and edition_issue exactly as they were.
            with db.cursor() as cur:
                cur.execute("select id from user_edition")
                fresh = [(row[0],) for row in cur.fetchall() if (row[0],) not in books.rows]
                if fresh:
                    cur.executemany("delete from user_edition where id = %s", fresh)
            db.commit()
            if unread:
                with db.cursor() as cur:
                    cur.execute(
                        "delete from user_issue_read where canonical_issue_id = %s",
                        (unread,),
                    )
                # T42: same re-convergence for this direct-SQL delete (D97).
                refresh_reads(db, [unread])
                db.commit()
        finally:
            # Put the borrowed read mark back exactly as it was, after the UI's
            # cleanup has removed whatever read row the page wrote.
            borrowed_read.restore(db, [borrowed_key])
            # T42: re-converge character_stats after the marks are restored.
            # The restore is direct SQL, so without this refresh read_issues
            # stays at the value the app last computed with the mark absent
            # (the driver-proven 2026-12-21 hazard).
            refresh_reads(db, [borrowed_issue])
            db.commit()

    after = snapshot(db)
    for table in GUARDED:
        assert after[table] == before[table], f"{table} moved during the run"
    assert stats_digest(db) == stats_before, "character_stats moved during the run"
    assert digest(db, "user_edition_owned", "t.canonical_edition_id") == owned_digest


def _rows(conn: psycopg.Connection, sql: str, params: tuple = ()) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def _count(conn: psycopg.Connection, sql: str, params: tuple = ()) -> int:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()[0]


# ---------------------------------------------------------------------------
# D86: a pairing write fills the compendium, over the wire, with no CLI run.
# ---------------------------------------------------------------------------

#: The fixture the matcher module already owns (D82/D86): a catalogue volume whose
#: whole name and three issues pair the shared synthetic GCD series, and a synthetic
#: edition that reprints those three issues. Imported rather than copied so there is
#: one definition.
from longbox.matching import pairing
from gcd_pairing_fixture import (
    DerivedRestore,
    delete_gcd_pairing_fixture,
    seed_gcd_pairing_fixture,
)
from test_volume_matching import (
    FIXTURE_AUTO_ISSUES,
    FIXTURE_AUTO_NAME,
    FIXTURE_AUTO_PUBLISHER,
    FIXTURE_AUTO_VOLUME,
    FIXTURE_AUTO_YEAR,
    FIXTURE_EDITION_ISSUE,
    FIXTURE_EDITION_SERIES,
    build_fixture_edition,
    build_fixture_volume,
)


def remove_pairing_fixture(db: psycopg.Connection) -> None:
    """Delete every row the D86 test committed, named one by one (D42)."""
    db.rollback()
    with db.cursor() as cur:
        cur.execute(
            "delete from canonical_edition where gcd_issue_id = %s",
            (FIXTURE_EDITION_ISSUE,),
        )
        cur.execute(
            "delete from volume_pairing where cv_volume_id = %s", (FIXTURE_AUTO_VOLUME,)
        )
        cur.execute(
            "delete from issue_crosswalk where cv_issue_id = any(%s)",
            ([issue for issue, _, _ in FIXTURE_AUTO_ISSUES],),
        )
        cur.execute(
            "delete from volume_crosswalk where cv_volume_id = %s",
            (FIXTURE_AUTO_VOLUME,),
        )
        cur.execute(
            "select id from canonical_issue where cv_issue_id = any(%s)",
            ([issue for issue, _, _ in FIXTURE_AUTO_ISSUES],),
        )
        canonical = [row[0] for row in cur.fetchall()]
        if canonical:
            cur.execute(
                "delete from edition_issue where canonical_issue_id = any(%s)",
                (canonical,),
            )
            cur.execute(
                "delete from canonical_issue where id = any(%s)", (canonical,)
            )
        cur.execute(
            "delete from canonical_series where cv_volume_id = %s",
            (FIXTURE_AUTO_VOLUME,),
        )
        cur.execute(
            "delete from cv.issue where cv_volume_id = %s", (FIXTURE_AUTO_VOLUME,)
        )
        cur.execute(
            "delete from cv.catalog_volume where cv_volume_id = %s",
            (FIXTURE_AUTO_VOLUME,),
        )
        cur.execute(
            "delete from gcd.gcd_reprint where target_issue_id = %s",
            (FIXTURE_EDITION_ISSUE,),
        )
        cur.execute(
            "delete from gcd.gcd_issue where id = %s", (FIXTURE_EDITION_ISSUE,)
        )
        cur.execute(
            "delete from gcd.gcd_series where id = %s", (FIXTURE_EDITION_SERIES,)
        )
    delete_gcd_pairing_fixture(db)
    db.commit()


def test_a_pairing_write_fills_the_compendium_without_a_cli_run(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D86 through the wire: pair, commit, GET the contents — no `longbox.editions` run."""
    before = snapshot(db)
    log_mark = request_log_mark(db)
    restoration = DerivedRestore(db)
    try:
        seed_gcd_pairing_fixture(db)
        build_fixture_volume(
            db,
            FIXTURE_AUTO_VOLUME,
            FIXTURE_AUTO_NAME,
            FIXTURE_AUTO_PUBLISHER,
            FIXTURE_AUTO_YEAR,
            FIXTURE_AUTO_ISSUES,
        )
        build_fixture_edition(db)
        db.commit()
        edition_before = _count(
            db,
            "select count(*) from canonical_edition where gcd_issue_id = %s",
            (FIXTURE_EDITION_ISSUE,),
        )
        assert edition_before == 0, "the fixture edition exists before anything paired"

        result = pairing.pair_after_fetch(db, FIXTURE_AUTO_VOLUME)
        assert result.paired is True
        db.commit()

        rows = _rows(
            db,
            "select id from canonical_edition where gcd_issue_id = %s",
            (FIXTURE_EDITION_ISSUE,),
        )
        assert len(rows) == 1, "the pairing did not create the edition"
        edition_id = rows[0][0]
        response = client.get(f"/editions/{edition_id}/contents")
        assert response.status_code == 200, response.text
        contents = response.json()
        assert contents["issue_count"] == len(FIXTURE_AUTO_ISSUES)
        numbers = [
            issue["number"] for group in contents["groups"] for issue in group["issues"]
        ]
        assert sorted(numbers) == ["3", "4", "5"], (
            f"the endpoint answers {numbers}: the projection did not re-run"
        )
        # It is the derived table, not a payload the route invented.
        assert _count(
            db,
            "select count(*) from edition_issue where canonical_edition_id = %s",
            (edition_id,),
        ) == len(FIXTURE_AUTO_ISSUES)
        spent = spent_since(db, log_mark)
        assert not spent, f"pairing spent ComicVine budget: {spent}"
    finally:
        remove_pairing_fixture(db)
        restoration.restore(db)

    after = snapshot(db)
    for table in ("canonical_edition", "edition_issue", "user_issue_read"):
        assert after[table] == before[table], f"{table} moved during the run"
    assert not spent_since(db, log_mark), "the run left a request behind"


# ---------------------------------------------------------------------------
# D135: a contents row knows the issue is already in another owned book
# ---------------------------------------------------------------------------


def d135_vitest(files: list[str], env_extra: dict[str, str]) -> subprocess.CompletedProcess:
    """One vitest run, filtered to the D135 spec so the file's own cases do not run."""
    binary = shutil.which("node")
    assert binary, "node is not installed"
    runner = FRONTEND / "node_modules" / "vitest" / "vitest.mjs"
    assert runner.exists(), "frontend dependencies are not installed; run npm install"
    env = os.environ.copy()
    env["NODE_ENV"] = "test"
    env.update(env_extra)
    return subprocess.run(
        [binary, str(runner), "run", *files],
        cwd=FRONTEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )


def d135_book_and_neighbour(
    conn: psycopg.Connection, shared_min: int = 2, shared_max: int = 8
) -> tuple[int, str, int, int, set[int]]:
    """A small-ish book, the other book that shares issues with it, and the overlap."""
    with conn.cursor() as cur:
        cur.execute(
            "with sizes as ("
            "  select canonical_edition_id as id, count(*) as n"
            "  from edition_issue group by 1),"
            " shares as ("
            "  select a.canonical_edition_id as book, b.canonical_edition_id as other,"
            "         count(*) as shared"
            "  from edition_issue a"
            "  join edition_issue b"
            "    on b.canonical_issue_id = a.canonical_issue_id"
            "   and b.canonical_edition_id <> a.canonical_edition_id"
            "  group by 1, 2"
            "  having count(*) between %s and %s)"
            " select s.book, coalesce(v.display_title, e.name), s.other, z.n"
            " from shares s"
            " join sizes z on z.id = s.book"
            " join canonical_edition e on e.id = s.book"
            " join v_edition v on v.edition_id = s.book"
            # A book whose issues are all shared has no bare row to test the negative
            # with, and one row of overlap would be a coincidence rather than a rule.
            " where s.shared < z.n"
            " order by z.n, s.shared desc, s.book limit 1",
            (shared_min, shared_max),
        )
        row = cur.fetchone()
        assert row is not None, (
            f"no book shares {shared_min}-{shared_max} issues with another book"
        )
        book, title, other, size = row
        cur.execute(
            "select a.canonical_issue_id"
            " from edition_issue a join edition_issue b"
            "   on b.canonical_issue_id = a.canonical_issue_id"
            "  and b.canonical_edition_id = %s"
            " where a.canonical_edition_id = %s",
            (other, book),
        )
        overlap = {item[0] for item in cur.fetchall()}
    assert 2 <= len(overlap) <= shared_max, f"the overlap is {len(overlap)} rows"
    return book, title, other, size, overlap


def test_d135_a_contents_row_knows_the_issue_is_in_another_owned_book(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The book's own issues say "Owned" only where another *owned* book has them."""
    book, title, other, size, overlap = d135_book_and_neighbour(db)
    log_mark = request_log_mark(db)
    owned_digest = digest(db, "user_edition_owned", "t.canonical_edition_id")
    owned = owned_rows(db)
    clear_owned(db)
    try:
        assert client.put(f"/editions/{book}/owned").status_code == 200

        # Only this book is owned, so nothing on its own page is "owned elsewhere".
        solo = client.get(f"/editions/{book}/contents").json()
        rows = [issue for group in solo["groups"] for issue in group["issues"]]
        assert len(rows) == size
        assert not any(issue["owned_elsewhere"] for issue in rows)

        # Owning the second book marks exactly the issues the two share.
        assert client.put(f"/editions/{other}/owned").status_code == 200
        both = client.get(f"/editions/{book}/contents").json()
        rows = [issue for group in both["groups"] for issue in group["issues"]]
        assert {issue["canonical_issue_id"] for issue in rows if issue["owned_elsewhere"]} == overlap
        assert len(rows) == size, "the mark changed the contents"

        result = d135_vitest(
            ["src/editions_page.test.tsx", "-t", "D135"],
            {
                "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
                "LONGBOX_TEST_TOKEN": _token(client),
                "LONGBOX_TEST_EDITION_ID": str(book),
                "LONGBOX_TEST_EDITION_NAME": title,
                "LONGBOX_TEST_EDITION_ISSUES": str(size),
                "LONGBOX_TEST_OWNED_ELSEWHERE": str(len(overlap)),
            },
        )
        assert result.returncode == 0, result.stdout + result.stderr
    finally:
        restore_owned(db, owned)

    assert digest(db, "user_edition_owned", "t.canonical_edition_id") == owned_digest
    assert not spent_since(db, log_mark), "serving the contents called ComicVine"

    # --- the custom half, on rows this test makes and rolls back ----------
    from longbox.api.editions import load_edition_contents

    with db.transaction(force_rollback=True), db.cursor() as cur:
        # The two books share at least two issues; `third` is one of this book's own
        # that neither the owned printed book nor the owned list will hold.
        first, second = sorted(overlap)[:2]
        # `third` is an issue that is in *nothing* the owner owns — the owner's own
        # marks included, since the mark is about what the owner has and not about what
        # this test made. It does not have to come from this book: the custom half is
        # about the list's own rows.
        cur.execute(
            "select ci.id from canonical_issue ci"
            " where not exists ("
            "   select 1 from edition_issue e2"
            "   join user_edition_owned o on o.canonical_edition_id = e2.canonical_edition_id"
            "   where e2.canonical_issue_id = ci.id)"
            " and ci.id <> all(%s)"
            " order by ci.id limit 1",
            ([first, second],),
        )
        third = cur.fetchone()[0]

        # An owned *printed* book that holds `first` and neither of the others, so the
        # mark on `first` can only come from the derived half of the rule.
        cur.execute(
            "select canonical_edition_id from edition_issue"
            " where canonical_issue_id = %s and canonical_edition_id <> %s"
            "   and not exists (select 1 from edition_issue e2"
            "                   where e2.canonical_edition_id = edition_issue.canonical_edition_id"
            "                     and e2.canonical_issue_id = any(%s))"
            " limit 1",
            (first, book, [second, third]),
        )
        solo = cur.fetchone()
        if solo is not None:
            cur.execute(
                "insert into user_edition_owned (canonical_edition_id) values (%s)",
                (solo[0],),
            )
            # ...and an owned *custom* book holding `second`, so the mark on `second`
            # can only come from the custom half.
            cur.execute(
                "insert into user_edition (name, owned) values ('D135 other', true) returning id"
            )
            theirs = cur.fetchone()[0]
            cur.execute(
                "insert into user_edition_issue (user_edition_id, canonical_issue_id, position)"
                " values (%s, %s, 1)",
                (theirs, second),
            )
        else:
            # No book prints `first` alone: `other` prints it and `second`, and its
            # ownership then satisfies both through the derived half of the rule.
            cur.execute(
                "insert into user_edition_owned (canonical_edition_id) values (%s)"
                " on conflict do nothing",
                (other,),
            )
            cur.execute(
                "select count(*) from edition_issue"
                " where canonical_edition_id = %s and canonical_issue_id = %s",
                (other, third),
            )
            assert cur.fetchone()[0] == 0, "the fallback owns the issue meant to be bare"

        cur.execute(
            "insert into user_edition (name, owned) values ('D135 list', false) returning id"
        )
        mine = cur.fetchone()[0]
        cur.execute(
            "insert into user_edition_issue (user_edition_id, canonical_issue_id, position)"
            " values (%s, %s, 1), (%s, %s, 2), (%s, %s, 3)",
            (mine, first, mine, second, mine, third),
        )

        contents = load_edition_contents(db, mine, custom=True)
        marks = {
            issue.canonical_issue_id: issue.owned_elsewhere
            for group in contents.groups
            for issue in group.issues
        }
        assert marks == {first: True, second: True, third: False}, marks
        # The book's own `owned` flag is not the mark: this list is unowned and its
        # rows still know where the issues are printed.
        assert contents.owned is False
