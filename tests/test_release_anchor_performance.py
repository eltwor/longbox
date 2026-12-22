"""P1a: the release-anchor query does less database work for the same answers.

The claim is performance, and this file pins it without a timing threshold:
the fenced date expression (`next_release._date_once`) must agree with
`cvdates.as_date` on every edge case and on every date text the database
holds, the new anchor query must return exactly what the pre-P1a query
returned for every shelf volume, a single volume must agree with the bulk
read, and the planner must still see one `regexp_match` per date column
rather than one per reference — the expansion P1a removed.

Read-only throughout: every statement is a select or an explain, on a
connection whose transactions are read-only, so this module cannot write to
test data or fixtures even when the regular suite runs it. The repeat
benchmarks stay outside the suite; `reports/P1a.md` records them.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date

import psycopg
import pytest

import harness
import longbox.api.next_release as next_release_module
from longbox.api.cvdates import as_date
from longbox.api.next_release import (
    ANCHORS_SQL,
    _date_once,
    estimate,
    load_overrides,
    resolve_many,
    volume_anchor,
    volume_anchors,
)

#: The pre-P1a anchor query, frozen as the parity reference: ANCHORS_SQL's
#: shape with `as_date`'s unfenced expression in both date columns. P1a changed
#: only those expressions, so this is what the gallery ran before.
REFERENCE_ANCHORS_SQL = """
select volume, max(day) from (
    select i.cv_volume_id as volume, {cv_date} as day
    from cv.issue i
    where i.cv_volume_id = any(%(volumes)s)
    union all
    select cs.cv_volume_id as volume, {gcd_date} as day
    from canonical_issue ci
    join canonical_series cs on cs.id = ci.canonical_series_id
    left join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id
    join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
    where cs.cv_volume_id = any(%(volumes)s)
      and cvi.cv_issue_id is null
) anchors
group by 1
""".format(
    cv_date=as_date("coalesce(nullif(i.store_date, ''), nullif(i.cover_date, ''))"),
    gcd_date=as_date("gi.key_date"),
)

#: The volumes tests/test_next_release_page.py pins (D49/D54), so a data shift
#: fails here as well as there.
PINNED_VOLUMES = (3816, 42594, 6166)

#: Malformed dates, day/month zero, leap years, suffixes and shapes — the
#: categories D49/D54 rule on. Parity is against `as_date` itself; the
#: hand-written expectations for these live in tests/test_next_release_page.py.
EDGE_CASES = (
    "1993-08-15",
    "2024-02-29",
    "2023-02-29",
    "2000-02-29",
    "1900-02-29",
    "1993-02-29",
    "1993-08-00",
    "1993-02-00",
    "2024-02-00",
    "1993-01-00",
    "1993-00-15",
    "1993-00-00",
    "1993-13-01",
    "1993-13-00",
    "1993-02-30",
    "1993-04-31",
    "1993-06-31",
    "1993-11-31",
    "1993-01-32",
    "2024-02-30",
    "0000-01-01",
    "0000-00-00",
    "0001-01-01",
    "9999-12-31",
    "9999-02-29",
    "10000-01-01",
    "",
    "not a date",
    "1993-8-5",
    "1993-08",
    "1993-1-05",
    "1993-12-00T00:00:00",
    "1993-08-15T00:00:00",
    "2024-02-29T23:59:59",
    "1993-08-00T00:00:00",
    "1993-08-15junk",
    "1993-08-151",
    " 1993-08-15",
    "1993-08-15 ",
)


@pytest.fixture(scope="module")
def ro() -> Iterator[psycopg.Connection]:
    """A read-only handle on the suite's database; `harness.dsn()` refuses live."""
    with psycopg.connect(
        harness.dsn(), options="-c default_transaction_read_only=on"
    ) as conn:
        yield conn


@pytest.fixture(scope="module")
def shelf(ro: psycopg.Connection) -> dict[str, object]:
    """Every shelf volume, the resolver's heads, and both queries' anchors.

    The pre-P1a reference query runs once here and is shared by the parity
    tests; it is the slow half of this module and pays for itself once.
    """
    with ro.cursor() as cur:
        cur.execute(
            "select id, cv_volume_id from canonical_series"
            " where cv_volume_id is not null order by id"
        )
        heads = [(int(row[0]), int(row[1])) for row in cur.fetchall()]
    vols = sorted({volume for _, volume in heads} | set(PINNED_VOLUMES))
    with ro.cursor() as cur:
        cur.execute(REFERENCE_ANCHORS_SQL, {"volumes": vols})
        reference = {int(row[0]): row[1] for row in cur.fetchall() if row[1] is not None}
    return {
        "heads": heads,
        "vols": vols,
        "reference": reference,
        "new": volume_anchors(ro, vols),
    }


def test_the_plan_runs_one_regexp_match_per_date_column(
    ro: psycopg.Connection, shelf: dict[str, object]
) -> None:
    """The performance pin, structural rather than temporal.

    With the fence the planner sees one `regexp_match` per date column; without
    it, one per `p[N]` reference. The reference count is asserted too, so the
    pin provably discriminates rather than passing vacuously.
    """
    vols = shelf["vols"]
    assert vols, "no shelf volumes: the parity tests would be vacuous"
    assert ANCHORS_SQL != REFERENCE_ANCHORS_SQL, "P1a's fence is not in ANCHORS_SQL"

    def regexp_calls(sql: str) -> int:
        with ro.cursor() as cur:
            cur.execute("explain (verbose, costs off) " + sql, {"volumes": vols})
            plan = "\n".join(row[0] for row in cur.fetchall())
        return plan.count("regexp_match")

    new = regexp_calls(ANCHORS_SQL)
    old = regexp_calls(REFERENCE_ANCHORS_SQL)
    assert new <= 4, f"the fence is gone: {new} regexp_match calls in the plan"
    assert old >= 20, f"the reference plan changed shape: {old} regexp_match calls"


def test_the_fence_changes_no_edge_case(ro: psycopg.Connection) -> None:
    """Every D49/D54 category, old expression vs fenced, in one read."""
    values = ", ".join("('" + c.replace("'", "''") + "')" for c in EDGE_CASES)
    with ro.cursor() as cur:
        cur.execute(
            f"select v, {as_date('v')} as old, {_date_once('v')} as new"
            f" from (values {values}) as t(v)"
        )
        bad = [(row[0], row[1], row[2]) for row in cur.fetchall() if row[1] != row[2]]
        cur.execute(f"select {as_date('null::text')}, {_date_once('null::text')}")
        null_row = cur.fetchone()
    assert not bad, f"the fence changed the calendar rule: {bad}"
    assert null_row == (None, None), f"null input changed: {null_row}"


def test_the_fence_changes_no_stored_date_text(ro: psycopg.Connection) -> None:
    """Every distinct date text the database holds, old expression vs fenced."""
    with ro.cursor() as cur:
        cur.execute(
            f"""
            select t.v, {as_date('t.v')} as old, {_date_once('t.v')} as new
            from (
                select distinct coalesce(nullif(i.store_date, ''), nullif(i.cover_date, '')) as v
                from cv.issue i
                union
                select distinct gi.key_date from gcd.gcd_issue gi
            ) t
            """
        )
        bad = [(row[0], row[1], row[2]) for row in cur.fetchall() if row[1] != row[2]]
    assert not bad, f"the fence changed stored date texts: {bad[:5]}"


def test_every_shelf_volume_keeps_its_anchor(
    ro: psycopg.Connection, shelf: dict[str, object]
) -> None:
    """The new query returns exactly what the pre-P1a query returned."""
    reference = shelf["reference"]
    assert reference, "no shelf volume carries an anchor: parity would be vacuous"
    assert shelf["new"] == reference, "the new anchor query disagrees on the shelf"


def test_a_single_volume_and_the_bulk_read_agree(
    ro: psycopg.Connection, shelf: dict[str, object]
) -> None:
    """One id in the array and the whole shelf must answer the same, old and new."""
    vols = shelf["vols"]
    bulk = shelf["new"]
    samples = sorted(
        {v for v in PINNED_VOLUMES if v in set(vols)}
        | {vols[0], vols[len(vols) // 2], vols[-1]}
    )
    for volume in samples + [999_999_999]:
        single = volume_anchor(ro, volume)
        assert single == bulk.get(volume), f"volume {volume}: single != bulk"
        with ro.cursor() as cur:
            cur.execute(REFERENCE_ANCHORS_SQL, {"volumes": [volume]})
            old = {int(row[0]): row[1] for row in cur.fetchall() if row[1] is not None}
        assert single == old.get(volume), f"volume {volume}: new != pre-P1a"
    assert volume_anchor(ro, None) is None


def test_resolve_many_matches_the_pre_p1a_anchors(
    ro: psycopg.Connection, shelf: dict[str, object]
) -> None:
    """The bulk resolver, checked against the old anchors and the stored overrides.

    The rule is restated here rather than imported: an override wins verbatim,
    else the estimate rolls from the anchor, else the answer is none.
    """
    heads = shelf["heads"]
    today = date.today()
    overrides = load_overrides(ro, [series_id for series_id, _ in heads])
    expected: dict[int, tuple[date | None, str]] = {}
    for series_id, cv_volume_id in heads:
        override = overrides.get(series_id)
        if override is not None:
            expected[series_id] = (override, "override")
            continue
        derived = estimate(shelf["reference"].get(cv_volume_id), today)
        expected[series_id] = (derived, "estimate" if derived is not None else "none")
    got = resolve_many(ro, heads, today)
    assert {k: (v.date, v.source) for k, v in got.items()} == expected


def test_the_resolve_rule_with_synthetic_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """The override/estimate/none rule with rows no read-only run can write.

    No database is touched: the two readers are replaced in-process, so an
    override exists to prove it wins verbatim and an undated volume proves
    the none path.
    """
    monkeypatch.setattr(
        next_release_module, "load_overrides", lambda conn, ids: {1: date(2027, 3, 5)}
    )
    monkeypatch.setattr(
        next_release_module, "volume_anchors", lambda conn, vols: {10: date(2026, 1, 1)}
    )
    today = date(2026, 6, 1)
    got = resolve_many(None, [(1, 10), (2, 10), (3, None)], today)  # type: ignore[arg-type]
    assert (got[1].date, got[1].source) == (date(2027, 3, 5), "override")
    assert (got[2].date, got[2].source) == (estimate(date(2026, 1, 1), today), "estimate")
    assert (got[3].date, got[3].source) == (None, "none")
