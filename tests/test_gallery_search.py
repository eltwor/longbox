"""M23 done-check: the search endpoint's three groups."""

from __future__ import annotations


import httpx
import psycopg
import pytest


AMBIGUOUS_QUERY = "robin"
SERIES_QUERY = "Batman & Robin Eternal"
ALIAS_QUERY = "rosenblatt"
ALIAS_TEXT = "Diane Robin Rosenblatt"
UNKNOWN_LIMIT = 51

USER_TABLES = (
    ("user_issue_read", "t.canonical_issue_id"),
    ("user_series_reading", "t.canonical_series_id"),
    ("user_series_favourite", "t.canonical_series_id"),
    ("user_series_tag", "t.canonical_series_id, t.tag"),
    ("user_creator_favourite", "t.canonical_creator_id"),
    ("user_edition_owned", "t.canonical_edition_id"),
    ("user_reading_list", "t.id"),
    ("user_reading_list_issue", "t.list_id, t.canonical_issue_id"),
)


SERVER_DEADLINE = 30.0


def table_digest(conn: psycopg.Connection, table: str, order: str) -> tuple[int, str]:
    with conn.cursor() as cur:
        cur.execute(
            f"select count(*), md5(coalesce(string_agg(t::text, '|' "
            f"order by {order}), '')) from {table} t"
        )
        return cur.fetchone()


@pytest.fixture(scope="module", autouse=True)
def guard(db):
    before = {table: table_digest(db, table, order) for table, order in USER_TABLES}
    yield
    after = {table: table_digest(db, table, order) for table, order in USER_TABLES}
    for table, _ in USER_TABLES:
        assert after[table] == before[table], f"{table} moved during the run"


def request_log_count(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return cur.fetchone()[0]


def test_search_groups_match_sql(server: str, db: psycopg.Connection) -> None:
    log_before = request_log_count(db)

    # --- characters: one name, several people, aliases included ---
    response = httpx.get(
        f"{server}/search", params={"q": AMBIGUOUS_QUERY, "limit": 50}, timeout=60.0
    )
    assert response.status_code == 200
    body = response.json()
    robins = [item for item in body["characters"] if item["name"] == "Robin"]
    assert len(robins) >= 2
    assert all(item["disambiguation"] for item in robins)
    assert len({item["disambiguation"] for item in robins}) > 1

    # The endpoint matches a name *or* an alias, ordered by name then id, so the
    # direct query has to use the same two rules to be comparable.
    with db.cursor() as cur:
        # The merge is applied (C1d), so the direct query has to read the same three
        # things the endpoint reads: the entries (not the absorbed rows), every name
        # the entry answers to through `character_member`, and the names' aliases.
        cur.execute(
            """
            with fam as (
                select m.canonical_id as cid, p.id as member_id, p.name as member_name
                from character_member m
                join canonical_character p on p.gcd_character_id = m.gcd_character_id
                union all
                select cc.id, cc.id, cc.name
                from canonical_character cc
                where cc.gcd_character_id is null
            ),
            matched as (
                select distinct cid from fam where lower(member_name) like '%%' || lower(%s) || '%%'
                union
                select distinct f.cid
                from fam f
                join canonical_character_name n on n.canonical_character_id = f.member_id
                where lower(n.name) like '%%' || lower(%s) || '%%'
            )
            select matched.cid
            from matched
            join canonical_character cc on cc.id = matched.cid
            left join character_person cp on cp.canonical_id = cc.id
            order by lower(coalesce(cp.display_name, cc.name)), matched.cid
            """,
            (AMBIGUOUS_QUERY, AMBIGUOUS_QUERY),
        )
        expected_ids = [row[0] for row in cur.fetchall()]
    assert len(expected_ids) > 50
    returned = [item["canonical_character_id"] for item in body["characters"]]
    assert returned == expected_ids[:50]
    assert len(returned) == 50

    # --- series: a name and its counts ---
    series = httpx.get(
        f"{server}/search", params={"q": SERIES_QUERY, "limit": 20}, timeout=60.0
    ).json()["series"]
    hit = [item for item in series if item["name"] == SERIES_QUERY]
    assert hit, f"{SERIES_QUERY} is not in the series group"
    with db.cursor() as cur:
        cur.execute(
            """
            select
              (select count(*) from canonical_issue ci
                 join issue_crosswalk ic on ic.cv_issue_id = ci.cv_issue_id
                where ci.canonical_series_id = cs.id and ic.orphaned_at is null),
              (select count(*) from canonical_issue ci
                 join issue_crosswalk ic on ic.cv_issue_id = ci.cv_issue_id
                 join user_issue_read r on r.canonical_issue_id = ci.id
                where ci.canonical_series_id = cs.id and ic.orphaned_at is null)
            from canonical_series cs where cs.name = %s
            """,
            (SERIES_QUERY,),
        )
        issues, read = cur.fetchone()
    assert (hit[0]["issue_count"], hit[0]["read_count"]) == (issues, read)

    # --- creators: found through an alias, which is named ---
    creators = httpx.get(
        f"{server}/search", params={"q": ALIAS_QUERY, "limit": 20}, timeout=60.0
    ).json()["creators"]
    aliased = [item for item in creators if item["matched_alias"] == ALIAS_TEXT]
    assert aliased, f"no creator matched through the alias {ALIAS_TEXT!r}"
    assert aliased[0]["name"].lower() != ALIAS_TEXT.lower()

    # --- the edges: nothing for an empty query, 422 outside the limit range ---
    empty = httpx.get(f"{server}/search", params={"q": ""}, timeout=60.0).json()
    assert empty == {"series": [], "characters": [], "creators": []}
    assert (
        httpx.get(f"{server}/search", params={"q": "x", "limit": 0}).status_code == 422
    )
    assert (
        httpx.get(
            f"{server}/search", params={"q": "x", "limit": UNKNOWN_LIMIT}
        ).status_code
        == 422
    )
    # Searching is local: not one ComicVine call.
    assert request_log_count(db) == log_before
