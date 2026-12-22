"""P7: the remaining bulk SQL is bounded, whatever the selection's size.

The claim: whole-series, range and book list appends (`_append_run`), the custom
book's batched add (`add_user_edition_issues`) and a derived book's fork edits
(`fork_derived_edition`) run a bounded number of statements independent of the
selection's size, with every semantic the per-item loops had — stable order,
positions, duplicates, held items, group adoption and no stealing, remove-before-
add, repeated forks, the first invalid id and atomic rollback.

The counting tests replay the handlers in-process under a counting cursor inside
one rolled-back transaction and print `P7-MEASURE` lines; the HTTP tests drive
the existing routes on a real uvicorn and pin the behaviour the rewrite must
not move. Red first: on the per-item code the statement counts grow with the
selection (1 + n, 1 + 3n, 2 + 2n), so the constancy assertions fail.
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any

import httpx
import psycopg

from support import SECRET

#: The conftest server fixture reads this to turn the gate on.
SERVER_SECRET = SECRET
SERVER_ENV = {"COMICVINE_API_KEY": ""}

UNKNOWN_ID = 999_999_999
#: Action Comics on the scratch copy: 864 canonical issues, enough for 100.
SERIES_ID = 19
TABLES = (
    "user_reading_list",
    "user_reading_list_issue",
    "user_reading_list_group",
    "user_edition",
    "user_edition_issue",
    "user_edition_owned",
    "canonical_edition",
    "edition_issue",
    "user_issue_read",
    "cv.request_log",
)

STAMP = f"p7-{datetime.now():%Y%m%d%H%M%S}-{os.getpid()}"


def digest(conn: psycopg.Connection, table: str) -> tuple[int, str]:
    """Row count and a byte-level fingerprint of a whole table."""
    with conn.cursor() as cur:
        cur.execute(
            f"select count(*), md5(coalesce(string_agg(t::text, '|' "
            f"order by t::text), '')) from {table} t"
        )
        return cur.fetchone()


def snapshot(conn: psycopg.Connection) -> dict[str, tuple[int, str]]:
    return {table: digest(conn, table) for table in TABLES}


def series_issues(conn: psycopg.Connection, limit: int) -> list[int]:
    """Canonical issue ids of the fixture series, in id order."""
    with conn.cursor() as cur:
        cur.execute(
            "select ci.id from canonical_issue ci"
            " where ci.canonical_series_id = %s order by ci.id limit %s",
            (SERIES_ID, limit),
        )
        return [int(row[0]) for row in cur.fetchall()]


def make_list(client: httpx.Client, name: str) -> int:
    created = client.post("/lists", json={"name": name})
    assert created.status_code == 201, created.text
    return int(created.json()["id"])


def detail(client: httpx.Client, list_id: int) -> dict:
    response = client.get(f"/lists/{list_id}")
    assert response.status_code == 200, response.text
    return response.json()


class _CountingCursor:
    """A cursor proxy that records every statement it executes."""

    def __init__(self, inner: Any, log: list[str]) -> None:
        self._inner = inner
        self._log = log

    def __enter__(self) -> "_CountingCursor":
        return self

    def __exit__(self, *_exc: object) -> bool:
        self._inner.close()
        return False

    def execute(self, sql: str, params: tuple[Any, ...] | None = None) -> None:
        self._log.append(str(sql))
        if params is None:
            self._inner.execute(sql)
        else:
            self._inner.execute(sql, params)

    def fetchone(self) -> Any:
        return self._inner.fetchone()

    def fetchall(self) -> Any:
        return self._inner.fetchall()


class _CountingConnection:
    """A connection proxy whose cursors record SQL; commit is a no-op.

    The handlers under test commit themselves, so the replay runs inside one
    real transaction that the test rolls back at the end: nothing persists.
    """

    def __init__(self, inner: psycopg.Connection) -> None:
        self._inner = inner
        self.log: list[str] = []

    def cursor(self) -> _CountingCursor:
        return _CountingCursor(self._inner.cursor(), self.log)

    def transaction(self) -> Any:
        class _Noop:
            def __enter__(self) -> None:
                return None

            def __exit__(self, *_exc: object) -> bool:
                return False

        return _Noop()

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass


# --- The counting proofs: statements stay constant as the selection grows -----


def test_append_run_sql_is_constant_for_1_10_and_100(db: psycopg.Connection) -> None:
    """`_append_run` (series, range and book appends) writes in bounded SQL."""
    from longbox.api.routers.lists import _append_run

    ids = series_issues(db, 230)
    assert len(ids) == 230
    counting = _CountingConnection(db)
    try:
        with db.cursor() as cur:
            cur.execute(
                "insert into user_reading_list (name) values (%s) returning id",
                (f"{STAMP}-counting",),
            )
            list_id = int(cur.fetchone()[0])

        def replay(selection: list[int], **kwargs: Any) -> tuple[list[str], list[int]]:
            counting.log.clear()
            positions = _append_run(counting, list_id, selection, **kwargs)  # type: ignore[arg-type]
            return list(counting.log), positions

        # The plain append — what the series and range routes funnel into.
        log1, pos1 = replay(ids[0:1])
        log10, pos10 = replay(ids[1:11])
        log100, pos100 = replay(ids[11:111])
        counts = (len(log1), len(log10), len(log100))
        for size, count in zip((1, 10, 100), counts):
            print(
                f"P7-MEASURE append_run plain n={size} statements={count}", flush=True
            )
        assert counts[0] == counts[1] == counts[2], counts
        assert counts[2] <= 3, counts
        # Positions land contiguous in request order, extending the previous run.
        assert pos1 == [1]
        assert pos10 == list(range(2, 12))
        assert pos100 == list(range(12, 112))

        # Held ids are skipped and never moved; fresh ids stay dense behind them.
        log_mixed, pos_mixed = replay([ids[2], ids[111], ids[3], ids[112], ids[113]])
        assert pos_mixed == [112, 113, 114], pos_mixed
        print(
            f"P7-MEASURE append_run mixed held=2 fresh=3 statements={len(log_mixed)}",
            flush=True,
        )
        assert len(log_mixed) == counts[2], (len(log_mixed), counts)

        # The book path — a named group. The first call creates the group, the
        # later ones reuse it, so constancy is asserted across the reuses. The
        # slices are disjoint from the plain and mixed runs above: 114 entries
        # are already on the list, so the group run starts at position 115.
        log_g1, pos_g1 = replay(ids[114:115], group_name=f"{STAMP} book")
        log_g10, pos_g10 = replay(ids[115:125], group_name=f"{STAMP} book")
        log_g100, pos_g100 = replay(ids[125:225], group_name=f"{STAMP} book")
        group_counts = (len(log_g1), len(log_g10), len(log_g100))
        for size, count in zip((1, 10, 100), group_counts):
            print(
                f"P7-MEASURE append_run group n={size} statements={count}", flush=True
            )
        assert group_counts[1] == group_counts[2], group_counts
        assert group_counts[2] <= 7, group_counts
        assert group_counts[0] <= 8, group_counts
        assert pos_g1 == [115]
        assert pos_g10 == list(range(116, 126))
        assert pos_g100 == list(range(126, 226))
        # Every appended row was filed under the group the call named.
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from user_reading_list_issue li"
                " join user_reading_list_group g on g.id = li.group_id"
                " where li.list_id = %s and g.name = %s",
                (list_id, f"{STAMP} book"),
            )
            assert cur.fetchone()[0] == 111
    finally:
        db.rollback()

    with db.cursor() as cur:
        cur.execute(
            "select count(*) from user_reading_list where name = %s",
            (f"{STAMP}-counting",),
        )
        assert cur.fetchone()[0] == 0


def test_user_edition_batch_sql_is_constant_for_1_10_and_100(
    db: psycopg.Connection,
) -> None:
    """`add_user_edition_issues` validates and writes in bounded SQL."""
    from longbox.api.user_editions import add_user_edition_issues

    ids = series_issues(db, 116)
    assert len(ids) == 116
    counting = _CountingConnection(db)
    try:
        with db.cursor() as cur:
            cur.execute(
                "insert into user_edition (name) values (%s) returning id",
                (f"{STAMP}-counting",),
            )
            edition_id = int(cur.fetchone()[0])

        def replay(selection: list[int]) -> tuple[list[str], Any]:
            counting.log.clear()
            result = add_user_edition_issues(counting, edition_id, selection)  # type: ignore[arg-type]
            return list(counting.log), result

        log1, r1 = replay(ids[0:1])
        log10, r10 = replay(ids[1:11])
        log100, r100 = replay(ids[11:111])
        counts = (len(log1), len(log10), len(log100))
        for size, count in zip((1, 10, 100), counts):
            print(f"P7-MEASURE edition batch n={size} statements={count}", flush=True)
        assert counts[0] == counts[1] == counts[2], counts
        assert counts[2] <= 3, counts
        assert r1.added == ids[0:1] and r1.skipped == []
        assert r10.added == ids[1:11] and r10.skipped == []
        assert r100.added == ids[11:111] and r100.skipped == []

        # A held mix costs the same bounded statements; held ids are skipped.
        log_mixed, r_mixed = replay(ids[0:5] + ids[111:116])
        assert r_mixed.added == ids[111:116]
        assert r_mixed.skipped == ids[0:5]
        print(
            f"P7-MEASURE edition batch mixed held=5 fresh=5 statements={len(log_mixed)}",
            flush=True,
        )
        assert len(log_mixed) == counts[2], (len(log_mixed), counts)

        # All held: no insert is needed, and the answer still names every skip.
        log_held, r_held = replay(ids[0:5])
        assert r_held.added == [] and r_held.skipped == ids[0:5]
        print(
            f"P7-MEASURE edition batch all-held n=5 statements={len(log_held)}",
            flush=True,
        )
        assert len(log_held) <= counts[2]
    finally:
        db.rollback()

    with db.cursor() as cur:
        cur.execute(
            "select count(*) from user_edition where name = %s",
            (f"{STAMP}-counting",),
        )
        assert cur.fetchone()[0] == 0


def test_fork_sql_is_constant_for_1_10_and_100(db: psycopg.Connection) -> None:
    """`fork_derived_edition` edits an existing fork in bounded SQL."""
    from longbox.api.user_editions import fork_derived_edition

    with db.cursor() as cur:
        # A small derived book that resolves through v_edition, so the fork
        # source read answers; single-series, so its copy order is its contents
        # order.
        cur.execute(
            "select e.id from canonical_edition e"
            " join v_edition v on v.edition_id = e.id"
            " where (select count(*) from edition_issue ei"
            "         where ei.canonical_edition_id = e.id) between 3 and 8"
            "   and (select count(distinct ci.canonical_series_id)"
            "         from edition_issue ei"
            "         join canonical_issue ci on ci.id = ei.canonical_issue_id"
            "         where ei.canonical_edition_id = e.id) = 1"
            " order by e.id limit 1"
        )
        row = cur.fetchone()
    assert row is not None, "the fixture needs a small single-series derived book"
    edition_id = int(row[0])
    with db.cursor() as cur:
        cur.execute(
            "select ei.canonical_issue_id from edition_issue ei"
            " where ei.canonical_edition_id = %s order by ei.canonical_issue_id",
            (edition_id,),
        )
        source_ids = [int(r[0]) for r in cur.fetchall()]
    fresh = [i for i in series_issues(db, 120) if i not in set(source_ids)]
    assert len(fresh) >= 111

    counting = _CountingConnection(db)
    try:
        # The creation call: copies the book, then applies the first edit.
        counting.log.clear()
        created = fork_derived_edition(counting, edition_id, add=fresh[0:1])  # type: ignore[arg-type]
        fork_id = int(created.id)
        print(f"P7-MEASURE fork create+add1 statements={len(counting.log)}", flush=True)

        def replay(
            add: list[int] | None = None, remove: list[int] | None = None
        ) -> tuple[list[str], Any]:
            counting.log.clear()
            result = fork_derived_edition(counting, edition_id, add=add, remove=remove)  # type: ignore[arg-type]
            assert int(result.id) == fork_id
            return list(counting.log), result

        # Additions only, on the existing fork.
        log_a1, _ = replay(add=fresh[1:2])
        log_a10, _ = replay(add=fresh[2:12])
        log_a100, _ = replay(add=fresh[12:112])
        add_counts = (len(log_a1), len(log_a10), len(log_a100))
        for size, count in zip((1, 10, 100), add_counts):
            print(f"P7-MEASURE fork add n={size} statements={count}", flush=True)
        assert add_counts[0] == add_counts[1] == add_counts[2], add_counts
        assert add_counts[2] <= 6, add_counts

        # Removals only.
        log_r1, _ = replay(remove=fresh[1:2])
        log_r10, _ = replay(remove=fresh[2:12])
        log_r100, _ = replay(remove=fresh[12:112])
        remove_counts = (len(log_r1), len(log_r10), len(log_r100))
        for size, count in zip((1, 10, 100), remove_counts):
            print(f"P7-MEASURE fork remove n={size} statements={count}", flush=True)
        assert remove_counts[0] == remove_counts[1] == remove_counts[2], remove_counts
        assert remove_counts[2] <= 5, remove_counts

        # Remove-before-add in one call: the same ids leave and rejoin at the
        # end, in request order, and the call stays bounded.
        log_m, mixed = replay(add=source_ids[0:3], remove=source_ids[0:3])
        print(
            f"P7-MEASURE fork mixed add=3 remove=3 statements={len(log_m)}", flush=True
        )
        assert len(log_m) <= 7, len(log_m)
        held = {issue.canonical_issue_id: issue.position for issue in mixed.issues}
        tail = sorted(mixed.issues, key=lambda issue: issue.position)[-3:]
        assert [issue.canonical_issue_id for issue in tail] == source_ids[0:3]
        assert len({held[i] for i in source_ids[0:3]}) == 3
    finally:
        db.rollback()

    with db.cursor() as cur:
        cur.execute(
            "select count(*) from user_edition where forked_from_edition_id = %s",
            (edition_id,),
        )
        assert cur.fetchone()[0] == 0


# --- The HTTP pins: the existing routes keep every semantic --------------------


def test_series_all_appends_in_run_order_and_reappend_is_idempotent(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The whole-series route: order, counts, positions, idempotence, re-append."""
    before = snapshot(db)
    with db.cursor() as cur:
        cur.execute(
            "select cs.id, count(*) from canonical_series cs"
            " join canonical_issue ci on ci.canonical_series_id = cs.id"
            " group by cs.id having count(*) between 5 and 40"
            " order by count(*), cs.id limit 1"
        )
        row = cur.fetchone()
    assert row is not None, "the fixture needs a small series"
    series_id, size = int(row[0]), int(row[1])
    list_id = make_list(client, f"{STAMP}-series")
    try:
        whole = client.post(f"/lists/{list_id}/series/{series_id}/all")
        assert whole.status_code == 200, whole.text
        assert whole.json()["added"] == size, whole.json()
        assert whole.json()["skipped"] == 0
        assert whole.json()["positions"] == list(range(1, size + 1))

        # Idempotent: the same button again adds nothing and skips every issue.
        again = client.post(f"/lists/{list_id}/series/{series_id}/all")
        assert again.status_code == 200
        assert again.json()["added"] == 0
        assert again.json()["skipped"] == size
        assert again.json()["positions"] == []

        # Remove one entry, then re-append: the returnee lands at the end, at
        # max(position) + 1, and the list stays dense.
        issues = detail(client, list_id)["issues"]
        assert [i["position"] for i in issues] == list(range(1, size + 1))
        gone = issues[0]["canonical_issue_id"]
        assert client.delete(f"/lists/{list_id}/issues/{gone}").status_code == 204
        back = client.post(f"/lists/{list_id}/series/{series_id}/all")
        assert back.status_code == 200, back.text
        assert back.json()["added"] == 1
        assert back.json()["skipped"] == size - 1
        assert back.json()["positions"] == [size]
        after = detail(client, list_id)["issues"]
        assert len(after) == size
        assert [i["position"] for i in after] == list(range(1, size + 1))
        assert after[-1]["canonical_issue_id"] == gone

        # Refusals write nothing.
        assert (
            client.post(f"/lists/{list_id}/series/{UNKNOWN_ID}/all").status_code == 404
        )
        assert (
            client.post(f"/lists/{UNKNOWN_ID}/series/{series_id}/all").status_code
            == 404
        )
    finally:
        client.delete(f"/lists/{list_id}")
    assert snapshot(db) == before


def test_book_append_adopts_held_ungrouped_entries_and_never_duplicates(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The whole-book route: adoption of held ungrouped entries, one group."""
    before = snapshot(db)
    list_id = make_list(client, f"{STAMP}-book")
    try:
        candidates = client.get(f"/lists/{list_id}/candidates")
        assert candidates.status_code == 200, candidates.text
        books = [
            row for row in candidates.json()["editions"] if row["issue_count"] >= 3
        ]
        assert books, "the fixture needs a derived book with a few issues"
        book = min(books, key=lambda row: (row["issue_count"], row["edition_id"]))
        edition_id = int(book["edition_id"])

        contents = client.get(f"/editions/{edition_id}/contents")
        assert contents.status_code == 200, contents.text
        run: list[int] = []
        seen: set[int] = set()
        for group in contents.json()["groups"]:
            for issue in group["issues"]:
                if issue["canonical_issue_id"] in seen:
                    continue
                seen.add(issue["canonical_issue_id"])
                run.append(int(issue["canonical_issue_id"]))
        assert len(run) == book["issue_count"], (len(run), book)

        # Two of the book's issues are already on the list, ungrouped.
        for issue_id in run[0:2]:
            added = client.post(
                f"/lists/{list_id}/issues", json={"canonical_issue_id": issue_id}
            )
            assert added.status_code == 201, added.text

        whole = client.post(f"/lists/{list_id}/editions/{edition_id}/all")
        assert whole.status_code == 200, whole.text
        assert whole.json()["added"] == len(run) - 2, whole.json()
        assert whole.json()["skipped"] == 2
        assert whole.json()["positions"] == list(range(3, len(run) + 1))

        body = detail(client, list_id)
        # The order is the book's reading order, the two held entries in front.
        assert [i["canonical_issue_id"] for i in body["issues"]] == run
        assert [i["position"] for i in body["issues"]] == list(range(1, len(run) + 1))
        # One group, named after the book, linked to it (D214).
        assert len(body["groups"]) == 1, body["groups"]
        group = body["groups"][0]
        assert group["name"] == book["name"]
        assert group["edition_id"] == edition_id
        assert group["issue_count"] == len(run)
        # The two held entries were adopted into the group, not duplicated and
        # not left ungrouped; their positions never moved.
        assert {i["group_id"] for i in body["issues"]} == {group["id"]}
        assert {i["group_edition_id"] for i in body["issues"]} == {edition_id}
        assert [i["position"] for i in body["issues"][0:2]] == [1, 2]

        # Idempotent: the same book again adds nothing and makes no second group.
        twice = client.post(f"/lists/{list_id}/editions/{edition_id}/all")
        assert twice.status_code == 200
        assert twice.json()["added"] == 0
        assert twice.json()["skipped"] == len(run)
        assert twice.json()["positions"] == []
        assert len(detail(client, list_id)["groups"]) == 1
    finally:
        client.delete(f"/lists/{list_id}")
    assert snapshot(db) == before


def test_fork_remove_before_add_and_first_invalid_rolls_back(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The fork route: remove-before-add, gaps, repeated forks, atomic refusal."""
    before = snapshot(db)
    derived_before = (digest(db, "canonical_edition"), digest(db, "edition_issue"))
    with db.cursor() as cur:
        cur.execute(
            "select e.id from canonical_edition e"
            " join v_edition v on v.edition_id = e.id"
            " where (select count(*) from edition_issue ei"
            "         where ei.canonical_edition_id = e.id) between 3 and 8"
            " order by e.id limit 1"
        )
        row = cur.fetchone()
    assert row is not None, "the fixture needs a small derived book"
    edition_id = int(row[0])

    fork_id: int | None = None
    try:
        # A plain fork first, to learn the copy's own order; then dropped, so
        # the edited fork below is a fresh copy.
        plain = client.post(f"/editions/{edition_id}/fork", json={})
        assert plain.status_code == 200, plain.text
        order = [
            issue["canonical_issue_id"]
            for issue in sorted(plain.json()["issues"], key=lambda i: i["position"])
        ]
        assert len(order) >= 3
        assert client.delete(f"/user-editions/{plain.json()['id']}").status_code == 204

        # Remove and re-add the same first issue in ONE call: the removal runs
        # first, so the issue leaves its slot (a gap stays) and rejoins at the
        # end, at max(position) + 1.
        edited = client.post(
            f"/editions/{edition_id}/fork",
            json={"remove": [order[0]], "add": [order[0]]},
        )
        assert edited.status_code == 200, edited.text
        copy = edited.json()
        fork_id = int(copy["id"])
        issues = sorted(copy["issues"], key=lambda i: i["position"])
        assert [i["canonical_issue_id"] for i in issues] == order[1:] + [order[0]]
        # The gap the removal left is NOT compacted away.
        assert [i["position"] for i in issues] == list(range(2, len(order) + 1)) + [
            len(order) + 1
        ]

        # The first invalid id in the add list refuses the whole call — the
        # removal in the same call rolls back with it.
        before_refusal = snapshot(db)
        refused = client.post(
            f"/editions/{edition_id}/fork",
            json={
                "remove": [order[1]],
                "add": [order[2], UNKNOWN_ID, order[3]],
            },
        )
        assert refused.status_code == 404, refused.text
        assert str(UNKNOWN_ID) in refused.json()["detail"], refused.text
        assert snapshot(db) == before_refusal, "a refused fork still wrote"
        unchanged = client.get(f"/user-editions/{fork_id}")
        assert unchanged.status_code == 200
        assert sorted(unchanged.json()["issues"], key=lambda i: i["position"]) == issues

        # A repeated fork edits the same copy, and a removal leaves its gap.
        again = client.post(f"/editions/{edition_id}/fork", json={"remove": [order[1]]})
        assert again.status_code == 200, again.text
        assert again.json()["id"] == fork_id
        remaining = sorted(again.json()["issues"], key=lambda i: i["position"])
        assert order[1] not in {i["canonical_issue_id"] for i in remaining}
        assert [i["canonical_issue_id"] for i in remaining] == [
            i["canonical_issue_id"]
            for i in issues
            if i["canonical_issue_id"] != order[1]
        ]

        # The derived book never moved.
        assert (digest(db, "canonical_edition"), digest(db, "edition_issue")) == (
            derived_before
        )
    finally:
        if fork_id is not None:
            client.delete(f"/user-editions/{fork_id}")
    assert snapshot(db) == before


def test_user_edition_batch_first_invalid_and_rollback(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The custom book's batched add: first invalid id, dedup, skips, rollback."""
    before = snapshot(db)
    created = client.post("/user-editions", json={"name": f"{STAMP}-batch"})
    assert created.status_code == 201, created.text
    edition_id = int(created.json()["id"])
    ids = series_issues(db, 3)
    try:
        # The first invalid id in request order refuses the whole batch.
        refused = client.post(
            f"/user-editions/{edition_id}/issues/batch",
            json={"canonical_issue_ids": [ids[0], UNKNOWN_ID, ids[1]]},
        )
        assert refused.status_code == 404, refused.text
        assert str(UNKNOWN_ID) in refused.json()["detail"], refused.text
        empty = client.get(f"/user-editions/{edition_id}")
        assert empty.status_code == 200
        assert empty.json()["issues"] == [], "a refused batch still wrote"

        # A repeat inside the request counts once; the answer names both halves.
        batch = client.post(
            f"/user-editions/{edition_id}/issues/batch",
            json={"canonical_issue_ids": [ids[0], ids[0], ids[1]]},
        )
        assert batch.status_code == 200, batch.text
        assert batch.json()["added"] == [ids[0], ids[1]], batch.json()
        assert batch.json()["skipped"] == []

        repeat = client.post(
            f"/user-editions/{edition_id}/issues/batch",
            json={"canonical_issue_ids": [ids[0], ids[0], ids[1]]},
        )
        assert repeat.status_code == 200
        assert repeat.json()["added"] == []
        assert repeat.json()["skipped"] == [ids[0], ids[1]]

        mixed = client.post(
            f"/user-editions/{edition_id}/issues/batch",
            json={"canonical_issue_ids": [ids[0], ids[2]]},
        )
        assert mixed.status_code == 200
        assert mixed.json()["added"] == [ids[2]]
        assert mixed.json()["skipped"] == [ids[0]]

        body = client.get(f"/user-editions/{edition_id}").json()
        assert [i["canonical_issue_id"] for i in body["issues"]] == ids
        assert [i["position"] for i in body["issues"]] == [1, 2, 3]

        # An empty selection is a no-op answer, and an unknown book is a 404.
        noop = client.post(
            f"/user-editions/{edition_id}/issues/batch",
            json={"canonical_issue_ids": []},
        )
        assert noop.status_code == 200, noop.text
        assert noop.json()["added"] == [] and noop.json()["skipped"] == []
        assert (
            client.post(
                f"/user-editions/{UNKNOWN_ID}/issues/batch",
                json={"canonical_issue_ids": [ids[0]]},
            ).status_code
            == 404
        )
    finally:
        client.delete(f"/user-editions/{edition_id}")
    assert snapshot(db) == before
