"""M24 done-check: custom editions, and the history rule that now includes them."""

from __future__ import annotations

import os
from datetime import datetime

import httpx
import psycopg

from support import jsdom

UNKNOWN_ID = 999_999_999
TABLES = (
    "user_edition",
    "user_edition_issue",
    "user_edition_owned",
    "user_issue_read",
)


SERVER_DEADLINE = 30.0


def digest(conn: psycopg.Connection, table: str) -> tuple[int, str]:
    with conn.cursor() as cur:
        cur.execute(
            f"select count(*), md5(coalesce(string_agg(t::text, '|' "
            f"order by t::text), '')) from {table} t"
        )
        return cur.fetchone()


def snapshot(conn: psycopg.Connection) -> dict[str, tuple[int, str]]:
    return {table: digest(conn, table) for table in TABLES}


def pick_read_issues(conn: psycopg.Connection) -> dict[str, object]:
    """Two read issues in one month, in different series, in no owned edition."""
    with conn.cursor() as cur:
        cur.execute(
            """
            with candidates as (
                select r.canonical_issue_id,
                       r.read_at,
                       coalesce(
                           nullif(cs.name, ''),
                           nullif(cv.name, ''),
                           'Unknown series'
                       ) as series_name,
                       coalesce(gi.number, '') as issue_number
                from user_issue_read r
                join canonical_issue ci on ci.id = r.canonical_issue_id
                join issue_crosswalk ic
                    on ic.cv_issue_id = ci.cv_issue_id and ic.orphaned_at is null
                left join canonical_series cs on cs.id = ci.canonical_series_id
                left join cv.volume cv on cv.cv_volume_id = cs.cv_volume_id
                left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
                where not exists (
                    select 1
                    from edition_issue ei
                    join user_edition_owned o
                        on o.canonical_edition_id = ei.canonical_edition_id
                    where ei.canonical_issue_id = ci.id
                )
            )
            select a.canonical_issue_id,
                   b.canonical_issue_id,
                   to_char(a.read_at, 'YYYY-MM'),
                   a.series_name,
                   a.issue_number,
                   b.series_name,
                   b.issue_number
            from candidates a
            join candidates b
                on to_char(a.read_at, 'YYYY-MM') = to_char(b.read_at, 'YYYY-MM')
               and a.canonical_issue_id < b.canonical_issue_id
               and a.series_name <> b.series_name
            order by a.read_at desc, a.canonical_issue_id, b.canonical_issue_id
            limit 1
            """
        )
        row = cur.fetchone()
    assert row is not None, "the fixture needs two read issues in one month"
    return {
        "issue_a": row[0],
        "issue_b": row[1],
        "month": row[2],
        "label_a": f"{row[3]} #{row[4] or '—'}",
        "label_b": f"{row[5]} #{row[6] or '—'}",
        "series_a": row[3],
        "series_b": row[5],
        "number_a": row[4],
    }


def editions_named(server: str, name: str) -> list[dict]:
    response = httpx.get(f"{server}/user-editions", timeout=30.0)
    assert response.status_code == 200
    return [item for item in response.json() if item["name"].startswith(name)]


def history_group_for(server: str, month: str, issue_id: int) -> dict:
    payload = httpx.get(
        f"{server}/history", params={"month": month}, timeout=60.0
    ).json()
    for group in payload["groups"]:
        for issue in group["issues"]:
            if issue["canonical_issue_id"] == issue_id:
                return group
    raise AssertionError(f"issue {issue_id} is in no group for {month}")


def test_custom_editions_end_to_end(server: str, db: psycopg.Connection) -> None:
    picked = pick_read_issues(db)
    issue_a = int(picked["issue_a"])
    issue_b = int(picked["issue_b"])
    month = str(picked["month"])
    # A timestamp keeps the name unique across runs that died before teardown.
    name = f"m24-{datetime.now():%Y%m%d%H%M%S}-{os.getpid()}"
    fmt = "custom hardcover"
    before = snapshot(db)
    created: list[int] = []
    owned_derived: list[int] = []

    try:
        env = os.environ.copy()
        env.update(
            {
                "NODE_ENV": "test",
                "LONGBOX_API_BASE": server,
                "LONGBOX_TEST_EDITION_NAME": name,
                "LONGBOX_TEST_FORMAT": fmt,
                "LONGBOX_TEST_ISSUE_A": str(issue_a),
                "LONGBOX_TEST_ISSUE_B": str(issue_b),
                "LONGBOX_TEST_LABEL_A": str(picked["label_a"]),
                "LONGBOX_TEST_LABEL_B": str(picked["label_b"]),
                "LONGBOX_TEST_VOLUME_LABEL": str(picked["series_a"]),
                "LONGBOX_TEST_MONTH": month,
            }
        )
        result = jsdom("src/custom.test.tsx", env=env, timeout=300)
        for line in result.stdout.splitlines():
            if "REQUESTS" in line:
                print(line.strip())
        assert result.returncode == 0, result.stdout + result.stderr

        # The UI's writes landed: one edition, holding issue A, now un-owned.
        found = editions_named(server, name)
        assert len(found) == 1, found
        edition_id = found[0]["id"]
        created.append(edition_id)
        assert found[0]["format"] == fmt
        assert found[0]["issue_count"] == 1
        assert found[0]["owned"] is False

        detail = httpx.get(f"{server}/user-editions/{edition_id}", timeout=30.0)
        assert detail.status_code == 200
        body = detail.json()
        assert body["name"] == name
        assert [item["canonical_issue_id"] for item in body["issues"]] == [issue_a]
        assert [item["position"] for item in body["issues"]] == [1]
        assert body["issues"][0]["series_name"]
        assert body["issues"][0]["issue_number"] == picked["number_a"]

        # Un-owned, so issue A groups under its volume, not under the edition.
        group = history_group_for(server, month, issue_a)
        assert group["kind"] == "volume"
        assert group["custom"] is False
        assert group["label"] == picked["series_a"]

        # --- 422: an empty name writes nothing ---------------------------
        before_empty = snapshot(db)
        empty = httpx.post(
            f"{server}/user-editions", json={"name": "   "}, timeout=30.0
        )
        assert empty.status_code == 422
        assert snapshot(db) == before_empty

        # --- Idempotent re-add of issue A ---------------------------------
        again = httpx.post(
            f"{server}/user-editions/{edition_id}/issues",
            json={"canonical_issue_id": issue_a},
            timeout=30.0,
        )
        assert again.status_code == 200
        assert again.json() == {
            "user_edition_id": edition_id,
            "canonical_issue_id": issue_a,
            "position": 1,
        }
        assert (
            len(
                httpx.get(
                    f"{server}/user-editions/{edition_id}", timeout=30.0
                ).json()["issues"]
            )
            == 1
        )

        # --- 404s ---------------------------------------------------------
        assert (
            httpx.get(f"{server}/user-editions/{UNKNOWN_ID}", timeout=30.0).status_code
            == 404
        )
        assert (
            httpx.delete(
                f"{server}/user-editions/{UNKNOWN_ID}", timeout=30.0
            ).status_code
            == 404
        )
        assert (
            httpx.put(
                f"{server}/user-editions/{UNKNOWN_ID}/owned",
                json={"owned": False},
                timeout=30.0,
            ).status_code
            == 404
        )
        assert (
            httpx.put(
                f"{server}/user-editions/{UNKNOWN_ID}",
                json={"name": "x"},
                timeout=30.0,
            ).status_code
            == 404
        )
        assert (
            httpx.post(
                f"{server}/user-editions/{UNKNOWN_ID}/issues",
                json={"canonical_issue_id": issue_a},
                timeout=30.0,
            ).status_code
            == 404
        )
        assert (
            httpx.post(
                f"{server}/user-editions/{edition_id}/issues",
                json={"canonical_issue_id": UNKNOWN_ID},
                timeout=30.0,
            ).status_code
            == 404
        )
        assert (
            httpx.delete(
                f"{server}/user-editions/{edition_id}/issues/{UNKNOWN_ID}",
                timeout=30.0,
            ).status_code
            == 404
        )
        # issue B was removed through the modal, so the pair is gone even though
        # both sides exist.
        assert (
            httpx.delete(
                f"{server}/user-editions/{edition_id}/issues/{issue_b}",
                timeout=30.0,
            ).status_code
            == 404
        )

        # --- The rule: two owned editions, the one holding more of the
        # month's reads wins (C2) --------------------------------------------
        smaller = httpx.post(
            f"{server}/user-editions",
            json={"name": f"{name}-small", "format": "single issue"},
            timeout=30.0,
        )
        assert smaller.status_code == 201
        smaller_id = smaller.json()["id"]
        created.append(smaller_id)
        bigger = httpx.post(
            f"{server}/user-editions",
            json={"name": f"{name}-big", "format": "pair"},
            timeout=30.0,
        )
        assert bigger.status_code == 201
        bigger_id = bigger.json()["id"]
        created.append(bigger_id)

        for edition_id_new, issues in ((smaller_id, (issue_a,)), (bigger_id, (issue_a, issue_b))):
            for issue in issues:
                assert (
                    httpx.post(
                        f"{server}/user-editions/{edition_id_new}/issues",
                        json={"canonical_issue_id": issue},
                        timeout=30.0,
                    ).status_code
                    == 201
                )
            assert (
                httpx.put(
                    f"{server}/user-editions/{edition_id_new}/owned",
                    json={"owned": True},
                    timeout=30.0,
                ).status_code
                == 200
            )

        # `bigger` holds both of the month's reads and `smaller` one of them, so
        # the pair edition wins; the single-issue one keeps no group.
        group = history_group_for(server, month, issue_a)
        assert group["id"] == bigger_id, group
        assert group["kind"] == "edition"
        assert group["custom"] is True
        assert group["label"] == f"{name}-big (pair)"
        assert group["issue_count"] == 2
        # Issue B is in only the bigger edition, so it groups under that one.
        assert history_group_for(server, month, issue_b)["id"] == bigger_id

        # A third owned edition of the same two issues ties on the month's reads,
        # and the edition owned longest wins — `bigger` was created first.
        tie = httpx.post(
            f"{server}/user-editions",
            json={"name": f"{name}-tie", "format": "pair"},
            timeout=30.0,
        )
        tie_id = tie.json()["id"]
        created.append(tie_id)
        for issue in (issue_a, issue_b):
            httpx.post(
                f"{server}/user-editions/{tie_id}/issues",
                json={"canonical_issue_id": issue},
                timeout=30.0,
            )
        httpx.put(
            f"{server}/user-editions/{tie_id}/owned",
            json={"owned": True},
            timeout=30.0,
        )
        assert history_group_for(server, month, issue_a)["id"] == bigger_id
        assert history_group_for(server, month, issue_b)["id"] == bigger_id

        # Un-owning the bigger edition hands both issues to the tie, which holds
        # two of the month's reads against the single-issue edition's one.
        httpx.put(
            f"{server}/user-editions/{bigger_id}/owned",
            json={"owned": False},
            timeout=30.0,
        )
        assert history_group_for(server, month, issue_a)["id"] == tie_id
        assert history_group_for(server, month, issue_b)["id"] == tie_id

        # With only the single-issue edition owned, issue A is its; issue B has
        # no owned home at all, so it falls back to its volume.
        httpx.put(
            f"{server}/user-editions/{tie_id}/owned",
            json={"owned": False},
            timeout=30.0,
        )
        assert history_group_for(server, month, issue_a)["id"] == smaller_id
        volume_group = history_group_for(server, month, issue_b)
        assert volume_group["kind"] == "volume"
        assert volume_group["label"] == picked["series_b"]

        # --- A derived edition is a candidate on the same terms -----------
        with db.cursor() as cur:
            cur.execute(
                """
                with cand as (
                    select distinct ei.canonical_edition_id as id
                    from edition_issue ei
                    where ei.canonical_issue_id = %s
                      and not exists (
                          select 1 from user_edition_owned o
                          where o.canonical_edition_id = ei.canonical_edition_id
                      )
                )
                select c.id,
                       (select count(*)
                        from edition_issue ei2
                        join user_issue_read r2
                            on r2.canonical_issue_id = ei2.canonical_issue_id
                        where ei2.canonical_edition_id = c.id
                          and to_char(r2.read_at, 'YYYY-MM') = %s) as hits
                from cand c
                order by hits desc, c.id
                limit 1
                """,
                (issue_a, month),
            )
            derived = cur.fetchone()
        if derived is not None:
            derived_id, derived_hits = derived
            httpx.put(f"{server}/editions/{derived_id}/owned", timeout=30.0)
            owned_derived.append(derived_id)
            # The custom edition was created before this ownership row, so it
            # holds the earlier "owned since": the derived one has to hold
            # strictly more of the month to win the issue.
            expected = derived_id if derived_hits > 1 else smaller_id
            assert history_group_for(server, month, issue_a)["id"] == expected, (
                derived_hits,
            )
            httpx.delete(f"{server}/editions/{derived_id}/owned", timeout=30.0)
            owned_derived.remove(derived_id)
            assert history_group_for(server, month, issue_a)["id"] == smaller_id
    finally:
        for item in editions_named(server, name):
            httpx.delete(f"{server}/user-editions/{item['id']}", timeout=30.0)
        for edition_id_owned in owned_derived:
            httpx.delete(f"{server}/editions/{edition_id_owned}/owned", timeout=30.0)

    assert editions_named(server, name) == []
    assert snapshot(db) == before


def test_forking_a_printed_book_copies_it_and_leaves_it_alone(
    server: str, db: psycopg.Connection
) -> None:
    """D79: the first edit of a printed book copies it; the copy is then the book."""
    before = snapshot(db)
    derived_before = (digest(db, "canonical_edition"), digest(db, "edition_issue"))

    with db.cursor() as cur:
        cur.execute(
            """
            select e.id,
                   count(*) as shelf,
                   count(distinct ci.canonical_series_id) as series
            from canonical_edition e
            join user_edition_owned o on o.canonical_edition_id = e.id
            join edition_issue ei on ei.canonical_edition_id = e.id
            join canonical_issue ci on ci.id = ei.canonical_issue_id
            join issue_crosswalk ic
                on ic.cv_issue_id = ci.cv_issue_id and ic.orphaned_at is null
            group by e.id
            -- One series: the contents endpoint lists a book's issues grouped by the
            -- volume they came from, and this test reads that listing as the book's
            -- reading order. A book that spans two series (edition 1880 gained Robin II
            -- #1-#4 on 2026-11-26) lists them interleaved, so the two orders part.
            having count(distinct ci.canonical_series_id) = 1
            order by shelf desc, e.id
            limit 1
            """
        )
        row = cur.fetchone()
    assert row is not None, "the fixture needs an owned printed book of one series"
    edition_id = int(row[0])

    contents = httpx.get(f"{server}/editions/{edition_id}/contents", timeout=60.0).json()
    numbers = [
        item["canonical_issue_id"]
        for group in contents["groups"]
        for item in group["issues"]
    ]
    assert len(numbers) >= 3, "the fixture needs a book with a few shelf issues"
    kind = httpx.get(f"{server}/editions/{edition_id}/kind", timeout=30.0).json()

    forks: list[int] = []
    try:
        first = httpx.post(
            f"{server}/editions/{edition_id}/fork",
            json={"remove": numbers[:2]},
            timeout=60.0,
        )
        assert first.status_code == 200, first.text
        copy = first.json()
        forks.append(int(copy["id"]))

        # Name, kind and every issue but the two removed.
        assert copy["name"] == contents["display_title"]
        assert copy["format"] == kind["kind"]
        held = [item["canonical_issue_id"] for item in copy["issues"]]
        assert held == numbers[2:]
        # Removing an issue does not renumber the rest: the copy keeps the printed
        # book's slots, so the two issues taken out leave a gap at the front.
        assert [item["position"] for item in copy["issues"]] == list(
            range(3, len(numbers) + 1)
        )

        # The cover came with it, and the copy reads as the book it copies.
        fork_contents = httpx.get(
            f"{server}/user-editions/{copy['id']}/contents", timeout=60.0
        ).json()
        assert fork_contents["kind"] == "custom"
        # A copy reads as the book it copies, plus the kind it carries — unless the
        # title already says the kind, which is why "The 52 Omnibus" gains nothing.
        word = str(kind["kind"])
        expected = (
            contents["display_title"]
            if word.lower() in contents["display_title"].lower()
            else f"{contents['display_title']} ({word})"
        )
        assert fork_contents["display_title"] == expected
        assert fork_contents["issue_count"] == len(numbers) - 2
        assert fork_contents["cover_url"] == contents["cover_url"]

        # The picker's batched add: two issues, one request, and a repeat is a skip.
        batch = httpx.post(
            f"{server}/user-editions/{copy['id']}/issues/batch",
            json={"canonical_issue_ids": numbers[:2]},
            timeout=30.0,
        )
        assert batch.status_code == 200, batch.text
        assert batch.json()["added"] == numbers[:2]
        assert batch.json()["skipped"] == []
        repeat = httpx.post(
            f"{server}/user-editions/{copy['id']}/issues/batch",
            json={"canonical_issue_ids": numbers[:2]},
            timeout=30.0,
        )
        assert repeat.json()["added"] == []
        assert repeat.json()["skipped"] == numbers[:2]

        # One fork per book: the second edit lands on the same copy.
        again = httpx.post(
            f"{server}/editions/{edition_id}/fork",
            json={"remove": [numbers[0]]},
            timeout=60.0,
        )
        assert again.status_code == 200
        assert again.json()["id"] == copy["id"]
        assert numbers[0] not in {
            item["canonical_issue_id"] for item in again.json()["issues"]
        }

        # The printed book never moved.
        assert (
            digest(db, "canonical_edition"),
            digest(db, "edition_issue"),
        ) == derived_before
    finally:
        for fork in forks:
            httpx.delete(f"{server}/user-editions/{fork}", timeout=30.0)

    # Deleting the copy takes its issues with it and gives the book back untouched.
    assert (
        digest(db, "canonical_edition"),
        digest(db, "edition_issue"),
    ) == derived_before
    assert snapshot(db) == before
    assert (
        httpx.get(f"{server}/editions/{edition_id}/contents", timeout=60.0).json()
        == contents
    )


def test_d206_a_custom_books_contents_report_missing_cv(
    server: str, db: psycopg.Connection
) -> None:
    """D206, the custom id space: /user-editions/{id}/contents carries the same flags."""
    picked = pick_read_issues(db)
    shelf_issue = int(picked["issue_a"])
    name = f"d206-{datetime.now():%Y%m%d%H%M%S}-{os.getpid()}"
    cv_unfetched = 900_000_401
    with db.cursor() as cur:
        cur.execute(
            "insert into canonical_issue (cv_issue_id) values (%s) returning id",
            (cv_unfetched,),
        )
        synthetic_row = int(cur.fetchone()[0])
    db.commit()
    created = False
    try:
        # This file's server starts without LONGBOX_SESSION_SECRET, so the gate is
        # off and calls go through directly.
        created_id = httpx.post(
            f"{server}/user-editions", json={"name": name, "format": "custom"}, timeout=60.0
        )
        assert created_id.status_code == 201, created_id.text
        book_id = created_id.json()["id"]
        created = True
        added = httpx.post(
            f"{server}/user-editions/{book_id}/issues",
            json={"canonical_issue_id": shelf_issue, "position": 1},
            timeout=60.0,
        )
        assert added.status_code == 201, added.text
        with db.cursor() as cur:
            cur.execute(
                "insert into user_edition_issue (user_edition_id, canonical_issue_id, position)"
                " values (%s, %s, 2)",
                (book_id, synthetic_row),
            )
        db.commit()
        payload = httpx.get(f"{server}/user-editions/{book_id}/contents", timeout=60.0).json()
        flags = {
            issue["cv_issue_id"]: issue["needs_fetch"]
            for group in payload["groups"]
            for issue in group["issues"]
        }
        assert flags.get(cv_unfetched) is True, "the cv-less issue is not flagged"
        assert payload["missing_cv"] == 1
        assert all(flag is False for cv, flag in flags.items() if cv != cv_unfetched)
    finally:
        with db.cursor() as cur:
            if created:
                cur.execute("delete from user_edition where name = %s", (name,))
            cur.execute("delete from canonical_issue where cv_issue_id = %s", (cv_unfetched,))
        db.commit()
