"""C2 done-check: an edition has a name, and a read event has exactly one home."""

from __future__ import annotations

from datetime import datetime

import httpx
import psycopg


# 52 in two printings: 26 shelf issues (52 #1-#26, 588 pp, trade paperback) and
# 13 shelf issues (52 #1-#13, 308 pp, squarebound). Both are read in full, in one
# month, so the month rule has something to weigh. The two re-pinned tests derive
# their edition ids from book identity at test start (derive_edition_id below): the
# 2026-12-20 canonical_edition rebuild reassigned every raw id (T36 identities
# 4+5), so no raw id is pinned in them any more.
# Book identity for the samples: the gcd_issue_id each edition was built from.
# gcd_issue_id is unique across canonical_edition and survived the id rebuild,
# so a future rebuild cannot re-stale a sample pinned this way.
TRADE_2016_GCD_ISSUE = 1581811  # 52 Vol. 1 · trade paperback
TRADE_2007_GCD_ISSUE = 359619  # 52 Vol. 1 · squarebound
OMNIBUS_GCD_ISSUE = 1040924  # The 52 Omnibus
COVERS_GCD_ISSUE = 383158  # 52: The Covers
SINGLE_GCD_ISSUE = 90221  # Superman #115 · stapled (the single-issue sample)
# A real edition that contains none of 52, for the 422 on the override.
UNRELATED_GCD_ISSUE = 2568985
UNKNOWN_EDITION = 999_999_999
UNKNOWN_ISSUE = 999_999_999
TABLES = (
    "user_issue_read",
    "user_edition",
    "user_edition_issue",
    "user_edition_owned",
)


SERVER_DEADLINE = 30.0


def table_digest(conn: psycopg.Connection, table: str) -> tuple[int, str]:
    with conn.cursor() as cur:
        cur.execute(
            f"select count(*), md5(coalesce(string_agg(t::text, '|' "
            f"order by t::text), '')) from {table} t"
        )
        return cur.fetchone()


def snapshot(conn: psycopg.Connection) -> dict[str, tuple[int, str]]:
    return {table: table_digest(conn, table) for table in TABLES}


def owned_rows(conn: psycopg.Connection) -> list[tuple[int, object]]:
    with conn.cursor() as cur:
        cur.execute(
            "select canonical_edition_id, owned_at from user_edition_owned "
            "order by canonical_edition_id"
        )
        return cur.fetchall()


def restore_owned(
    conn: psycopg.Connection, snapshot_rows: list[tuple[int, object]]
) -> None:
    with conn.cursor() as cur:
        if snapshot_rows:
            cur.execute(
                "delete from user_edition_owned where canonical_edition_id <> all(%s)",
                ([row[0] for row in snapshot_rows],),
            )
        else:
            cur.execute("delete from user_edition_owned")
        for edition_id, owned_at in snapshot_rows:
            cur.execute(
                "insert into user_edition_owned (canonical_edition_id, owned_at) "
                "values (%s, %s) on conflict (canonical_edition_id) "
                "do update set owned_at = excluded.owned_at",
                (edition_id, owned_at),
            )
    conn.commit()


def clear_via(conn: psycopg.Connection, issue_ids: list[int]) -> None:
    if not issue_ids:
        return
    with conn.cursor() as cur:
        cur.execute(
            "update user_issue_read "
            "set read_via_edition_id = null, read_via_kind = 'edition' "
            "where canonical_issue_id = any(%s)",
            (issue_ids,),
        )
    conn.commit()


def titles(conn: psycopg.Connection) -> dict[int, tuple[str, str]]:
    with conn.cursor() as cur:
        cur.execute("select edition_id, display_title, subtitle from v_edition")
        return {row[0]: (row[1], row[2]) for row in cur.fetchall()}


def derive_edition_id(conn: psycopg.Connection, gcd_issue_id: int) -> int:
    """The current canonical_edition id of a book, derived from book identity.

    Raw edition ids were all reassigned by the 2026-12-20 canonical_edition
    rebuild, so a sample pins the gcd_issue_id the edition was built from
    (unique across canonical_edition) and looks the id up when the test starts.
    """
    with conn.cursor() as cur:
        cur.execute(
            "select id from canonical_edition where gcd_issue_id = %s", (gcd_issue_id,)
        )
        rows = cur.fetchall()
    assert len(rows) == 1, (gcd_issue_id, rows)
    return rows[0][0]


def the_52_issues(
    conn: psycopg.Connection, trade_2016: int, trade_2007: int
) -> tuple[int, int, str]:
    """An issue in both printings, an issue in only the 2016 one, and the month."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select ci.id, to_char(r.read_at, 'YYYY-MM')
            from edition_issue ei
            join canonical_issue ci on ci.id = ei.canonical_issue_id
            join user_issue_read r on r.canonical_issue_id = ci.id
            where ei.canonical_edition_id = %s
              and ci.id in (
                  select canonical_issue_id from edition_issue
                  where canonical_edition_id = %s
              )
            order by ci.id
            limit 1
            """,
            (trade_2016, trade_2007),
        )
        shared_issue, month = cur.fetchone()
        cur.execute(
            """
            select ci.id
            from edition_issue ei
            join canonical_issue ci on ci.id = ei.canonical_issue_id
            join user_issue_read r on r.canonical_issue_id = ci.id
            where ei.canonical_edition_id = %s
              and ci.id not in (
                  select canonical_issue_id from edition_issue
                  where canonical_edition_id = %s
              )
            order by ci.id
            limit 1
            """,
            (trade_2016, trade_2007),
        )
        only_2016 = cur.fetchone()[0]
    return shared_issue, only_2016, month


def group_of(server: str, month: str, issue_id: int) -> dict:
    payload = httpx.get(
        f"{server}/history", params={"month": month}, timeout=60.0
    ).json()
    for group in payload["groups"]:
        for issue in group["issues"]:
            if issue["canonical_issue_id"] == issue_id:
                return group
    raise AssertionError(f"issue {issue_id} is in no group for {month}")


def test_every_edition_has_a_unique_human_title(db: psycopg.Connection) -> None:
    catalogued = titles(db)
    with db.cursor() as cur:
        cur.execute("select count(*) from canonical_edition")
        assert len(catalogued) == cur.fetchone()[0]
        cur.execute(
            "select lower(display_title) title, count(*) from v_edition "
            "group by 1 having count(*) > 1"
        )
        duplicates = cur.fetchall()
        # The claim, as a number: 0. GCD does record the same book several times
        # (`Superman Giant` 2019 is in the table ten times with every field
        # equal), and the numbered suffix is what keeps those apart.
        assert duplicates == [], duplicates
        cur.execute("select count(*) from v_edition where btrim(display_title) = ''")
        assert cur.fetchone()[0] == 0

    # The 52 case, which is what the milestone was about: one volume, two
    # printings, two names — and a collection never named "52 #1". The ids are
    # derived from book identity at test start, so the id rebuild cannot
    # re-stale them.
    trade_2016 = derive_edition_id(db, TRADE_2016_GCD_ISSUE)
    trade_2007 = derive_edition_id(db, TRADE_2007_GCD_ISSUE)
    assert catalogued[trade_2016][0] == "52 Vol. 1 · trade paperback"
    assert catalogued[trade_2007][0] == "52 Vol. 1 · squarebound"
    assert catalogued[trade_2016][1] == "Collection · 588 pp · DC · 2016"
    assert catalogued[trade_2007][1] == "Collection · 308 pp · DC · 2007"
    assert catalogued[derive_edition_id(db, OMNIBUS_GCD_ISSUE)][0] == "The 52 Omnibus"
    assert catalogued[derive_edition_id(db, COVERS_GCD_ISSUE)][0] == "52: The Covers"
    # A single issue keeps the citation a person uses, not a story title. No
    # "52 #N" single issue exists in the catalogue any more (T36 identity 4),
    # so the sample is re-scoped to an existing stapled single issue with the
    # same citation form.
    single = derive_edition_id(db, SINGLE_GCD_ISSUE)
    assert catalogued[single][0] == "Superman #115 · stapled"
    assert catalogued[single][1] == "Single issue · 36 pp · DC · 1996"

    # No collection is named by its issue number: that is the form C2 replaced.
    with db.cursor() as cur:
        cur.execute(
            """
            select count(*)
            from v_edition v
            join canonical_edition e on e.id = v.edition_id
            where e.is_collection
              and v.display_title = e.name || ' #' || coalesce(e.number, '')
            """
        )
        assert cur.fetchone()[0] == 0


def test_the_endpoint_serves_the_titles_the_view_derives(
    server: str, db: psycopg.Connection
) -> None:
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        log_before = cur.fetchone()[0]

    served: list[str] = []
    by_id: dict[int, dict] = {}
    page = 1
    while True:
        response = httpx.get(
            f"{server}/editions",
            params={"page": page, "page_size": 100, "collection": "all"},
            timeout=120.0,
        )
        assert response.status_code == 200
        body = response.json()
        served += [item["display_title"] for item in body["items"]]
        by_id.update({item["canonical_edition_id"]: item for item in body["items"]})
        if len(body["items"]) < 100:
            break
        page += 1
        assert page < 100, "the catalogue grew past the page guard"

    catalogued = titles(db)
    assert len(served) == len(catalogued)
    assert set(served) == {title for title, _ in catalogued.values()}
    assert len(set(served)) == len(served), "two editions share a name"

    sample = by_id[derive_edition_id(db, TRADE_2016_GCD_ISSUE)]
    assert sample["display_title"] == "52 Vol. 1 · trade paperback"
    assert sample["subtitle"] == "Collection · 588 pp · DC · 2016"
    # The old fields stay on the wire: the Editions view still builds its own
    # label until D8 renders the derived one.
    assert sample["name"] == "52" and sample["number"] == "1"

    # Serving the catalogue is a database read: no ComicVine call, ever.
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        assert cur.fetchone()[0] == log_before


def test_read_events_group_under_one_home(server: str, db: psycopg.Connection) -> None:
    before = snapshot(db)
    owned_before = owned_rows(db)
    # Derived from book identity at test start, so the id rebuild cannot
    # re-stale the scenario (T36 identities 4+5).
    trade_2016 = derive_edition_id(db, TRADE_2016_GCD_ISSUE)
    trade_2007 = derive_edition_id(db, TRADE_2007_GCD_ISSUE)
    unrelated = derive_edition_id(db, UNRELATED_GCD_ISSUE)
    shared_issue, only_2016, month = the_52_issues(db, trade_2016, trade_2007)
    touched: list[int] = [shared_issue]
    created: list[int] = []
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        log_before = cur.fetchone()[0]
        cur.execute(
            "select edition_id, display_title from v_edition where edition_id = any(%s)",
            ([trade_2016, trade_2007],),
        )
        titles_by_id = dict(cur.fetchall())
        title_2016 = titles_by_id[trade_2016]
        title_2007 = titles_by_id[trade_2007]

    try:
        # --- The 52 case: two owned editions of one volume ---------------
        assert (
            httpx.put(
                f"{server}/editions/{trade_2007}/owned", timeout=30.0
            ).status_code
            == 200
        )
        group = group_of(server, month, shared_issue)
        assert (group["kind"], group["id"]) == ("edition", trade_2007)
        assert group["label"] == title_2007
        assert group["display_title"] == title_2007
        assert group["subtitle"].startswith("Collection · ")

        assert (
            httpx.put(
                f"{server}/editions/{trade_2016}/owned", timeout=30.0
            ).status_code
            == 200
        )
        # Both owned: the 2016 trade holds 26 of the month's 52 reads and the 2007
        # one 13, so the bigger reading wins the issue and the 2007 trade keeps no
        # group at all — every issue it holds is also in the 2016 trade.
        group = group_of(server, month, shared_issue)
        assert (group["kind"], group["id"]) == ("edition", trade_2016)
        assert group["label"] == title_2016
        history = httpx.get(
            f"{server}/history", params={"month": month}, timeout=60.0
        ).json()
        labels = [item["label"] for item in history["groups"]]
        assert title_2007 not in labels
        # Two volumes may share a name — Batman (1940) and Batman (2025) both read
        # in one month — so the label is not a group's identity; the pair is. What
        # must never happen is one group listed twice.
        identities = [(item["kind"], item["id"]) for item in history["groups"]]
        assert len(identities) == len(set(identities)), "a group appears twice"

        # --- The explicit override ---------------------------------------
        override = httpx.put(
            f"{server}/issues/{shared_issue}/read-via",
            json={"edition_id": trade_2007},
            timeout=30.0,
        )
        assert override.status_code == 200
        assert override.json()["read_via_edition_id"] == trade_2007
        assert override.json()["read_via_kind"] == "edition"
        group = group_of(server, month, shared_issue)
        assert (group["kind"], group["id"]) == ("edition", trade_2007)

        cleared = httpx.put(
            f"{server}/issues/{shared_issue}/read-via",
            json={"edition_id": None},
            timeout=30.0,
        )
        assert cleared.status_code == 200
        assert cleared.json()["read_via_edition_id"] is None
        assert (
            group_of(server, month, shared_issue)["id"]
            == trade_2016
        ), "clearing the override must hand the issue back to the month's answer"

        # The override's own rules: an unknown edition, an edition that does not
        # hold the issue, an issue that is not read, and an unknown issue.
        assert (
            httpx.put(
                f"{server}/issues/{shared_issue}/read-via",
                json={"edition_id": UNKNOWN_EDITION},
                timeout=30.0,
            ).status_code
            == 404
        )
        assert (
            httpx.put(
                f"{server}/issues/{shared_issue}/read-via",
                json={"edition_id": unrelated},
                timeout=30.0,
            ).status_code
            == 422
        )
        with db.cursor() as cur:
            cur.execute(
                "select ci.id from canonical_issue ci "
                "join issue_crosswalk ic on ic.cv_issue_id = ci.cv_issue_id "
                "and ic.orphaned_at is null "
                "where not exists (select 1 from user_issue_read r "
                "where r.canonical_issue_id = ci.id) limit 1"
            )
            unread = cur.fetchone()[0]
        assert (
            httpx.put(
                f"{server}/issues/{unread}/read-via",
                json={"edition_id": trade_2016},
                timeout=30.0,
            ).status_code
            == 422
        )
        assert (
            httpx.put(
                f"{server}/issues/{UNKNOWN_ISSUE}/read-via",
                json={"edition_id": trade_2016},
                timeout=30.0,
            ).status_code
            == 404
        )

        # --- An issue in no owned edition falls back to its volume --------
        for edition_id in (trade_2016, trade_2007):
            httpx.delete(f"{server}/editions/{edition_id}/owned", timeout=30.0)
        assert (
            httpx.put(
                f"{server}/editions/{trade_2007}/owned", timeout=30.0
            ).status_code
            == 200
        )
        group = group_of(server, month, only_2016)
        assert group["kind"] == "volume"
        assert group["id"] == 20, group  # the 52 canonical series
        assert group["label"] == "52"
        assert group["display_title"] is None

        # --- The tie goes to the edition owned longest --------------------
        first = httpx.post(
            f"{server}/user-editions",
            json={"name": f"c2-{datetime.now():%H%M%S%f}-first", "format": "trade"},
            timeout=30.0,
        )
        assert first.status_code == 201
        first_id = first.json()["id"]
        created.append(first_id)
        second = httpx.post(
            f"{server}/user-editions",
            json={"name": f"c2-{datetime.now():%H%M%S%f}-second", "format": "trade"},
            timeout=30.0,
        )
        assert second.status_code == 201
        second_id = second.json()["id"]
        created.append(second_id)
        for edition_id in (first_id, second_id):
            assert (
                httpx.post(
                    f"{server}/user-editions/{edition_id}/issues",
                    json={"canonical_issue_id": only_2016},
                    timeout=30.0,
                ).status_code
                == 201
            )
            assert (
                httpx.put(
                    f"{server}/user-editions/{edition_id}/owned",
                    json={"owned": True},
                    timeout=30.0,
                ).status_code
                == 200
            )
        # Both hold the issue and nothing else of the month, so the read count
        # ties and the tie-break decides. A custom edition carries a boolean, not
        # an ownership date, so its "owned since" is when it was created: `first`
        # was created first, so it wins — un-owning and re-owning it does not
        # change that, and un-owning it hands the issue to `second`.
        assert group_of(server, month, only_2016)["id"] == first_id
        assert (
            httpx.put(
                f"{server}/user-editions/{first_id}/owned",
                json={"owned": False},
                timeout=30.0,
            ).status_code
            == 200
        )
        assert group_of(server, month, only_2016)["id"] == second_id
        assert (
            httpx.put(
                f"{server}/user-editions/{first_id}/owned",
                json={"owned": True},
                timeout=30.0,
            ).status_code
            == 200
        )
        assert group_of(server, month, only_2016)["id"] == first_id

        # --- Between derived editions the tie goes to the one owned longest
        # Two printings holding the same issue and the same number of the month's
        # reads: the ownership *date* is what separates them, so it is set to what
        # the owner would have produced — one row older than the other.
        with db.cursor() as cur:
            cur.execute(
                """
                with cand as (
                    select distinct ei.canonical_edition_id as id
                    from edition_issue ei
                    where ei.canonical_issue_id = %s
                ),
                hit as (
                    select c.id,
                           (select count(*)
                            from edition_issue e2
                            join user_issue_read r2
                                on r2.canonical_issue_id = e2.canonical_issue_id
                            where e2.canonical_edition_id = c.id
                              and to_char(r2.read_at, 'YYYY-MM') = %s) as hits
                    from cand c
                )
                select older.id, newer.id
                from hit older
                join hit newer on newer.hits = older.hits and newer.id > older.id
                where older.id not in (select canonical_edition_id from user_edition_owned)
                  and newer.id not in (select canonical_edition_id from user_edition_owned)
                order by older.id, newer.id
                limit 1
                """,
                (only_2016, month),
            )
            pair = cur.fetchone()
        assert pair is not None, "the catalogue needs two printings of one read issue"
        older_id, newer_id = pair
        with db.cursor() as cur:
            cur.execute(
                "insert into user_edition_owned (canonical_edition_id, owned_at) "
                "values (%s, now() - interval '2 days'), (%s, now() - interval '1 day')",
                (older_id, newer_id),
            )
        db.commit()
        assert group_of(server, month, only_2016)["id"] == older_id
        with db.cursor() as cur:
            cur.execute(
                "update user_edition_owned set owned_at = now() - interval '1 hour' "
                "where canonical_edition_id = %s",
                (older_id,),
            )
        db.commit()
        assert group_of(server, month, only_2016)["id"] == newer_id

        with db.cursor() as cur:
            cur.execute("select count(*) from cv.request_log")
            assert cur.fetchone()[0] == log_before
    finally:
        clear_via(db, touched)
        for edition_id in created:
            httpx.delete(f"{server}/user-editions/{edition_id}", timeout=30.0)
        restore_owned(db, owned_before)

    assert snapshot(db) == before
