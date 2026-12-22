"""D7 done-check: Creators is a master–detail with role tabs and read-first order."""

from __future__ import annotations

import json
import os
import shutil
import subprocess

import httpx
import psycopg
import pytest

from support import FRONTEND, token as _token

SECRET = "d7-creators-secret"

# Creators are addressed by source ids: test_creators.py/api rebuilds
# canonical_creator, so our own ids are not stable between runs.
#
# Mark Waid: crosswalked (cv 40724 = gcd 8883), GCD says "editing" and ComicVine
# says "writer", 439 catalog issues, 51 on the shelf, 40 read.
WAID_CV = 40724
# Geoff Johns: not a favourite, so the toggle test can add and remove it.
GEOFF_CV = 40439
# Two canonical rows share this name, which is what ambiguity looks like here.
MULTI_NAME = "Jim Lee"
UNKNOWN_ID = 999_999_999

GUARDED = (
    "user_creator_favourite",
    "user_issue_read",
    "canonical_issue",
    "issue_crosswalk",
    "canonical_creator",
    "creator_crosswalk",
    "creator_issue",
)


def creator_id(
    conn: psycopg.Connection, *, cv: int | None = None, gcd: int | None = None
) -> int:
    with conn.cursor() as cur:
        if cv is not None:
            cur.execute(
                "select id from canonical_creator where cv_creator_id = %s", (cv,)
            )
        else:
            cur.execute(
                "select id from canonical_creator where gcd_creator_id = %s", (gcd,)
            )
        row = cur.fetchone()
    assert row is not None, f"creator cv={cv} gcd={gcd} is not in the index"
    return row[0]


SERVER_SECRET = SECRET
SERVER_DEADLINE = 30.0


@pytest.fixture(scope="module")
def client(server: str):
    with httpx.Client(base_url=server, timeout=180.0) as http:
        response = http.post("/session", json={"secret": SECRET})
        assert response.status_code == 200, response.text
        assert _token(http), "the session response set no token"
        # The gate is live, so this proves the cookie works before anything else
        # depends on it.
        assert http.get("/creators", params={"page_size": 1}).status_code == 200
        yield http


def digest(conn: psycopg.Connection, table: str, order: str) -> tuple[int, str]:
    with conn.cursor() as cur:
        cur.execute(
            f"select count(*), md5(coalesce(string_agg(t::text, '|' "
            f"order by {order}), '')) from {table} t"
        )
        return cur.fetchone()


def snapshot(conn: psycopg.Connection) -> dict[str, tuple[int, str]]:
    return {
        "user_creator_favourite": digest(
            conn, "user_creator_favourite", "t.canonical_creator_id"
        ),
        "user_issue_read": digest(conn, "user_issue_read", "t.canonical_issue_id"),
        "canonical_issue": digest(conn, "canonical_issue", "t.id"),
        "issue_crosswalk": digest(conn, "issue_crosswalk", "t.cv_issue_id"),
        "canonical_creator": digest(conn, "canonical_creator", "t.id"),
        "creator_crosswalk": digest(conn, "creator_crosswalk", "t.cv_person_id"),
        "creator_issue": digest(
            conn,
            "creator_issue",
            "t.canonical_creator_id, t.gcd_issue_id, t.role, t.source",
        ),
    }


def request_log_count(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return cur.fetchone()[0]


@pytest.fixture(scope="module", autouse=True)
def guard(db):
    before = snapshot(db)
    before_log = request_log_count(db)
    yield
    after = snapshot(db)
    for table in GUARDED:
        assert after[table] == before[table], f"{table} moved during the run"
    assert request_log_count(db) == before_log, "cv.request_log gained rows"


def direct_roles(conn: psycopg.Connection, cid: int) -> dict[str, tuple[int, int]]:
    """Role -> (catalog issues, owned issues), derived from creator_issue."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select ci.role,
                   count(distinct ci.gcd_issue_id),
                   count(distinct ci.gcd_issue_id) filter (
                       where exists (select 1 from issue_crosswalk ic
                                     where ic.gcd_issue_id = ci.gcd_issue_id
                                       and ic.orphaned_at is null))
            from creator_issue ci
            where ci.canonical_creator_id = %s
            group by ci.role
            """,
            (cid,),
        )
        return {row[0]: (row[1], row[2]) for row in cur.fetchall()}


def direct_issue_ids(
    conn: psycopg.Connection, cid: int, role: str | None = None
) -> set[int]:
    """Distinct issues, optionally one role, in either source."""
    with conn.cursor() as cur:
        if role is None:
            cur.execute(
                "select distinct gcd_issue_id from creator_issue "
                "where canonical_creator_id = %s",
                (cid,),
            )
        else:
            cur.execute(
                "select distinct gcd_issue_id from creator_issue "
                "where canonical_creator_id = %s and role = %s",
                (cid, role),
            )
        return {row[0] for row in cur.fetchall()}


def fetch_all_issues(
    client: httpx.Client, cid: int, **params
) -> tuple[int, list[dict]]:
    """Every page of one creator's issues, so a comparison covers the whole list."""
    items: list[dict] = []
    seen: set[int] = set()
    page = 1
    total = 0
    while True:
        response = client.get(
            f"/creators/{cid}/issues",
            params={**params, "page": page, "page_size": 100},
        )
        assert response.status_code == 200
        body = response.json()
        total = body["total"]
        if page == 1:
            assert body["page"] == 1
        for item in body["items"]:
            assert item["gcd_issue_id"] not in seen, "an issue appeared on two pages"
            seen.add(item["gcd_issue_id"])
            items.append(item)
        if len(items) >= total:
            return total, items
        page += 1


def test_search_and_detail(client: httpx.Client, db: psycopg.Connection) -> None:
    log_before = request_log_count(db)
    waid = creator_id(db, cv=WAID_CV)

    response = client.get("/creators", params={"q": "mark waid", "page_size": 10})
    assert response.status_code == 200
    body = response.json()
    # The full name, not the surname: the search is a substring match, and C3b's
    # credits brought in Ibrahem Swaid, who also contains "waid".
    assert body["total"] == 1
    item = body["items"][0]
    assert item["canonical_creator_id"] == waid
    assert item["name"] == "Mark Waid"
    assert item["cv_person_id"] == WAID_CV
    assert item["gcd_creator_id"] is not None
    assert item["favourite"] is True
    expected = direct_roles(db, waid)
    assert {
        role["role"]: (role["catalog_issues"], role["owned_issues"])
        for role in item["roles"]
    } == expected
    # The two vocabularies are source-native and both are present for him.
    assert set(expected) >= {"editing", "writer"}

    # An alias-only search names the alias it matched, not the primary name.
    geoff = creator_id(db, cv=GEOFF_CV)
    alias = client.get("/creators", params={"q": "geoffrey", "page_size": 50}).json()
    aliased = [row for row in alias["items"] if row["matched_alias"]]
    assert len(aliased) == 1
    row = aliased[0]
    assert row["canonical_creator_id"] == geoff
    assert row["name"] == "Geoff Johns"
    assert row["matched_alias"] == "Geoffrey Johns"
    assert row["name"] != row["matched_alias"]

    # A name shared by two creators stays two rows.
    multi = client.get("/creators", params={"q": MULTI_NAME, "page_size": 50}).json()
    same_name = [row for row in multi["items"] if row["name"] == MULTI_NAME]
    assert len(same_name) == 2
    assert len({row["gcd_creator_id"] for row in same_name}) == 2

    assert client.get("/creators", params={"page": 0}).status_code == 422
    assert (
        client.get("/creators", params={"page_size": 500}).status_code == 422
    )

    detail = client.get(f"/creators/{waid}")
    assert detail.status_code == 200
    payload = detail.json()
    assert payload["name"] == "Mark Waid"
    assert payload["aliases"], "the GCD name_detail aliases are missing"
    assert {
        role["role"]: (role["catalog_issues"], role["owned_issues"])
        for role in payload["roles"]
    } == expected
    assert payload["catalog_issues"] == len(direct_issue_ids(db, waid))
    assert payload["favourite"] is True

    assert client.get(f"/creators/{UNKNOWN_ID}").status_code == 404
    assert request_log_count(db) == log_before


def test_issue_list_flags_and_roles(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    log_before = request_log_count(db)
    waid = creator_id(db, cv=WAID_CV)
    catalog = direct_issue_ids(db, waid)

    total, items = fetch_all_issues(client, waid, scope="all")
    assert total == len(catalog)
    assert {item["gcd_issue_id"] for item in items} == catalog
    # One row per issue even where both sources credit him.
    assert len(items) == len({item["gcd_issue_id"] for item in items})

    with db.cursor() as cur:
        cur.execute(
            """
            select ci.gcd_issue_id,
                   exists (select 1 from issue_crosswalk ic
                           where ic.gcd_issue_id = ci.gcd_issue_id
                             and ic.orphaned_at is null) as owned,
                   exists (select 1 from issue_crosswalk ic
                           join canonical_issue can on can.gcd_issue_id = ic.gcd_issue_id
                           join user_issue_read r on r.canonical_issue_id = can.id
                           where ic.gcd_issue_id = ci.gcd_issue_id
                             and ic.orphaned_at is null) as read,
                   bool_or(ci.source = 'comicvine') as has_comicvine
            from creator_issue ci
            where ci.canonical_creator_id = %s
            group by ci.gcd_issue_id
            """,
            (waid,),
        )
        expected = {
            row[0]: (row[1], row[2], row[3]) for row in cur.fetchall()
        }
    for item in items:
        owned, read, has_comicvine = expected[item["gcd_issue_id"]]
        assert (item["owned"], item["read"]) == (owned, read)
        # ComicVine wins the display whenever it credits the same issue.
        assert item["source"] == ("comicvine" if has_comicvine else "gcd")
        if has_comicvine:
            assert item["roles"] == ["writer"]

    # One role: the writer credits only, and every row is that role.
    writer_total, writer_items = fetch_all_issues(
        client, waid, role="writer", scope="all"
    )
    assert writer_total == len(direct_issue_ids(db, waid, "writer"))
    assert all("writer" in item["roles"] for item in writer_items)

    # Shelf only: every row is owned, and the count is the shelf subset.
    shelf_total, shelf_items = fetch_all_issues(client, waid, scope="shelf")
    assert shelf_total == sum(1 for value in expected.values() if value[0])
    assert shelf_total < total
    assert all(item["owned"] for item in shelf_items)

    # Contract: 404 for an unknown creator, 422 for a role he does not have or a
    # bad page.
    assert (
        client.get(f"/creators/{UNKNOWN_ID}/issues").status_code
        == 404
    )
    assert (
        client.get(f"/creators/{waid}/issues", params={"role": "colourist of the century"}).status_code
        == 422
    )
    assert (
        client.get(f"/creators/{waid}/issues", params={"page": 0}).status_code
        == 422
    )
    assert (
        client.get(f"/creators/{waid}/issues", params={"scope": "everything"}).status_code
        == 422
    )
    assert request_log_count(db) == log_before


def direct_index(
    conn: psycopg.Connection, *, read_only: bool, group: str | None
) -> set[int]:
    """The people the panel should offer, from the credit table itself."""
    tokens = {
        None: None,
        "writer": ["writer", "plotter", "scripter"],
        "artist": ["artist", "penciler", "penciller", "inker", "colorist", "colourist"],
        "cover": ["cover"],
    }[group]
    creative = [
        "writer", "plotter", "scripter", "artist", "penciler", "penciller",
        "inker", "colorist", "colourist", "cover", "letterer", "designer",
    ]
    sql = (
        "select distinct cc.id from canonical_creator cc "
        "where exists (select 1 from creator_issue ci "
        "              where ci.canonical_creator_id = cc.id "
        "                and lower(trim(ci.role)) = any(%s))"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (tokens if tokens is not None else creative,))
        people = {row[0] for row in cur.fetchall()}
        if read_only:
            cur.execute(
                "select distinct ci.canonical_creator_id from creator_issue ci "
                "join canonical_issue can on can.gcd_issue_id = ci.gcd_issue_id "
                "join user_issue_read r on r.canonical_issue_id = can.id"
            )
            people &= {row[0] for row in cur.fetchall()}
    return people


def test_the_index_ranks_by_read_count_and_filters(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D7's panel: read-first order, and every filter equal to the same SQL."""
    log_before = request_log_count(db)

    read_first = client.get(
        "/creators",
        params={
            "sort": "read",
            "creative": "true",
            "read_only": "true",
            "page_size": 20,
        },
    )
    assert read_first.status_code == 200
    body = read_first.json()
    counts = [item["read_issues"] for item in body["items"]]
    assert counts == sorted(counts, reverse=True), "the panel is not read-first"
    assert body["total"] == len(direct_index(db, read_only=True, group=None))
    assert all(item["groups"] for item in body["items"])
    assert all(item["read_issues"] > 0 for item in body["items"])

    for tab in ("writer", "artist", "cover"):
        tabbed = client.get(
            "/creators",
            params={
                "sort": "read",
                "creative": "true",
                "read_only": "true",
                "group": tab,
                "page_size": 5,
            },
        ).json()
        assert tabbed["total"] == len(direct_index(db, read_only=True, group=tab)), (
            f"the {tab} tab count disagrees with the credit table"
        )
        for item in tabbed["items"]:
            assert item["groups"], "a row with no letters"

    wider = client.get(
        "/creators", params={"sort": "read", "creative": "true", "page_size": 5}
    ).json()
    assert wider["total"] > body["total"]
    assert (
        wider["items"][0]["canonical_creator_id"]
        == body["items"][0]["canonical_creator_id"]
    ), "the read-first rank changed when a filter came off"

    plain = client.get("/creators", params={"page_size": 5}).json()
    names = [item["name"].lower() for item in plain["items"] if item["name"]]
    assert names == sorted(names), "the plain search is not alphabetical"
    assert client.get("/creators", params={"group": "colourist"}).status_code == 422
    assert request_log_count(db) == log_before


def test_the_detail_groups_by_volume_and_role(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The pane's rows are the flat issue list, grouped — same issues, no loss."""
    log_before = request_log_count(db)
    waid = creator_id(db, cv=WAID_CV)

    volumes = client.get(f"/creators/{waid}/volumes")
    assert volumes.status_code == 200
    pane = volumes.json()
    assert pane["name"] == "Mark Waid"
    assert pane["groups"], "the pane has no volume rows"
    assert pane["total_volumes"] == len(pane["groups"])

    _, items = fetch_all_issues(client, waid, role="writer", scope="all")
    read_on_shelf = {item["gcd_issue_id"] for item in items if item["read"]}
    listed: list[int] = []
    for volume in pane["groups"]:
        assert volume["runs"], "a volume row drew no labelled run"
        per_volume = 0
        for run in volume["runs"]:
            assert run["role"] in {"Writer", "Artist", "Cover", "Other"}
            assert run["issues"], "a run with no issues"
            per_volume += len(run["issues"])
            assert all(issue["read"] for issue in run["issues"])
        assert per_volume == volume["issue_count"]
        listed.extend(
            issue["canonical_issue_id"]
            for run in volume["runs"]
            for issue in run["issues"]
        )
    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_issue where gcd_issue_id = any(%s)",
            (list(read_on_shelf),),
        )
        expected = {row[0] for row in cur.fetchall()}
    assert set(listed) == expected, "the pane is not the flat list, grouped"
    assert len(listed) == len(set(listed)), "an issue printed in two runs"
    assert pane["total_read"] == len(listed)

    read_counts = [volume["read_count"] for volume in pane["groups"]]
    assert read_counts == sorted(read_counts, reverse=True)

    writers = client.get(
        f"/creators/{waid}/volumes", params={"group": "writer"}
    ).json()
    assert writers["total_issues"] == sum(
        len(run["issues"]) for volume in writers["groups"] for run in volume["runs"]
    )
    artists = client.get(
        f"/creators/{waid}/volumes", params={"group": "artist"}
    ).json()
    assert artists["total_issues"] == 0, "Waid did not draw anything on this shelf"

    everything = client.get(
        f"/creators/{waid}/volumes", params={"read_only": "false", "group": "writer"}
    ).json()
    assert everything["total_issues"] >= writers["total_issues"]
    assert everything["total_issues"] == len(items)

    assert client.get(f"/creators/{UNKNOWN_ID}/volumes").status_code == 404
    assert request_log_count(db) == log_before


def test_the_page_in_the_ui(client: httpx.Client, db: psycopg.Connection) -> None:
    """The panel and the pane in jsdom: read-first, no plumbing, one pane."""
    waid = creator_id(db, cv=WAID_CV)
    log_before = request_log_count(db)
    panel_params = {
        "sort": "read",
        "creative": "true",
        "read_only": "true",
        "page_size": 50,
    }
    people = client.get("/creators", params={**panel_params, "page_size": 1}).json()[
        "total"
    ]
    without_read = client.get(
        "/creators", params={"sort": "read", "creative": "true", "page_size": 1}
    ).json()["total"]
    writers_only = client.get(
        "/creators",
        params={**panel_params, "group": "writer", "page_size": 1},
    ).json()["total"]
    favourites = client.get(
        "/creators", params={**panel_params, "favourites": "true"}
    ).json()
    pane = client.get(f"/creators/{waid}/volumes").json()
    listed = client.get("/creators", params=panel_params).json()["items"]
    # The star test needs someone in the panel who is not already a favourite.
    target = next(item for item in listed if not item["favourite"])

    binary = shutil.which("node")
    assert binary, "node is not installed"
    vitest = FRONTEND / "node_modules" / "vitest" / "vitest.mjs"
    assert vitest.exists(), "frontend dependencies are not installed; run npm install"

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_CREATOR": str(waid),
            "LONGBOX_TEST_CREATOR_NAME": pane["name"],
            "LONGBOX_TEST_READ": str(pane["total_read"]),
            "LONGBOX_TEST_VOLUMES": str(pane["total_volumes"]),
            "LONGBOX_TEST_ALIASES": str(
                len(client.get(f"/creators/{waid}").json()["aliases"])
            ),
            "LONGBOX_TEST_PEOPLE": str(people),
            "LONGBOX_TEST_WITHOUT_READ": str(without_read),
            "LONGBOX_TEST_WRITERS": str(writers_only),
            "LONGBOX_TEST_FAVOURITES": str(favourites["total"]),
            "LONGBOX_TEST_FAVOURITE_TARGET": str(target["canonical_creator_id"]),
            "LONGBOX_TEST_FAVOURITE_TARGET_NAME": target["name"],
            "LONGBOX_TEST_SEARCH": "waid",
        }
    )
    result = subprocess.run(
        [
            binary,
            str(vitest),
            "run",
            "src/creators.test.tsx",
            "src/lib/creators.test.ts",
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
            requests = json.loads(line.split("REQUESTS", 1)[1].strip())
    assert result.returncode == 0, result.stdout + result.stderr

    def hit(method: str, contains: str) -> list[int]:
        return [
            call["status"]
            for call in requests
            if call["method"] == method and contains in call["url"]
        ]

    assert 200 in hit("GET", "/creators?")
    assert 200 in hit("GET", f"/creators/{waid}/volumes?")
    assert any("group=writer" in call["url"] for call in requests)
    assert any("group=artist" in call["url"] for call in requests)
    assert any("read_only=false" in call["url"] for call in requests)
    assert any("favourites=true" in call["url"] for call in requests)
    assert hit("PUT", f"/creators/{target['canonical_creator_id']}/favourite") == [200]
    assert (
        hit("DELETE", f"/creators/{target['canonical_creator_id']}/favourite")
        == [200]
    )

    # The star netted out, and nothing was fetched from ComicVine.
    with db.cursor() as cur:
        cur.execute(
            "select 1 from user_creator_favourite where canonical_creator_id = %s",
            (target["canonical_creator_id"],),
        )
        assert cur.fetchone() is None, "the UI test left a favourite behind"
    assert request_log_count(db) == log_before
