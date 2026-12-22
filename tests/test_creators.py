"""M21: the creator sync is derived and idempotent."""

from __future__ import annotations

import psycopg

from longbox.creators import sync_creators


def digest(conn: psycopg.Connection, table: str, order: str) -> tuple[int, str]:
    with conn.cursor() as cur:
        cur.execute(
            f"select count(*), md5(coalesce(string_agg(t::text, '|' "
            f"order by {order}), '')) from {table} t"
        )
        return cur.fetchone()


def snapshot(conn: psycopg.Connection) -> dict[str, tuple[int, str]]:
    return {
        "canonical_creator": digest(conn, "canonical_creator", "t.id"),
        "creator_issue": digest(
            conn,
            "creator_issue",
            "t.canonical_creator_id, t.gcd_issue_id, t.role, t.source",
        ),
        "creator_crosswalk": digest(conn, "creator_crosswalk", "t.cv_person_id"),
        "user_creator_favourite": digest(
            conn, "user_creator_favourite", "t.canonical_creator_id"
        ),
        "user_issue_read": digest(conn, "user_issue_read", "t.canonical_issue_id"),
    }


def test_second_run_writes_nothing(db: psycopg.Connection) -> None:
    before = snapshot(db)
    counts = sync_creators(db)
    assert counts["creators"] > 10_000
    assert counts["credits"] > 1_000_000
    # Both vocabularies are present, and the two id spaces are joined.
    assert counts["crosswalk_exact"] > 100
    assert counts["crosswalk_fuzzy"] > 0

    after_first = snapshot(db)
    again = sync_creators(db)
    assert again["creators_inserted"] == 0
    assert again["creators_updated"] == 0
    assert again["creators_removed"] == 0
    assert again["credits_inserted"] == 0
    assert again["credits_cleared"] == 0
    assert again["crosswalk_inserted"] == 0
    assert again["crosswalk_cleared"] == 0
    assert snapshot(db) == after_first
    # The rebuild did not touch a favourite or a read mark.
    assert after_first["user_creator_favourite"] == before["user_creator_favourite"]
    assert after_first["user_issue_read"] == before["user_issue_read"]


def test_rows_the_dump_cannot_name_are_kept(db: psycopg.Connection) -> None:
    """6,840 credited creator ids have no gcd_creator row. Their credits stay."""
    with db.cursor() as cur:
        cur.execute(
            """
            select count(*)
            from canonical_creator cc
            where cc.gcd_creator_id is not null
              and cc.name = ''
              and exists (
                  select 1 from gcd.gcd_issue_credit ic
                  where ic.creator_id = cc.gcd_creator_id
              )
            """
        )
        nameless = cur.fetchone()[0]
    assert nameless > 6_000
