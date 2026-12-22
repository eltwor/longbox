"""M19 done-check: character pages and co-occurrence."""

from __future__ import annotations


import httpx
import psycopg
import pytest


# Characters are addressed by their *source* ids, never by canonical_character.id:
# tests/test_characters.py rebuilds that table, which reassigns our own ids. The
# cv_character_id survives because M14b restores it through the crosswalk, and
# gcd_character_id is the dump's key.
#
# D101: these are ids, not facts about the rows. The counts, names and aliases this
# file used to spell out are read from SQL or written as fixtures instead.
MONTOYA_CV = 3716
# Vic Sage. Montoya and Sage are the Question in 52, and share issues.
SAGE_CV = 3211
# Batman (Bruce Wayne): the row used for the dual-source rule.
BATMAN_GCD = 7414
UNKNOWN_ID = 999_999_999

#: D101's alias fixture. Deliberately not a live alias, and deliberately spelled with
#: an accent: the pin is that the search hands the alias back exactly as written.
ALIAS = "D101 Alias Ünïcode"

GUARDED = (
    "user_issue_read",
    "canonical_issue",
    "issue_crosswalk",
    "character_issue",
    "canonical_character",
)


def character_id(
    conn: psycopg.Connection, *, cv: int | None = None, gcd: int | None = None
) -> int:
    """Our id for a character, looked up by the id that survives a rebuild."""
    with conn.cursor() as cur:
        if cv is not None:
            cur.execute(
                "select id from canonical_character where cv_character_id = %s",
                (cv,),
            )
        else:
            cur.execute(
                "select id from canonical_character where gcd_character_id = %s",
                (gcd,),
            )
        row = cur.fetchone()
    assert row is not None, f"character cv={cv} gcd={gcd} is not in the index"
    return row[0]


SERVER_DEADLINE = 30.0


def digest(conn: psycopg.Connection, table: str, order: str) -> tuple[int, str]:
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
    """No user table, canonical row or character row may move."""
    before = {
        "user_issue_read": digest(db, "user_issue_read", "t.canonical_issue_id"),
        "canonical_issue": digest(db, "canonical_issue", "t.id"),
        "issue_crosswalk": digest(db, "issue_crosswalk", "t.cv_issue_id"),
        "character_issue": digest(
            db, "character_issue", "t.canonical_character_id, t.gcd_issue_id, t.source"
        ),
        "canonical_character": digest(db, "canonical_character", "t.id"),
    }
    before_log = request_log_count(db)
    yield
    after = {
        "user_issue_read": digest(db, "user_issue_read", "t.canonical_issue_id"),
        "canonical_issue": digest(db, "canonical_issue", "t.id"),
        "issue_crosswalk": digest(db, "issue_crosswalk", "t.cv_issue_id"),
        "character_issue": digest(
            db, "character_issue", "t.canonical_character_id, t.gcd_issue_id, t.source"
        ),
        "canonical_character": digest(db, "canonical_character", "t.id"),
    }
    for table in GUARDED:
        assert after[table] == before[table], f"{table} moved during the run"
    assert request_log_count(db) == before_log, "cv.request_log gained rows"


def direct_counts(conn: psycopg.Connection, character_id: int) -> tuple[int, int, int]:
    """Catalog, owned and read appearances of a person, independent of the module."""
    with conn.cursor() as cur:
        cur.execute(
            """
            with fam as (
                select cc.id
                from canonical_character cc
                join character_member m on m.gcd_character_id = cc.gcd_character_id
                where m.canonical_id = %s
                union
                select id from canonical_character where id = %s
            )
            select
              count(distinct ci.gcd_issue_id),
              count(distinct ci.gcd_issue_id) filter (
                  where exists (select 1 from issue_crosswalk ic
                                where ic.gcd_issue_id = ci.gcd_issue_id
                                  and ic.orphaned_at is null)),
              count(distinct ci.gcd_issue_id) filter (
                  where exists (select 1 from issue_crosswalk ic
                                join canonical_issue can on can.gcd_issue_id = ic.gcd_issue_id
                                join user_issue_read r on r.canonical_issue_id = can.id
                                where ic.gcd_issue_id = ci.gcd_issue_id
                                  and ic.orphaned_at is null))
            from character_issue ci
            join fam on fam.id = ci.canonical_character_id
            """,
            (character_id, character_id),
        )
        return cur.fetchone()


def direct_name(conn: psycopg.Connection, character_id: int) -> str:
    """The name the page must print, read from SQL rather than from the module."""
    with conn.cursor() as cur:
        cur.execute(
            "select coalesce(p.display_name, cc.name)"
            " from canonical_character cc"
            " left join character_person p on p.canonical_id = cc.id"
            " where cc.id = %s",
            (character_id,),
        )
        row = cur.fetchone()
    assert row is not None, f"character {character_id} is not in the index"
    return row[0]


def give_an_alias(db: psycopg.Connection, characters: tuple[int, ...]) -> None:
    """D101: write one alias onto several characters, and drop it afterwards."""
    with db.cursor() as cur:
        cur.executemany(
            "insert into canonical_character_name"
            " (canonical_character_id, name, is_official_name)"
            " values (%s, %s, false) on conflict do nothing",
            [(character, ALIAS) for character in characters],
        )
    db.commit()


def take_the_alias_back(db: psycopg.Connection, characters: tuple[int, ...]) -> None:
    """The fixture's teardown: the rows it inserted, named exactly."""
    with db.cursor() as cur:
        cur.execute(
            "delete from canonical_character_name"
            " where name = %s and canonical_character_id = any(%s)",
            (ALIAS, list(characters)),
        )
    db.commit()


def paged_issues(
    server: str, character: int, scope: str, page_size: int = 100
) -> tuple[int, list[dict]]:
    """Every row of one issue list, page by page."""
    url = f"{server}/characters/{character}/issues"
    response = httpx.get(
        url, params={"page_size": page_size, "scope": scope, "page": 1}, timeout=30.0
    )
    assert response.status_code == 200, response.text
    body = response.json()
    total, items = int(body["total"]), list(body["items"])
    page = 1
    while len(items) < total:
        page += 1
        assert page <= 200, f"{scope}: the list did not end after {page} pages"
        body = httpx.get(
            url, params={"page_size": page_size, "scope": scope, "page": page},
            timeout=30.0,
        ).json()
        assert body["items"], f"{scope}: page {page} came back empty before the total"
        items += body["items"]
    return total, items


def test_search_alias_and_counts(server: str, db: psycopg.Connection) -> None:
    """An alias search finds every entry that carries it, and names the alias."""
    log_before = request_log_count(db)
    character = character_id(db, cv=MONTOYA_CV)
    compare = character_id(db, cv=SAGE_CV)

    give_an_alias(db, (character, compare))
    try:
        response = httpx.get(
            f"{server}/characters", params={"q": ALIAS, "page_size": 100}, timeout=30.0
        )
        assert response.status_code == 200
        body = response.json()

        # One alias, two entries: the search finds both, and each prints its own name.
        found = [
            item
            for item in body["items"]
            if item["canonical_character_id"] in (character, compare)
        ]
        assert len(found) == 2, "an alias search must find every entry that carries it"
        assert {item["name"] for item in found} == {
            direct_name(db, character),
            direct_name(db, compare),
        }
        # The alias it matched is printed as it was written, accents and all.
        assert {item["matched_alias"] for item in found} == {ALIAS}

        # One row's counts equal direct SQL, not a cached number.
        sample = body["items"][0]
        expected = direct_counts(db, sample["canonical_character_id"])
        assert (
            sample["catalog_issues"],
            sample["owned_issues"],
            sample["read_issues"],
        ) == expected
    finally:
        take_the_alias_back(db, (character, compare))

    # Bad paging is refused, and refusing writes nothing.
    assert httpx.get(f"{server}/characters", params={"page": 0}).status_code == 422
    assert (
        httpx.get(f"{server}/characters", params={"page_size": 500}).status_code == 422
    )
    assert request_log_count(db) == log_before


def test_character_detail_and_coverage(server: str, db: psycopg.Connection) -> None:
    log_before = request_log_count(db)
    character = character_id(db, cv=MONTOYA_CV)
    detail = httpx.get(f"{server}/characters/{character}", timeout=30.0)
    assert detail.status_code == 200
    body = detail.json()

    assert body["canonical_character_id"] == character
    # D101: the name is not typed here. It used to read "Renee Montoya" and the row
    # spells it "Renée"; the page was right and the test was a fact about a row. What
    # the page must do is print the person's name — the one direct SQL finds.
    assert body["name"], "the page printed an empty name"
    assert body["name"] == direct_name(db, character)
    assert body["cv_character_id"] is not None
    assert body["aliases"]
    assert (
        body["catalog_issues"],
        body["owned_issues"],
        body["read_issues"],
    ) == direct_counts(db, character)

    with db.cursor() as cur:
        cur.execute(
            """
            select count(*),
                   count(*) filter (
                       where exists (select 1 from character_issue ci
                                     where ci.gcd_issue_id = can.gcd_issue_id))
            from canonical_issue can
            where exists (select 1 from issue_crosswalk ic
                          where ic.gcd_issue_id = can.gcd_issue_id
                            and ic.orphaned_at is null)
            """
        )
        total_shelf, indexed = cur.fetchone()
    assert body["shelf_coverage"] == {
        "indexed_shelf_issues": indexed,
        "total_shelf_issues": total_shelf,
    }
    # The honest headline: the index covers part of the shelf, not all of it.
    assert 0 < indexed < total_shelf

    assert httpx.get(f"{server}/characters/{UNKNOWN_ID}", timeout=30.0).status_code == 404
    assert request_log_count(db) == log_before


def test_issue_list_flags_and_the_comicvine_rule(
    server: str, db: psycopg.Connection
) -> None:
    log_before = request_log_count(db)
    character = character_id(db, cv=MONTOYA_CV)
    duel = character_id(db, gcd=BATMAN_GCD)

    all_issues = httpx.get(
        f"{server}/characters/{character}/issues",
        params={"page_size": 100, "scope": "all"},
        timeout=30.0,
    )
    assert all_issues.status_code == 200
    catalog, owned, read = direct_counts(db, character)
    # D101: page by page, because a page size is not a promise about the data.
    total, items = paged_issues(server, character, "all")
    assert total == catalog
    assert len(items) == catalog
    assert len({item["gcd_issue_id"] for item in items}) == catalog, (
        "an issue was listed twice across pages"
    )

    # Flags equal what the crosswalk and the read marks say, row by row. The rows are
    # attributed to the entry through `character_member`, because the merge is applied.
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
                             and ic.orphaned_at is null) as read
            from character_issue ci
            join canonical_character cc on cc.id = ci.canonical_character_id
            left join character_member m on m.gcd_character_id = cc.gcd_character_id
            where coalesce(m.canonical_id, cc.id) = %s
            group by ci.gcd_issue_id
            """,
            (character,),
        )
        expected = {row[0]: (row[1], row[2]) for row in cur.fetchall()}
    assert {item["gcd_issue_id"] for item in items} == set(expected)
    for item in items:
        assert (item["owned"], item["read"]) == expected[item["gcd_issue_id"]]
    assert sum(1 for item in items if item["owned"]) == owned
    assert sum(1 for item in items if item["read"]) == read

    shelf_total, shelf_items = paged_issues(server, character, "shelf")
    assert shelf_total == owned
    assert all(item["owned"] for item in shelf_items)

    # The dual-source rule: one row per issue, comicvine wins, gcd survives.
    with db.cursor() as cur:
        cur.execute(
            "select min(gcd_issue_id) from character_issue "
            "where canonical_character_id = %s and source = 'gcd'",
            (duel,),
        )
        issue_id = cur.fetchone()[0]
    try:
        with db.cursor() as cur:
            cur.execute(
                "insert into character_issue "
                "(canonical_character_id, gcd_issue_id, source) "
                "values (%s, %s, 'comicvine')",
                (duel, issue_id),
            )
        db.commit()
        # The entry has far more than one page of issues now that the merge is
        # applied, so the row is looked for page by page rather than assumed to be on
        # the first one.
        rows = []
        for page in range(1, 22):
            found = httpx.get(
                f"{server}/characters/{duel}/issues",
                params={"page_size": 100, "scope": "all", "page": page},
                timeout=30.0,
            ).json()["items"]
            rows += [item for item in found if item["gcd_issue_id"] == issue_id]
            if rows or len(found) < 100:
                break
        assert len(rows) == 1, "the same issue appeared twice"
        assert rows[0]["source"] == "comicvine"
        # Both rows still exist; only the display prefers ComicVine.
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from character_issue "
                "where canonical_character_id = %s and gcd_issue_id = %s",
                (duel, issue_id),
            )
            assert cur.fetchone()[0] == 2
    finally:
        with db.cursor() as cur:
            cur.execute(
                "delete from character_issue where canonical_character_id = %s "
                "and gcd_issue_id = %s and source = 'comicvine'",
                (duel, issue_id),
            )
        db.commit()

    # Contract: 404 for an unknown character, 422 for a bad scope or page.
    assert (
        httpx.get(f"{server}/characters/{UNKNOWN_ID}/issues", timeout=30.0).status_code
        == 404
    )
    assert (
        httpx.get(
            f"{server}/characters/{character}/issues",
            params={"scope": "everything"},
            timeout=30.0,
        ).status_code
        == 422
    )
    assert (
        httpx.get(
            f"{server}/characters/{character}/issues",
            params={"page": 0},
            timeout=30.0,
        ).status_code
        == 422
    )
    assert request_log_count(db) == log_before


def test_co_occurrence_is_an_intersection(
    server: str, db: psycopg.Connection
) -> None:
    log_before = request_log_count(db)
    character = character_id(db, cv=MONTOYA_CV)
    compare = character_id(db, cv=SAGE_CV)
    response = httpx.get(
        f"{server}/characters/co-occur",
        params={"a": character, "b": compare, "page_size": 100},
        timeout=30.0,
    )
    assert response.status_code == 200
    body = response.json()
    # D101: ids and SQL, not typed names. The person's name used to be spelt out here
    # without its accent, which is a fact about the row rather than about the page.
    assert body["a"]["id"] == character
    assert body["a"]["name"] == direct_name(db, character)
    assert body["b"]["id"] == compare

    with db.cursor() as cur:
        cur.execute(
            "select gcd_issue_id from character_issue where canonical_character_id = %s"
            " intersect"
            " select gcd_issue_id from character_issue where canonical_character_id = %s"
            " order by 1",
            (character, compare),
        )
        expected_issues = [row[0] for row in cur.fetchall()]
        # D101: the series the shared issues belong to, read from the GCD dump rather
        # than typed. This used to assert the set was exactly {"52"}, which is a fact
        # about two rows' credits, not about the intersection.
        cur.execute(
            "select distinct coalesce(nullif(gs.name, ''), 'Unknown series')"
            " from gcd.gcd_issue gi"
            " join gcd.gcd_series gs on gs.id = gi.series_id"
            " where gi.id = any(%s)"
            " order by 1",
            (expected_issues,),
        )
        expected_series = {row[0] for row in cur.fetchall()}
    assert body["total"] == len(expected_issues)
    assert len(body["items"]) == len(expected_issues)
    assert len({item["gcd_issue_id"] for item in body["items"]}) == len(expected_issues)
    assert {item["gcd_issue_id"] for item in body["items"]} == set(expected_issues)
    assert {item["series_name"] for item in body["items"]} == expected_series

    # An unknown character on either side is a 422, not an empty list.
    assert (
        httpx.get(
            f"{server}/characters/co-occur",
            params={"a": character, "b": UNKNOWN_ID},
            timeout=30.0,
        ).status_code
        == 422
    )
    assert (
        httpx.get(
            f"{server}/characters/co-occur",
            params={"a": UNKNOWN_ID, "b": compare},
            timeout=30.0,
        ).status_code
        == 422
    )
    assert (
        httpx.get(
            f"{server}/characters/co-occur",
            params={"a": character, "b": compare, "page": 0},
            timeout=30.0,
        ).status_code
        == 422
    )
    assert request_log_count(db) == log_before
