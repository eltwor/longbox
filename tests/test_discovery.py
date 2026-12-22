"""M16 done-check: the DC catalogue from one publisher call, and its read API."""

from __future__ import annotations

import os
import re
import shutil
import subprocess

import psycopg
import pytest
from fastapi.testclient import TestClient
from longbox.api.app import app
from longbox.comicvine.client import (
    ComicVineClient,
    RecordedDiscoveryTransport,
    RecordingBudget,
)
from longbox.comicvine.discovery import (
    enrich_volumes,
    load_catalog,
    pending_volume_ids,
)

from support import ROOT

FIXTURE = ROOT / "fixtures" / "comicvine" / "discovery.json"

# ComicVine volume ids run to about 1.4M; nothing real lives up here.
SYNTHETIC_BAND = 990_000_000
SNAPSHOT_TABLES = (
    "user_issue_read",
    "user_reading_list",
    "user_reading_list_issue",
    "canonical_issue",
    "canonical_series",
    "issue_crosswalk",
    "canonical_edition",
    "edition_issue",
    "canonical_character",
    "character_issue",
)


@pytest.fixture(scope="module")
def conn():
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    with psycopg.connect(url) as connection:
        yield connection


@pytest.fixture(autouse=True)
def clean_synthetic(conn: psycopg.Connection):
    """No test starts with another test's synthetic volumes in the catalogue."""
    with conn.cursor() as cur:
        cur.execute(
            "delete from cv.catalog_volume where cv_volume_id >= %s",
            (SYNTHETIC_BAND,),
        )
    conn.commit()
    yield
    with conn.cursor() as cur:
        cur.execute(
            "delete from cv.catalog_volume where cv_volume_id >= %s",
            (SYNTHETIC_BAND,),
        )
    conn.commit()


def recorded_client() -> tuple[ComicVineClient, RecordedDiscoveryTransport]:
    transport = RecordedDiscoveryTransport.from_file(FIXTURE)
    budget = RecordingBudget()
    client = ComicVineClient("recorded", transport=transport, budget=budget)
    return client, transport


def fingerprint(conn: psycopg.Connection) -> dict[str, tuple[int, str]]:
    result: dict[str, tuple[int, str]] = {}
    with conn.cursor() as cur:
        for table in SNAPSHOT_TABLES:
            cur.execute(
                f"select count(*), md5(coalesce(string_agg(t::text, '|' "
                f"order by t::text), '')) from {table} t"
            )
            result[table] = cur.fetchone()
    return result


def synthetic_ids(conn: psycopg.Connection) -> list[int]:
    with conn.cursor() as cur:
        cur.execute(
            "select cv_volume_id from cv.catalog_volume "
            "where cv_volume_id >= %s order by cv_volume_id",
            (SYNTHETIC_BAND,),
        )
        return [row[0] for row in cur.fetchall()]


def test_load_is_one_publisher_call_and_is_idempotent(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.catalog_volume")
        before = cur.fetchone()[0]

    client, transport = recorded_client()
    first = load_catalog(conn, client)

    assert first.stubs == 50
    assert first.inserted == 50
    assert first.catalogue == before + 50

    # One call, to the publisher, asking for its volumes. The list endpoint that
    # filters by publisher is the mistake this milestone exists to avoid.
    assert len(transport.requested) == 1
    endpoint = transport.requested[0]
    assert endpoint.startswith("publisher/4010-10/?")
    assert "field_list=id%2Cname%2Cvolumes" in endpoint
    assert "filter=publisher" not in endpoint

    again_client, again_transport = recorded_client()
    second = load_catalog(conn, again_client)
    assert second.inserted == 0
    assert second.existing == 50
    assert len(again_transport.requested) == 1
    assert synthetic_ids(conn) == [SYNTHETIC_BAND + 1 + index for index in range(50)]


def test_one_recorded_page_enriches_exactly_its_fifty_volumes(
    conn: psycopg.Connection,
) -> None:
    loader, _ = recorded_client()
    load_catalog(conn, loader)
    ids = synthetic_ids(conn)
    assert len(ids) == 50

    client, transport = recorded_client()
    seen, updated = enrich_volumes(conn, client, ids)
    # The page also lists two volumes the publisher never named; they are the
    # catalogue's business to ignore, not to invent.
    assert seen == 52
    assert updated == 50
    assert len(transport.requested) == 1
    assert transport.requested[0].startswith("volumes/?")
    assert "filter=id%3A" in transport.requested[0]
    assert "%7C" in transport.requested[0]

    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from cv.catalog_volume "
            "where cv_volume_id >= %s and enriched",
            (SYNTHETIC_BAND,),
        )
        assert cur.fetchone()[0] == 50
        cur.execute(
            "select count(*) from cv.catalog_volume where cv_volume_id in (%s, %s)",
            (SYNTHETIC_BAND + 501, SYNTHETIC_BAND + 502),
        )
        assert cur.fetchone()[0] == 0
        cur.execute(
            "select name, count_of_issues, start_year, date_last_updated, "
            "first_issue_id, last_issue_id, cover_url, deck, publisher_id, "
            "publisher_name, enriched from cv.catalog_volume "
            "where cv_volume_id = %s",
            (SYNTHETIC_BAND + 1,),
        )
        row = cur.fetchone()
        cur.execute(
            "select md5(string_agg(t::text, '|' order by t::text)) "
            "from (select * from cv.catalog_volume where cv_volume_id >= %s) t",
            (SYNTHETIC_BAND,),
        )
        before = cur.fetchone()[0]

    assert row[0] == "zz-syn-001"
    assert row[1] == 6
    assert row[2] == 1990
    assert row[3] == "2026-11-20 10:00:00"
    assert row[4] == 700_000_001
    assert row[5] == 700_000_901
    assert row[6].endswith("/zz-1.jpg")
    assert row[7] == "Synthetic volume 1."
    assert row[8] == 10
    assert row[9] == "DC Comics"
    assert row[10] is True

    # The same page again writes nothing at all — not even a timestamp.
    client_again, _ = recorded_client()
    seen_again, updated_again = enrich_volumes(conn, client_again, ids)
    assert (seen_again, updated_again) == (52, 0)
    with conn.cursor() as cur:
        cur.execute(
            "select md5(string_agg(t::text, '|' order by t::text)) "
            "from (select * from cv.catalog_volume where cv_volume_id >= %s) t",
            (SYNTHETIC_BAND,),
        )
        assert cur.fetchone()[0] == before


def test_the_queue_is_the_unenriched_rows_in_name_order(
    conn: psycopg.Connection,
) -> None:
    loader, _ = recorded_client()
    load_catalog(conn, loader)
    ids = synthetic_ids(conn)
    client, _ = recorded_client()
    enrich_volumes(conn, client, ids[:10])

    with conn.cursor() as cur:
        cur.execute(
            "select cv_volume_id from cv.catalog_volume where not enriched "
            "order by lower(name), cv_volume_id"
        )
        queued = [row[0] for row in cur.fetchall()]
        cur.execute(
            "select cv_volume_id from cv.catalog_volume "
            "where not enriched and cv_volume_id >= %s "
            "order by lower(name), cv_volume_id",
            (SYNTHETIC_BAND,),
        )
        synthetic_queued = [row[0] for row in cur.fetchall()]

    assert pending_volume_ids(conn, 10) == queued[:10]
    # Ten synthetic volumes were enriched, so the queue holds the other forty,
    # still in name order. Real names sort before "zz-…" and stay queued too.
    assert synthetic_queued == ids[10:]
    assert all(value < SYNTHETIC_BAND for value in queued[: len(queued) - 40])


def test_read_api_is_deterministic_paginated_and_local(
    conn: psycopg.Connection,
) -> None:
    with TestClient(app) as client:
        with conn.cursor() as cur:
            cur.execute("select count(*) from cv.catalog_volume")
            catalogue = cur.fetchone()[0]
            cur.execute("select count(*) from cv.request_log")
            log_before = cur.fetchone()[0]

        first = client.get("/discovery/volumes")
        second = client.get("/discovery/volumes")
        assert first.status_code == 200 and second.status_code == 200
        first_body = first.json()
        second_body = second.json()
        assert first_body == second_body
        assert first_body["page"] == 1
        assert first_body["page_size"] == 50
        assert len(first_body["items"]) == 50
        assert first_body["total"] == catalogue == second_body["total"]

        page_two = client.get("/discovery/volumes", params={"page": 2}).json()
        assert len(page_two["items"]) == 50
        assert page_two["total"] == first_body["total"]
        page_one_ids = {item["cv_volume_id"] for item in first_body["items"]}
        page_two_ids = {item["cv_volume_id"] for item in page_two["items"]}
        assert page_one_ids.isdisjoint(page_two_ids)

        # Order is lower(name) then id, on every page. Compare against the
        # database's own collation rather than Python's: Postgres sorts
        # punctuation differently, and the database is the contract.
        with conn.cursor() as cur:
            cur.execute(
                "select cv_volume_id from cv.catalog_volume "
                "order by lower(name), cv_volume_id limit 100"
            )
            expected = [row[0] for row in cur.fetchall()]
        assert [
            item["cv_volume_id"] for item in first_body["items"] + page_two["items"]
        ] == expected

        filtered = client.get(
            "/discovery/volumes", params={"q": "batman", "page_size": 100}
        ).json()
        assert 0 < filtered["total"] < first_body["total"]
        assert all("batman" in item["name"].lower() for item in filtered["items"])
        assert filtered["total"] >= len(filtered["items"])

        missing = client.get("/discovery/volumes", params={"q": "zzz-no-such"}).json()
        assert missing["total"] == 0
        assert missing["items"] == []

        # A quote is a string, not syntax.
        quoted = client.get(
            "/discovery/volumes", params={"q": "'; drop table cv.catalog_volume; --"}
        )
        assert quoted.status_code == 200
        assert quoted.json()["total"] == 0

        # Ownership is derived from cv.volume, row by row — and is not a column
        # anybody can set.
        with conn.cursor() as cur:
            cur.execute("select cv_volume_id from cv.volume")
            owned_ids = {row[0] for row in cur.fetchall()}
            cur.execute(
                "select cv.name from cv.catalog_volume cv "
                "join cv.volume v on v.cv_volume_id = cv.cv_volume_id "
                "order by lower(cv.name), cv.cv_volume_id limit 1"
            )
            owned_name = cur.fetchone()[0]
        assert owned_ids
        for item in first_body["items"]:
            assert item["owned"] is (item["cv_volume_id"] in owned_ids)
        found = client.get(
            "/discovery/volumes", params={"q": owned_name, "page_size": 100}
        ).json()
        assert any(item["owned"] for item in found["items"]), owned_name

        for bad in (
            {"page": 0},
            {"page": -1},
            {"page_size": 0},
            {"page_size": 101},
            {"page_size": 500},
        ):
            assert client.get("/discovery/volumes", params=bad).status_code == 422, bad

        # Serving the catalogue is a database read, not an API call.
        with conn.cursor() as cur:
            cur.execute("select count(*) from cv.request_log")
            assert cur.fetchone()[0] == log_before


def test_request_log_shows_the_publisher_call_and_never_the_forbidden_filter(
    conn: psycopg.Connection,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from cv.request_log "
            "where endpoint like 'publisher/4010-10/%'"
        )
        assert cur.fetchone()[0] >= 1, "the live load never called the publisher"

        cur.execute(
            "select id, endpoint from cv.request_log "
            "where endpoint like 'volumes/%' and endpoint like '%filter=publisher%' "
            "order by id"
        )
        forbidden = cur.fetchall()
    # Four rows from M9's measurement on 2026-11-21 (reports/M9.md), kept as
    # history. M16 adds none: the ids stop at the M13-era log.
    assert [row[0] for row in forbidden] == [10, 11, 12, 13], forbidden
    assert all("filter=publisher%3A" in row[1] for row in forbidden)


def test_discovery_writes_nothing_outside_its_own_table(
    conn: psycopg.Connection,
) -> None:
    before = fingerprint(conn)

    loader, _ = recorded_client()
    load_catalog(conn, loader)
    client, _ = recorded_client()
    enrich_volumes(conn, client, synthetic_ids(conn))

    assert fingerprint(conn) == before, (
        "the discovery module touched a user, canonical or derived table"
    )


# ---------------------------------------------------------------------------
# D227: the box ranks the exact title first, and a year typed into it narrows the
# search to that year. D230: the box matches words, not raw text, so the name and
# the box are reduced to the same words before either rule runs. The names are
# seeded in the synthetic band so the catalogue keeps its own "Nightwing" rows;
# `clean_synthetic` takes them back out.
# ---------------------------------------------------------------------------

RANK_VOLUMES = (
    (SYNTHETIC_BAND + 101, "Nightwing", 1995),
    (SYNTHETIC_BAND + 102, "Nightwing", 2011),
    (SYNTHETIC_BAND + 103, "Batman/Nightwing", 2011),
    (SYNTHETIC_BAND + 104, "Nightwing and Robin", 2011),
)


def seed_rank_names(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        for cv_volume_id, name, start_year in RANK_VOLUMES:
            cur.execute(
                "insert into cv.catalog_volume"
                " (cv_volume_id, name, start_year, count_of_issues)"
                " values (%s, %s, %s, 1)",
                (cv_volume_id, name, start_year),
            )
    conn.commit()


#: D230's pinned names, seeded beside D227's so the box has the titles the owner
#: typed about. The real catalogue holds rows of these names too, which is why the
#: pins check that the seed *is in* the answer rather than that it is alone in it.
WORD_VOLUMES = (
    (SYNTHETIC_BAND + 201, "Nightwing: Rough Justice", 2011),
    (SYNTHETIC_BAND + 202, "Batman/Superman: World's Finest", 2011),
    (SYNTHETIC_BAND + 203, "La Ligue androïde", 2011),
)


def seed_word_names(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        for cv_volume_id, name, start_year in WORD_VOLUMES:
            cur.execute(
                "insert into cv.catalog_volume"
                " (cv_volume_id, name, start_year, count_of_issues)"
                " values (%s, %s, %s, 1)",
                (cv_volume_id, name, start_year),
            )
    conn.commit()


#: The apostrophe is an elision, not a word boundary: "World's" is the word "worlds".
#: Both boxes elide it, so `worlds` finds the title — D230's pinned example.
APOSTROPHES = str.maketrans("", "", "'\u2019")


def words(text: str) -> list[str]:
    """D230: the words a name or a box reduces to — lowercase, non-alnum a space.

    The test's own copy of the rule, in Python, so a pin compares the SQL against an
    independent reading of the claim instead of against the SQL's own regex.
    """
    return [
        word
        for word in re.split(r"[\W_]+", text.lower().translate(APOSTROPHES))
        if word
    ]


def matches(name: str, wanted: list[str]) -> bool:
    """Every word of the box starts a word of the name — the whole of D230's rule."""
    title = words(name)
    return all(any(word.startswith(token) for word in title) for token in wanted)


def matching_ids(
    conn: psycopg.Connection, pattern: str, year: int | None = None
) -> list[int]:
    """The volumes the box matches, in HEAD's order — `lower(name), cv_volume_id`.

    The set is decided here in Python and the order is decided by the database, so
    the two halves of the expectation are each stated once: what should be in it,
    and the order today's page has always put it in.
    """
    wanted = words(pattern)
    with conn.cursor() as cur:
        cur.execute(
            "select cv.cv_volume_id, cv.name, cv.start_year from cv.catalog_volume cv"
            " where not exists (select 1 from user_cv_volume_hidden h"
            " where h.cv_volume_id = cv.cv_volume_id)"
        )
        keep = [
            cv_volume_id
            for cv_volume_id, name, start_year in cur.fetchall()
            if (year is None or start_year == year) and matches(name, wanted)
        ]
        if not keep:
            return []
        cur.execute(
            "select cv_volume_id from cv.catalog_volume"
            " where cv_volume_id = any(%s)"
            " order by lower(name), cv_volume_id",
            (keep,),
        )
        return [row[0] for row in cur.fetchall()]


def like_ids(conn: psycopg.Connection, pattern: str) -> list[int]:
    """HEAD's filter — `lower(name) like '%q%'` — kept to prove what D230 changed.

    A query that is a whole word of a title matches the same rows both ways; a
    fragment of one does not, and that difference is the block.
    """
    with conn.cursor() as cur:
        cur.execute(
            "select cv.cv_volume_id from cv.catalog_volume cv"
            " where lower(cv.name) like %s"
            " and not exists (select 1 from user_cv_volume_hidden h"
            " where h.cv_volume_id = cv.cv_volume_id)"
            " order by lower(cv.name), cv.cv_volume_id",
            (f"%{pattern.lower()}%",),
        )
        return [row[0] for row in cur.fetchall()]


def ranked(ids: list[int], names: dict[int, str], pattern: str) -> list[int]:
    """D227's order, on D230's normalized strings: exact, then prefix, then the rest.

    `sorted` is stable, so each class keeps the order it arrived in — which is why
    `ids` has to be HEAD's order.
    """
    wanted = " ".join(words(pattern))

    def rank(cv_volume_id: int) -> int:
        name = " ".join(words(names[cv_volume_id]))
        if name == wanted:
            return 0
        return 1 if name.startswith(wanted) else 2

    return sorted(ids, key=rank)


def ongoing_count(
    conn: psycopg.Connection, pattern: str, year: int | None = None
) -> int:
    """The chip's own count: the same word rule, over the ongoing volumes."""
    wanted = words(pattern)
    sql = (
        "select cv.cv_volume_id, cv.name from cv.catalog_volume cv"
        " where exists (select 1 from canonical_series cs"
        " join gcd.gcd_series gs on gs.id = cs.gcd_series_id"
        " where cs.cv_volume_id = cv.cv_volume_id"
        " and coalesce(gs.is_current, 0) = 1)"
        " and not exists (select 1 from user_cv_volume_hidden h"
        " where h.cv_volume_id = cv.cv_volume_id)"
    )
    if year is not None:
        sql += " and cv.start_year = %s"
    with conn.cursor() as cur:
        cur.execute(sql, (year,) if year is not None else ())
        return sum(1 for _, name in cur.fetchall() if matches(name, wanted))


def discover(client: TestClient, query: str, page_size: int = 100) -> dict:
    response = client.get(
        "/discovery/volumes", params={"q": query, "page_size": page_size}
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_the_exact_name_leads_and_the_rest_keeps_todays_order(
    conn: psycopg.Connection,
) -> None:
    seed_rank_names(conn)
    with TestClient(app) as client:
        payload = discover(client, "Nightwing")

    ids = [item["cv_volume_id"] for item in payload["items"]]
    names = {item["cv_volume_id"]: item["name"] for item in payload["items"]}
    expected = matching_ids(conn, "Nightwing")
    assert payload["total"] == len(expected), "the name filter is not today's"
    assert ids == ranked(expected, names, "Nightwing")
    assert len(ids) == payload["total"], "the page does not hold the whole answer"

    # The owner's own words: the first result is "Nightwing" and nothing else.
    assert names[expected[0]].lower() != "nightwing", "HEAD already led with it"
    assert names[ids[0]] == "Nightwing"

    exact = [cv_volume_id for cv_volume_id in ids if names[cv_volume_id] == "Nightwing"]
    assert len(exact) >= 3
    assert ids[: len(exact)] == exact, "an exact name sorts behind a longer one"
    # Both seeded years are in the leading block, alphabetical among themselves.
    assert SYNTHETIC_BAND + 101 in exact and SYNTHETIC_BAND + 102 in exact
    # "Batman/Nightwing" sorts first alphabetically and is still behind them.
    assert ids.index(SYNTHETIC_BAND + 103) > ids.index(SYNTHETIC_BAND + 102)
    assert ids.index(SYNTHETIC_BAND + 104) > ids.index(SYNTHETIC_BAND + 102)


def test_a_year_in_the_box_narrows_the_page_the_total_and_the_chip(
    conn: psycopg.Connection,
) -> None:
    seed_rank_names(conn)
    with TestClient(app) as client:
        wide = discover(client, "Nightwing")
        narrow = discover(client, "Nightwing 2011")
        # A name whose ongoing volumes exist in other years: the chip has to narrow
        # too, or it offers a count the pressed chip cannot show.
        wide_chip = discover(client, "Batman")
        narrow_chip = discover(client, "Batman 2022")

    expected = matching_ids(conn, "Nightwing", 2011)
    ids = [item["cv_volume_id"] for item in narrow["items"]]
    names = {item["cv_volume_id"]: item["name"] for item in narrow["items"]}
    assert narrow["total"] == len(expected) > 0
    assert narrow["total"] < wide["total"], "the year did not narrow the search"
    assert all(item["start_year"] == 2011 for item in narrow["items"])
    assert ids == ranked(expected, names, "Nightwing")
    assert names[ids[0]] == "Nightwing", "the exact name does not lead the year"

    found = set(ids)
    assert SYNTHETIC_BAND + 102 in found
    assert SYNTHETIC_BAND + 101 not in found, "the 1995 name survived a 2011 search"
    assert SYNTHETIC_BAND + 103 in found and SYNTHETIC_BAND + 104 in found

    # The chip is the same year filter: without it the count is a different number.
    assert narrow_chip["ongoing_total"] == ongoing_count(conn, "Batman", 2022)
    assert wide_chip["ongoing_total"] == ongoing_count(conn, "Batman")
    assert wide_chip["ongoing_total"] > narrow_chip["ongoing_total"] > 0
    assert narrow_chip["ongoing_total"] <= narrow_chip["total"]


def test_the_box_is_case_insensitive_in_the_rank_and_in_the_filter(
    conn: psycopg.Connection,
) -> None:
    seed_rank_names(conn)
    with TestClient(app) as client:
        title = discover(client, "Nightwing")
        lower = discover(client, "nightwing")
        upper = discover(client, "NIGHTWING")
        mixed = discover(client, "nIgHtWiNg 2011")
        year = discover(client, "Nightwing 2011")

    def ids(payload: dict) -> list[int]:
        return [item["cv_volume_id"] for item in payload["items"]]

    assert ids(lower) == ids(title) == ids(upper)
    assert lower["total"] == title["total"] == upper["total"]
    assert ids(mixed) == ids(year)
    assert mixed["total"] == year["total"]


def test_a_whole_word_query_keeps_todays_set_and_a_fragment_stops_matching(
    conn: psycopg.Connection,
) -> None:
    """D230: the box matches words. A query that *is* a word keeps HEAD's rows; a
    fragment of one no longer does — "wing" stops finding "Nightwing", which is the
    cost of matching word by word and is why `ju` finds "Justice"."""
    seed_rank_names(conn)
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        log_before = cur.fetchone()[0]

    with TestClient(app) as client:
        # A word of the title: the same rows HEAD's `like '%q%'` returned.
        for pattern in ("nightwing", "batman", "2099"):
            assert discover(client, pattern)["total"] == len(
                matching_ids(conn, pattern)
            ), pattern
            assert matching_ids(conn, pattern) == like_ids(conn, pattern), (
                f"{pattern} is a whole word, so the word rule keeps HEAD's set"
            )

        # A fragment: HEAD matched it inside a longer word, the word rule does not.
        wing = discover(client, "wing")
        assert [item["cv_volume_id"] for item in wing["items"]] == matching_ids(
            conn, "wing"
        )
        assert len(like_ids(conn, "wing")) > len(matching_ids(conn, "wing"))
        assert not any("nightwing" in item["name"].lower() for item in wing["items"])

        # A name that is also a word inside longer ones still leads its own block.
        batman = discover(client, "batman")
        ids = [item["cv_volume_id"] for item in batman["items"]]
        names = {item["cv_volume_id"]: item["name"] for item in batman["items"]}
        exact = [
            cv_volume_id for cv_volume_id in ids if names[cv_volume_id] == "Batman"
        ]
        assert exact and ids[: len(exact)] == exact
        assert all("batman" in item["name"].lower() for item in batman["items"])

    # Ranking and filtering are a database read: not one ComicVine call.
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        assert cur.fetchone()[0] == log_before


def test_a_query_that_is_only_a_year_is_a_year_search(conn: psycopg.Connection) -> None:
    """D227's guard: the token is taken out of the box, so the name pattern is empty.

    A title that is itself a year is therefore unsearchable by name — recorded in
    reports/D227.md as the cost of "type a year in the same box".
    """
    with TestClient(app) as client:
        none = discover(client, "2099")
        year = discover(client, "2011")

    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from cv.catalog_volume cv where cv.start_year = 2011"
            " and not exists (select 1 from user_cv_volume_hidden h"
            " where h.cv_volume_id = cv.cv_volume_id)"
        )
        expected = cur.fetchone()[0]

    assert none["total"] == 0 and none["items"] == []
    assert year["total"] == expected > 0
    assert all(item["start_year"] == 2011 for item in year["items"])


def ids_of(payload: dict) -> list[int]:
    return [item["cv_volume_id"] for item in payload["items"]]


def test_the_box_matches_word_prefixes_whatever_the_order(
    conn: psycopg.Connection,
) -> None:
    """D230's own examples: the owner's two titles, found the way he typed them."""
    seed_word_names(conn)
    with TestClient(app) as client:
        rough = discover(client, "nightwing rough ju")
        swapped = discover(client, "ju rough nightwing")
        worlds = discover(client, "batman superman worlds")

    for payload, query in (
        (rough, "nightwing rough ju"),
        (swapped, "ju rough nightwing"),
        (worlds, "batman superman worlds"),
    ):
        expected = matching_ids(conn, query)
        assert payload["total"] == len(expected), query
        assert ids_of(payload) == ranked(
            expected,
            {item["cv_volume_id"]: item["name"] for item in payload["items"]},
            query,
        ), query
        assert len(ids_of(payload)) == payload["total"], "the page holds the answer"

    # "ju" starts "justice": the seeded title is in the answer.
    assert SYNTHETIC_BAND + 201 in ids_of(rough)
    # Word order is not part of the question: the same three words, the same set.
    assert ids_of(swapped) == ids_of(rough)
    # The apostrophe is elided and the slash is a separator, so "worlds" is a word.
    assert SYNTHETIC_BAND + 202 in ids_of(worlds)


def test_a_box_of_symbols_is_the_empty_box_and_star_stops_being_a_wildcard(
    conn: psycopg.Connection,
) -> None:
    """D230 replaces the LIKE: `%` and `_` are separators now, not syntax.

    The whole payload is compared, not just the total: an empty box and a box of
    nothing but separators have to be the same page, row for row. That also keeps
    D227's own guard — the year predicate — out of the answer, because neither box
    holds a year.
    """
    with TestClient(app) as client:
        empty = discover(client, "")
        symbols = discover(client, "!!!")
        wildcards = discover(client, "%_")
        spaced = discover(client, "   ")

    assert symbols == empty, "a symbols-only box is not the empty box"
    assert wildcards == empty, "`%` and `_` are still wildcards"
    assert spaced == empty
    expected = matching_ids(conn, "")
    assert empty["total"] == len(expected)
    assert ids_of(empty) == expected[: len(ids_of(empty))], "the page is HEAD's page"

    # A trailing `%` is a separator, so the box is the word before it — not "any
    # title that starts with nightwing and then anything".
    with TestClient(app) as client:
        assert discover(client, "nightwing%") == discover(client, "nightwing")


def test_the_year_and_the_words_combine(conn: psycopg.Connection) -> None:
    """D227 parses first, then D230 matches: `nightwing 2011 rough` is both."""
    seed_word_names(conn)
    with TestClient(app) as client:
        combined = discover(client, "nightwing 2011 rough")
        words_only = discover(client, "nightwing rough")
        other_year = discover(client, "nightwing 1998 rough")

    expected = matching_ids(conn, "nightwing rough", 2011)
    assert combined["total"] == len(expected) > 0
    assert ids_of(combined) == ranked(
        expected,
        {item["cv_volume_id"]: item["name"] for item in combined["items"]},
        "nightwing rough",
    )
    assert all(item["start_year"] == 2011 for item in combined["items"])
    assert SYNTHETIC_BAND + 201 in ids_of(combined)
    assert combined["total"] < words_only["total"], "the year did not narrow"
    assert SYNTHETIC_BAND + 201 not in ids_of(other_year)


def test_the_chip_counts_the_same_words(conn: psycopg.Connection) -> None:
    """The chip's number is the page's predicate: three statements, one rule."""
    seed_word_names(conn)
    with TestClient(app) as client:
        worlds = discover(client, "batman superman worlds")

    assert worlds["ongoing_total"] == ongoing_count(conn, "batman superman worlds")
    assert worlds["ongoing_total"] <= worlds["total"]


def test_an_accented_letter_is_a_letter_in_the_sql(conn: psycopg.Connection) -> None:
    """D230's locale pin: `[:alnum:]` has to keep "ï", or the two boxes disagree.

    Python's `\\w` and JavaScript's `\\p{L}` treat the accent as a letter, so the SQL
    must too — with `[:alnum:]` that depends on the database's ctype. This is the
    pin that turns an assumption into a failure if a rebuild changes it.
    """
    seed_word_names(conn)
    with TestClient(app) as client:
        accented = discover(client, "androïde")
        plain = discover(client, "androide")

    assert SYNTHETIC_BAND + 203 in ids_of(accented), (
        "the SQL split 'androïde' on the accent; the locale does not keep [:alnum:]"
    )
    assert accented["total"] == len(matching_ids(conn, "androïde"))
    # The accent is part of the word: the unaccented query is a different word.
    assert SYNTHETIC_BAND + 203 not in ids_of(plain)


SERVER_DEADLINE = 30.0


def test_the_discover_view_renders_the_catalogue(
    conn: psycopg.Connection, server: str
) -> None:
    """jsdom, not a browser: the real page against the real server, one render."""
    with conn.cursor() as cur:
        cur.execute(
            "select cv.name from cv.catalog_volume cv "
            "join cv.volume v on v.cv_volume_id = cv.cv_volume_id "
            "order by lower(cv.name), cv.cv_volume_id limit 1"
        )
        owned_name = cur.fetchone()[0]

    # One synthetic unenriched Batman row for the card assertion; clean_synthetic
    # removes the synthetic band before and after this test.
    with conn.cursor() as cur:
        cur.execute(
            "insert into cv.catalog_volume"
            " (cv_volume_id, name, enriched, count_of_issues, start_year, cover_url)"
            " values (%s, %s, false, null, null, null)",
            (SYNTHETIC_BAND + 301, "Batman"),
        )
    conn.commit()

    binary = shutil.which("node")
    assert binary, "node is not installed"
    vitest = ROOT / "frontend" / "node_modules" / "vitest" / "vitest.mjs"
    assert vitest.exists(), "frontend dependencies are not installed; run npm install"

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": server,
            "LONGBOX_TEST_OWNED_NAME": owned_name,
        }
    )
    result = subprocess.run(
        [binary, str(vitest), "run", "src/discover.test.tsx"],
        cwd=ROOT / "frontend",
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
