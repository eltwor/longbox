"""M22 done-check, as D3 left it: the shelf's stored marks, in the UI."""

from __future__ import annotations

import json
import os

import psycopg
import pytest
from longbox.api.library import load_gallery

from support import jsdom

# A tagged series, and the tag the chip row must offer.
TAG = "post_crisis"

# A character and a volume for the M20 vocabulary check.
CHARACTER_CV = 3716
OWNED_VOLUME = "Action Comics"


SERVER_DEADLINE = 30.0


def table_digest(conn: psycopg.Connection, table: str, order: str) -> tuple[int, str]:
    with conn.cursor() as cur:
        cur.execute(
            f"select count(*), md5(coalesce(string_agg(t::text, '|' "
            f"order by {order}), '')) from {table} t"
        )
        return cur.fetchone()


GUARDED = (
    ("user_series_reading", "t.canonical_series_id"),
    ("user_series_favourite", "t.canonical_series_id"),
    ("user_series_tag", "t.canonical_series_id, t.tag"),
    ("user_issue_read", "t.canonical_issue_id"),
    ("canonical_series", "t.id"),
    ("canonical_issue", "t.id"),
)


def snapshot(conn: psycopg.Connection) -> dict[str, tuple[int, str]]:
    return {table: table_digest(conn, table, order) for table, order in GUARDED}


@pytest.fixture(scope="module", autouse=True)
def guard(db):
    before = snapshot(db)
    yield
    after = snapshot(db)
    for table, _ in GUARDED:
        assert after[table] == before[table], f"{table} moved during the run"


def reading_series(conn: psycopg.Connection) -> tuple[int, str]:
    """A series the Reading tab lists, by the tab's own rule (D20)."""
    for volume in load_gallery(conn).volumes:
        if volume.in_reading and volume.name:
            return volume.canonical_series_id, volume.name
    raise AssertionError("nothing is in the Reading tab, so the tab cannot be read")


def tagged_series(conn: psycopg.Connection, tag: str) -> int:
    """One series carrying the tag, which the chip row must be able to show."""
    with conn.cursor() as cur:
        cur.execute(
            "select canonical_series_id from user_series_tag where tag = %s "
            "order by canonical_series_id limit 1",
            (tag,),
        )
        row = cur.fetchone()
        assert row is not None, f"no series carries the tag {tag!r}"
        return row[0]


def tag_count(conn: psycopg.Connection, tag: str) -> int:
    with conn.cursor() as cur:
        cur.execute("select count(*) from user_series_tag where tag = %s", (tag,))
        return cur.fetchone()[0]


def test_the_marks_the_page_shows_and_the_one_it_writes(
    server: str, db: psycopg.Connection
) -> None:
    reading, reading_name = reading_series(db)
    tags = tagged_series(db, TAG)
    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_character where cv_character_id = %s",
            (CHARACTER_CV,),
        )
        character = cur.fetchone()[0]

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": server,
            "LONGBOX_TEST_READING_SERIES": str(reading),
            "LONGBOX_TEST_READING_NAME": reading_name,
            "LONGBOX_TEST_TAG_SERIES": str(tags),
            "LONGBOX_TEST_TAG": TAG,
            "LONGBOX_TEST_TAG_COUNT": str(tag_count(db, TAG)),
            "LONGBOX_TEST_CHARACTER": str(character),
            "LONGBOX_TEST_CHARACTER_SEARCH": "montoya",
            "LONGBOX_TEST_OWNED_VOLUME": OWNED_VOLUME,
        }
    )
    result = jsdom("src/shelf.test.tsx", env=env, timeout=600)
    requests: list[dict] = []
    for line in result.stdout.splitlines():
        if "REQUESTS" in line:
            print(line.strip())
            requests = json.loads(line.split("REQUESTS", 1)[1].strip())
    assert result.returncode == 0, result.stdout + result.stderr

    def calls(method: str, suffix: str) -> list[dict]:
        return [
            call
            for call in requests
            if call["method"] == method and call["url"].endswith(suffix)
        ]

    # Favourite: written from the card's star, once on and once off, on the same
    # volume — the page chose which one, and the two calls must agree.
    puts = [call for call in requests if call["method"] == "PUT" and call["url"].endswith("/favourite")]
    deletes = [
        call
        for call in requests
        if call["method"] == "DELETE" and call["url"].endswith("/favourite")
    ]
    assert [call["status"] for call in puts] == [200]
    assert [call["status"] for call in deletes] == [200]
    assert puts[0]["url"] == deletes[0]["url"], "the star was not put back on the same volume"

    # Reading and tags: shown, never written from this page any more.
    assert calls("PUT", f"/series/{reading}/reading") == []
    assert calls("DELETE", f"/series/{reading}/reading") == []
    assert calls("PUT", f"/series/{tags}/tags") == []
    assert calls("DELETE", f"/series/{tags}/tags") == []

    # Every write was followed by a gallery refetch, which is how the tab counts
    # and the star come back from the server rather than from the click.
    gallery_reads = [
        call for call in requests if call["url"].endswith("/library/gallery")
    ]
    assert len(gallery_reads) >= 3
    assert all(call["status"] == 200 for call in gallery_reads)

    # Nothing leaked, and the shelf's read marks were never touched.
    with db.cursor() as cur:
        # The favourite was starred and unstarred, so nothing may be left behind.
        starred = int(puts[0]["url"].rsplit("/", 2)[-2])
        cur.execute(
            "select 1 from user_series_favourite where canonical_series_id = %s",
            (starred,),
        )
        assert cur.fetchone() is None, "the star left a favourite behind"
