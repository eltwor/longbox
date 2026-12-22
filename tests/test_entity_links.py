"""D19 done-check: every entity reference opens the thing it names."""

from __future__ import annotations

import os
from collections.abc import Iterator

import httpx
import psycopg
import pytest

from support import jsdom, token as _token
from longbox.character_stats import refresh_reads

SECRET = "d19-links-secret"

#: One record per surface. Each is asserted below before it is used, so a library
#: that moves says which premise broke rather than failing somewhere in the UI.
EDITION = 1894  # "Superman in Action Comics": reprints a volume with a page
CHARACTER = 465316  # a character with 22 shelf issues in "52"
CREATOR = 17  # a creator whose grouped rows are all owned volumes
VOLUME = 18053  # "52", on the shelf, with a table and a scroller
ISSUE = 8  # the first issue of "52"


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


@pytest.fixture(scope="module", autouse=True)
def restored(db: psycopg.Connection) -> Iterator[None]:
    """The one user table two of the clicks write, snapshotted whole.

    T43: the snapshot is the FULL row, every column — the old two-column
    restore re-stamped created_at and dropped the read-via columns on every
    row (the driver-proven 2026-12-21 content-digest mismatch) — and the
    restore re-converges character_stats in the same transaction, before the
    commit: the app's own mark writes commit on their own connection and
    refresh there (D97), so a direct-SQL restore that does not refresh leaves
    read_issues at the value the app last computed.
    """
    with db.cursor() as cur:
        cur.execute("select * from user_issue_read")
        columns = [description.name for description in cur.description]
        before = cur.fetchall()
    stats_before = stats_digest(db)
    yield
    with db.cursor() as cur:
        # The marks the app left behind, captured before the wipe: the refresh
        # below covers exactly the issues whose mark existence the run changed,
        # in either direction.
        cur.execute("select canonical_issue_id from user_issue_read")
        current_ids = {row[0] for row in cur.fetchall()}
        cur.execute("delete from user_issue_read")
        placeholders = ", ".join(["%s"] * len(columns))
        insert = (
            f"insert into user_issue_read ({', '.join(columns)}) "
            f"values ({placeholders})"
        )
        for row in before:
            cur.execute(insert, row)
    before_ids = {row[columns.index("canonical_issue_id")] for row in before}
    # T43: re-converge character_stats for exactly those issues, in the same
    # transaction as the restore, before the commit — the same D97 maintenance
    # the app's own write path performs (refresh_reads maps each canonical
    # issue to its gcd issue and recomputes the characters appearing in it).
    refresh_reads(db, sorted(before_ids ^ current_ids))
    db.commit()
    assert stats_digest(db) == stats_before, "character_stats moved during the run"


def test_the_character_payload_carries_what_a_link_needs(client: httpx.Client) -> None:
    payload = client.get(
        f"/characters/{CHARACTER}/volumes", params={"scope": "shelf"}
    ).json()
    groups = payload["groups"]
    assert groups, f"character {CHARACTER} has no shelf volume"
    linked = [group for group in groups if group["cv_volume_id"] is not None]
    assert linked, "no character group carries a volume page"
    issues = [issue for group in linked for issue in group["issues"]]
    assert any(issue["canonical_issue_id"] is not None for issue in issues), (
        "no character chip carries the shelf issue it would open"
    )


def test_the_creator_payload_carries_what_a_link_needs(client: httpx.Client) -> None:
    payload = client.get(
        f"/creators/{CREATOR}/volumes", params={"group": "all", "read_only": "false"}
    ).json()
    assert any(
        group["cv_volume_id"] is not None for group in payload["groups"]
    ), "no creator group carries a volume page"


def test_the_edition_payload_carries_what_a_link_needs(client: httpx.Client) -> None:
    payload = client.get(f"/editions/{EDITION}/contents").json()
    groups = payload["groups"]
    assert groups, f"edition {EDITION} reprints nothing"
    assert any(group["cv_volume_id"] is not None for group in groups), (
        "no contents group carries a volume page"
    )
    assert all(issue["canonical_issue_id"] for group in groups for issue in group["issues"])


def test_the_volume_and_issue_payloads_carry_what_a_link_needs(
    client: httpx.Client,
) -> None:
    page = client.get(f"/volumes/{VOLUME}/page").json()
    assert any(issue["canonical_issue_id"] for issue in page["issues"]), (
        "the volume's issues carry no shelf issue to open"
    )
    detail = client.get(f"/issues/{ISSUE}/detail").json()
    assert detail["cv_volume_id"] is not None, "the issue has no volume page"
    assert detail["series_name"], "the issue has no series name to print as a link"


def test_every_reference_on_every_surface_opens_it(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The real pages in jsdom: five surfaces, one click each."""
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        requests_before = cur.fetchone()[0]

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_EDITION": str(EDITION),
            "LONGBOX_TEST_CHARACTER": str(CHARACTER),
            "LONGBOX_TEST_CREATOR": str(CREATOR),
            "LONGBOX_TEST_VOLUME": str(VOLUME),
            "LONGBOX_TEST_ISSUE": str(ISSUE),
        }
    )
    result = jsdom("src/entity_links.test.tsx", env=env, timeout=900)
    assert result.returncode == 0, result.stdout + result.stderr

    # What the clicks wrote, put back by the fixture — and nothing else moved.
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        assert cur.fetchone()[0] == requests_before, "a page render asked ComicVine"
