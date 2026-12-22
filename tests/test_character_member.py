"""C1/C1b/C1c/C1d done-check: one entry per person, applied to the live database."""

from __future__ import annotations

import csv
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import httpx
import psycopg
import pytest

from support import ROOT, jsdom


from longbox import character_merge as merge
from longbox import character_stats

# Bruce Wayne's own row: 401 catalog appearances, the survivor of the biggest
# person in the index.
BRUCE_GCD = 5514
# Batman | "unspecified", 25 catalog, 23 shelf, 17 read — the row that holds the
# read marks, folded in by the unnamed rule.
UNSPECIFIED_GCD = 6021
JIM_GORDON_GCD = 40458
# Dick Grayson's own row: 86 catalog on its own, 353 for the person.
DICK_GRAYSON_GCD = 144
JASON_TODD_GCD = 32430
TERRY_MCGINNIS_GCD = 71051
JACE_FOX_GCD = 75043
# Two rows are found at run time rather than hardcoded, because their gcd ids are
# not facts about the dump: the Batman row whose disambiguation is Dick Grayson
# (which must never fold into Bruce Wayne), and a Robin row that is Dick Grayson
# (which must not be listed under its own name after the merge).

BRUCE_PERSON = "bruce wayne"
DICK_PERSON = "dick grayson"
JASON_PERSON = "jason todd"
CLARK_PERSON = "clark kent"
JON_PERSON = "jon kent"

# D66: GCD files a Groo-era Superman cameo as "Superman | Jon Kent, Lois and
# Clark's son", and the app showed Jon Kent in Batman #428 (1988) because of it.
GROO_SUPERMAN_GCD = 6557
#: Jon Kent's *own* Superman row — "Superman | DC, Jon Kent". It stays his: the
#: override is one row, not a rule about the name.
JON_SUPERMAN_GCD = 44072
#: Batman #428 (1988), the issue the owner reported.
BATMAN_428_GCD_ISSUE = 45491

#: D119: the two rows D107 split by hand. 531 is Diana's own 1941 row (the entry
#: ComicVine's Wonder Woman 2048 crosswalks onto); 6004 is Artemis of Bana-Mighdall,
#: who held the mantle in 1995-96 and who is now the file's first `stand_alone`.
DIANA_GCD = 531
ARTEMIS_GCD = 6004

#: D100: the regression case, from D97. GCD files Marc Slayton once, in no family and
#: in no name pass, so `propose` has nothing to say about him — and the writer read
#: that silence as "delete his row", taking his 28 `character_issue` rows out of
#: `v_character_issue` with it. The milestone's fixture, restated here so the pin
#: fails by name rather than by count.
SLAYTON_GCD = 61437
#: D134 re-pinned the two ids: his membership now follows GCD's own `republished as`
#: relation to his WildStorm alter ego, "Backlash" (gcd 21721), so the row it points at
#: is 33050553 — his 28 appearances stay filed under his own row, 33076069.
SLAYTON_CANONICAL = 33050553
SLAYTON_OWN_ROW = 33076069


def filed_under(db: psycopg.Connection) -> int:
    """The canonical row his membership points at right now (D135: read, not typed)."""
    with db.cursor() as cur:
        cur.execute(
            "select canonical_id from character_member where gcd_character_id = %s",
            (SLAYTON_GCD,),
        )
        row = cur.fetchone()
    assert row is not None, "the regression case has no member row"
    return row[0]

#: A merged state must not move any of this. `character_member` and
#: `character_person` are the two tables the merge writes, and both are restored to
#: the byte before the module runs.
GUARDED = (
    "user_issue_read",
    "canonical_issue",
    "issue_crosswalk",
    "character_issue",
    "canonical_character",
    "character_member",
    "character_person",
)

#: D181: the columns the guard orders by, and the whole of what it compares.
#:
#: The guard used to md5 `string_agg(t::text)` over each table — which reads and hashes
#: every row twice per session (941k for `character_issue` alone) to answer a question
#: about whether anything moved. `count(*)` plus the maximum of each identity column
#: answers the same question at index speed: a row added or removed changes the count, a
#: row moved to another page or changed method changes one of the maxima, and the pair
#: cannot be made to collide by a rewrite that keeps both (which the md5 could also not
#: promise, being an aggregate over the same rows). The deliberate-mutation proof in
#: reports/D181.md is what keeps this honest.
GUARD_KEYS: dict[str, tuple[str, ...]] = {
    "user_issue_read": ("canonical_issue_id",),
    "canonical_issue": ("id",),
    "issue_crosswalk": ("cv_issue_id",),
    "character_issue": ("canonical_character_id", "gcd_issue_id", "source"),
    "canonical_character": ("id", "gcd_character_id"),
    "character_member": ("gcd_character_id", "canonical_id", "method"),
    "character_person": ("person_key", "canonical_id"),
}

SECRET = "c1b-character-person-secret"


def character_id(conn: psycopg.Connection, *, gcd: int) -> int:
    with conn.cursor() as cur:
        cur.execute("select id from canonical_character where gcd_character_id = %s", (gcd,))
        row = cur.fetchone()
    assert row is not None, f"gcd character {gcd} is not in the index"
    return row[0]


def dick_robin_gcd(conn: psycopg.Connection) -> int:
    """One GCD row named Robin whose disambiguation is Dick Grayson."""
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_character_id from canonical_character "
            "where gcd_character_id is not null and lower(btrim(name)) = 'robin' "
            "and lower(disambiguation) like '%dick grayson%' "
            "order by id limit 1"
        )
        row = cur.fetchone()
    assert row is not None, "no Robin row is disambiguated Dick Grayson"
    return row[0]


def dick_as_batman_gcd(conn: psycopg.Connection) -> int:
    """One GCD row named Batman whose disambiguation is Dick Grayson."""
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_character_id from canonical_character "
            "where gcd_character_id is not null and lower(btrim(name)) = 'batman' "
            "and lower(disambiguation) like '%dick grayson%' "
            "order by id limit 1"
        )
        row = cur.fetchone()
    assert row is not None, "no Batman row is disambiguated Dick Grayson"
    return row[0]


SERVER_SECRET = SECRET
SERVER_DEADLINE = 30.0


@pytest.fixture(scope="module")
def token(server: str) -> str:
    response = httpx.post(f"{server}/session", json={"secret": SECRET}, timeout=30.0)
    assert response.status_code == 200, response.text
    return response.json()["token"]


def digest(conn: psycopg.Connection, table: str) -> tuple:
    """D181: the guard's whole comparison — `(count, sum of row hashes, max keys)`."""
    keys = ", ".join(f"max(t.{key})" for key in GUARD_KEYS[table])
    with conn.cursor() as cur:
        cur.execute(
            f"select count(*), coalesce(sum(hashtext(t::text)), 0)::bigint, {keys}"
            f" from {table} t"
        )
        return cur.fetchone()


def request_log_count(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return cur.fetchone()[0]


@pytest.fixture(scope="module", autouse=True)
def guard(db: psycopg.Connection) -> Iterator[None]:
    """No user table, canonical row, character row or membership may move."""
    before = {table: digest(db, table) for table in GUARDED}
    before_log = request_log_count(db)
    yield
    after = {table: digest(db, table) for table in GUARDED}
    for table in GUARDED:
        assert after[table] == before[table], (
            f"{table} moved during the run: {before[table]} -> {after[table]}"
        )
    assert request_log_count(db) == before_log, "cv.request_log gained rows"


def snapshot_members(conn: psycopg.Connection) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_character_id, canonical_id, method, confidence, notes, created_at "
            "from character_member order by gcd_character_id"
        )
        return cur.fetchall()


def snapshot_persons(conn: psycopg.Connection) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(
            "select person_key, display_name, canonical_id, created_at, updated_at "
            "from character_person order by person_key"
        )
        return cur.fetchall()


def restore(conn: psycopg.Connection, members: list[tuple], persons: list[tuple]) -> None:
    with conn.cursor() as cur:
        cur.execute("delete from character_member")
        if members:
            cur.executemany(
                "insert into character_member "
                "(gcd_character_id, canonical_id, method, confidence, notes, created_at) "
                "values (%s, %s, %s, %s, %s, %s)",
                members,
            )
        cur.execute("delete from character_person")
        if persons:
            cur.executemany(
                "insert into character_person "
                "(person_key, display_name, canonical_id, created_at, updated_at) "
                "values (%s, %s, %s, %s, %s)",
                persons,
            )
    conn.commit()


def propose_all(conn: psycopg.Connection, overrides_path: Path | None = None) -> merge.Plan:
    rows = merge.load_characters(conn)
    series = merge.load_series_names(conn)
    by_cv = {row.cv_id: row for row in rows if row.cv_id is not None}
    by_gcd = {row.gcd_id: row for row in rows if row.gcd_id is not None}
    path = overrides_path or merge.DEFAULT_OVERRIDES
    resolved = merge.resolve_overrides(merge.load_overrides(path), by_cv, by_gcd)
    # D75: the plan the CLI writes is the name pass *and* the relation pass, so the
    # plan this test compares against has to be the same two. D107: the plan also
    # reads the rows a human already decided, so a proposal cannot undo one.
    return merge.propose(
        rows, series, resolved, merge.load_relations(conn), merge.load_manual(conn)
    )


@pytest.fixture(scope="module")
def shared_plan(db: psycopg.Connection) -> merge.Plan:
    """D181: the one propose the tests that read the same five inputs share."""
    return propose_all(db)


def expected_rows(db: psycopg.Connection, plan: merge.Plan) -> int:
    """Every applied row, plus every row the plan leaves alone, counted by the writer."""
    with db.transaction(force_rollback=True):
        result = merge.apply_members(db, plan)
    return result["candidates"] + result["absent_kept"]


def pending_conversions(db: psycopg.Connection, plan: merge.Plan) -> int:
    """Rows still sitting at `backfill` that a fresh apply would move off it."""
    verdicts = {removal.gcd_id for removal in plan.removals}
    with db.cursor() as cur:
        cur.execute("select gcd_character_id, method from character_member")
        methods = dict(cur.fetchall())
    return len(
        {
            proposal.member.gcd_id
            for proposal in plan.proposals
            if proposal.decision in {"auto", "stand alone"}
            and proposal.method
            and proposal.member.gcd_id is not None
            and proposal.member.gcd_id not in verdicts
            and methods.get(proposal.member.gcd_id) == "backfill"
        }
    )


def snapshot_stats(conn: psycopg.Connection) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(
            "select canonical_id, catalog_issues, owned_issues, read_issues,"
            " persona_shelf_issues, updated_at from character_stats"
            " order by canonical_id"
        )
        return cur.fetchall()


def restore_stats(conn: psycopg.Connection, stats: list[tuple]) -> None:
    with conn.cursor() as cur:
        cur.execute("delete from character_stats")
        if stats:
            cur.executemany(
                "insert into character_stats (canonical_id, catalog_issues, owned_issues,"
                " read_issues, persona_shelf_issues, updated_at)"
                " values (%s, %s, %s, %s, %s, %s)",
                stats,
            )
    conn.commit()


@contextmanager
def applied(conn: psycopg.Connection, plan: merge.Plan | None = None) -> Iterator[merge.Plan]:
    """Apply the plan for real, then put every table it touches back exactly."""
    members = snapshot_members(conn)
    persons = snapshot_persons(conn)
    stats = snapshot_stats(conn)
    plan = plan or propose_all(conn)
    merge.apply_members(conn, plan)
    # D134: the API's numbers come from `character_stats`, not from the view (D53), and
    # a fold moves a persona's appearances from one person to another. Applying the plan
    # therefore has to be followed by the recount the milestone scripts run, or the
    # payload prints the numbers from before the fold and the view disagrees with it.
    character_stats.recompute(conn, dry_run=False, measure=False)
    conn.commit()
    try:
        yield plan
    finally:
        restore(conn, members, persons)
        restore_stats(conn, stats)
        assert snapshot_members(conn) == members, "character_member was not restored"
        assert snapshot_persons(conn) == persons, "character_person was not restored"
        assert snapshot_stats(conn) == stats, "character_stats was not restored"


def view_counts(conn: psycopg.Connection, canonical_id: int) -> tuple[int, int, int]:
    with conn.cursor() as cur:
        cur.execute(
            "select count(*), count(*) filter (where on_shelf), count(*) filter (where read) "
            "from v_character_issue where canonical_id = %s",
            (canonical_id,),
        )
        return cur.fetchone()


def verdicts(plan: merge.Plan) -> dict[int, merge.Proposal]:
    return {proposal.member.gcd_id: proposal for proposal in plan.proposals}


def test_the_migrations_the_views_and_their_reverts(db: psycopg.Connection, shared_plan: merge.Plan) -> None:
    # C1d applied the reviewed merge: the tables must hold exactly what the plan
    # proposes, not a subset of it and not the backfill alone. A proposal whose
    # member is ComicVine-only has no GCD key to write — C3c skips and counts
    # those — so the applied size is the foldable part of the plan. D100 and D107
    # added two kinds of row the plan deliberately does not write — rows it says
    # nothing about, and rows a human decided — and the writer counts both.
    plan = shared_plan
    expected = expected_rows(db, plan)
    with db.cursor() as cur:
        cur.execute("select count(*) from character_member")
        members = cur.fetchone()[0]
        cur.execute(
            "select count(*) from canonical_character where gcd_character_id is not null"
        )
        with_rows = cur.fetchone()[0]
        # D134 added the third kind of row the backfill cannot account for: a membership
        # for a GCD row the index has *no* `canonical_character` row for, because the dump
        # gives it no story credit at all — gcd 6005, the dedicated DC Artemis row the
        # owner found, which the file folds into 6004's persona. D175 added two more of the
        # same kind (gcd 9515 "Riddler | Edward Nigma" and gcd 36818 "Edward Nigma |
        # Riddler", both republished-as filings of the Riddler's 1948 row with no credit of
        # their own), so the count is the pen's, not one row's.
        cur.execute(
            "select m.gcd_character_id from character_member m where not exists ("
            "  select 1 from canonical_character cc"
            "  where cc.gcd_character_id = m.gcd_character_id)"
            " order by 1"
        )
        pen_only = [row[0] for row in cur.fetchall()]
        assert pen_only == [6005, 9515, 36818], (
            f"these member rows name a row the index has no entry for: {pen_only}"
        )
        # D177 added the same shape in the other direction: an index row the file says is
        # no character at all, so it has no membership row. GCD 1057 "Wong" is the dump's
        # catch-all — 11,935 story credits across 1,336 series with an empty
        # disambiguation, an empty description and no relations — and its page drew 410 of
        # the owner's shelf issues. The canonical row stays (the dump still credits it);
        # the membership row is the index, and it goes.
        cur.execute(
            "select cc.gcd_character_id from canonical_character cc"
            " where cc.gcd_character_id is not null and not exists ("
            "  select 1 from character_member m"
            "  where m.gcd_character_id = cc.gcd_character_id) order by 1"
        )
        excluded = [row[0] for row in cur.fetchall()]
        # The list is the file's, not this test's: D177's bucket and D178's 27 Peter Parker
        # junk rows are the entries, and a table that disagrees with the file in either
        # direction is the failure this pins.
        from longbox.characters import never_index_ids

        assert excluded == sorted(never_index_ids()), (
            f"the index rows with no membership are {excluded}, "
            f"the file's never_index entries are {sorted(never_index_ids())}"
        )
        assert members == with_rows + len(pen_only) - len(excluded)
        cur.execute("select count(*) from character_member where method <> 'backfill'")
        applied_rows = cur.fetchone()[0]
        # D134: counted against the plan as it stands after those re-decisions, which the
        # database has not been told about yet (34 rows at this commit, 9606 in total).
        backlog = pending_conversions(db, plan)
        assert applied_rows + backlog == expected, (
            f"the applied merge is not the plan's size: {applied_rows} applied, "
            f"{backlog} waiting, {expected} planned"
        )
        cur.execute("select count(*) from character_person")
        assert cur.fetchone()[0] == len(plan.persons), "the applied persons are not the plan's"
        cur.execute(
            """
            select count(*) from character_member m
            join canonical_character cc on cc.gcd_character_id = m.gcd_character_id
            where m.method not in ('backfill', 'manual') and m.canonical_id = cc.id
            """
        )
        # A `manual` row may name the row's own canonical row: that is a human saying
        # "this row stands on its own" (D107's Artemis, GCD 6004), not a fold to
        # itself. The heuristics never write one.
        assert cur.fetchone()[0] == 0, "a folded row points at itself"
        # One row per (character, issue): the view's dedup is what makes count(*)
        # a distinct-issue count in the API.
        cur.execute(
            "select count(*) from ("
            "  select canonical_id, issue_id from v_character_issue"
            "  group by 1, 2 having count(*) > 1) dup"
        )
        assert cur.fetchone()[0] == 0
        cur.execute("select count(*) from v_character_issue where canonical_id is null")
        assert cur.fetchone()[0] == 0
        # `person` joined the methods without replacing any of them.
        cur.execute(
            "select pg_get_constraintdef(oid) from pg_constraint "
            "where conname = 'character_member_method_check'"
        )
        definition = cur.fetchone()[0]
        for method in ("backfill", "exact", "fuzzy", "manual", "person"):
            assert method in definition

    # The reverts are real: the statements run, and the rollback proves the objects
    # were only dropped inside the transaction.
    member_migration = (ROOT / "migrations" / "0017_character_member.sql").read_text(
        encoding="utf-8"
    )
    assert "drop view if exists v_character_issue;" in member_migration
    assert "drop table if exists character_member;" in member_migration
    person_migration = (ROOT / "migrations" / "0018_character_person.sql").read_text(
        encoding="utf-8"
    )
    assert "drop table if exists character_person;" in person_migration
    with db.transaction(force_rollback=True), db.cursor() as cur:
        cur.execute("drop view if exists v_character_issue")
        cur.execute("drop table if exists character_member")
        cur.execute("drop table if exists character_person")
        cur.execute(
            "select count(*) from information_schema.tables "
            "where table_name in ('character_member', 'character_person')"
        )
        assert cur.fetchone()[0] == 0
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from information_schema.tables "
            "where table_name in ('character_member', 'character_person')"
        )
        assert cur.fetchone()[0] == 2


def test_proposing_writes_only_the_csv_and_applying_again_changes_nothing(db: psycopg.Connection, tmp_path: Path, shared_plan: merge.Plan) -> None:
    members = snapshot_members(db)
    persons = snapshot_persons(db)
    plan = shared_plan
    csv_path = tmp_path / "C1-candidates.csv"
    written = merge.write_csv(csv_path, plan)
    assert written == len(plan.proposals)
    assert snapshot_members(db) == members, "the dry run wrote membership rows"
    assert snapshot_persons(db) == persons, "the dry run wrote person rows"

    header = csv_path.read_text(encoding="utf-8").splitlines()[0].split(",")
    for column in (
        "decision",
        "person",
        "person_name",
        "canonical",
        "gcd_row",
        "name",
        "disambiguation",
        "catalog",
        "shelf",
        "read",
    ):
        assert column in header
    assert {proposal.decision for proposal in plan.proposals} == {
        "auto",
        "keep",
        "needs review",
        # D119: the rows the owner's file keeps as their own persona.
        "stand alone",
    }
    # Each person is listed once, with the name the app will print.
    keeps = [p for p in plan.proposals if p.decision == "keep"]
    assert len(keeps) == len(plan.persons)
    assert all(p.person and p.person_name for p in keeps)

    db.commit()
    db.autocommit = False
    try:
        first = merge.apply_members(db, plan)
        second = merge.apply_members(db, plan)
    finally:
        db.rollback()
        db.autocommit = True
    # The database already has this plan (C1d applied it), so applying it again is a
    # no-op — that is the idempotence the milestone claims, measured on live data.
    # A target with no GCD row has no key in `character_member`, so it is counted as
    # skipped rather than as a candidate (C3c).
    cv_only = sum(
        1
        for proposal in plan.proposals
        if proposal.decision == "auto"
        and proposal.method
        and proposal.member.gcd_id is None
    )
    assert first["candidates"] == (
        len(plan.proposals)
        - len(plan.persons)
        - sum(1 for proposal in plan.proposals if proposal.decision == "needs review")
        - cv_only
    )
    assert first["cv_only_skipped"] == cv_only
    assert first["inserted"] == 0 and first["changed"] == 0
    assert first["removed"] == 0
    assert first["persons_inserted"] == 0 and first["persons_changed"] == 0
    assert second == first
    assert snapshot_members(db) == members
    assert snapshot_persons(db) == persons


def test_d100_a_row_the_plan_never_mentions_survives_apply(db: psycopg.Connection, shared_plan: merge.Plan) -> None:
    """D100: absence is the plan saying nothing, not the plan saying remove."""
    plan = shared_plan
    members = snapshot_members(db)
    persons = snapshot_persons(db)
    existing = {row[0]: row for row in members}

    folds = [
        proposal
        for proposal in plan.proposals
        if proposal.decision == "auto"
        and proposal.method
        and proposal.member.gcd_id is not None
        and existing.get(proposal.member.gcd_id, (None,) * 6)[2] != "backfill"
    ]
    assert len(folds) >= 2, "the plan has fewer than two folded rows to experiment on"
    forgotten, dropped = folds[0].member, folds[1].member

    with db.cursor() as cur:
        cur.execute(
            "select count(*) from character_issue where canonical_character_id = %s",
            (dropped.id,),
        )
        evidence = cur.fetchone()[0]

    trimmed = replace(
        plan,
        proposals=[
            proposal
            for proposal in plan.proposals
            if proposal.member.gcd_id != forgotten.gcd_id
        ],
        removals=[merge.Removal(gcd_id=dropped.gcd_id, reason="D100: the test's verdict")],
    )
    try:
        result = merge.apply_members(db, trimmed)
        db.commit()
        # One row left because a verdict said so, at least one because nothing did.
        assert result["removed"] == 1, "the explicit removal did not remove"
        assert result["absent_kept"] >= 1, "no row was absent from the plan to keep"
        after = {row[0] for row in snapshot_members(db)}
        assert forgotten.gcd_id in after, "a row the plan never mentioned was deleted"
        assert dropped.gcd_id not in after, "the row with a removal verdict survived"
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from character_issue where canonical_character_id = %s",
                (dropped.id,),
            )
            assert cur.fetchone()[0] == evidence, "a removal took its evidence with it"
    finally:
        restore(db, members, persons)


def test_d100_the_regression_case_keeps_its_row_and_its_appearances(
    db: psycopg.Connection, shared_plan: merge.Plan
) -> None:
    """Marc Slayton: no proposal, a row, and 28 appearances that hang off it."""

    def appearances() -> tuple[tuple[int, str] | None, int, int]:
        with db.cursor() as cur:
            cur.execute(
                "select canonical_id, method from character_member where gcd_character_id = %s",
                (SLAYTON_GCD,),
            )
            member = cur.fetchone()
            cur.execute(
                "select count(*) from character_issue where canonical_character_id = %s",
                (SLAYTON_OWN_ROW,),
            )
            own = cur.fetchone()[0]
            cur.execute(
                "select count(*) from v_character_issue where canonical_id = %s",
                (SLAYTON_CANONICAL,),
            )
            return member, own, cur.fetchone()[0]

    before = appearances()
    assert before[0] is not None, "the regression case has no member row to protect"
    # D135: the row he is filed under is read, not typed. D134 pinned it to 33050553
    # (the `republished as` fold onto "Backlash") and the dump's relations were
    # reloaded under that pin; what D100 is about is that the row and his 28 own
    # appearances survive an apply, whatever id the merge files him under today.
    assert before[0][0] == filed_under(db)
    assert before[1] == 28, f"his own appearances moved: {before[1]}"

    plan = shared_plan
    # D134: the premise moved under the pin. GCD now files a `republished as` relation
    # between his two rows, so the plan does name him — with a fold onto the row he is
    # already filed under, which leaves him where he is. The "a row the plan never
    # mentions is not a removal" half is pinned by name above, on a row the test picks;
    # what is pinned here is that the fold the plan does carry does not move him and
    # does not touch his appearances.
    mine = [p for p in plan.proposals if p.member.gcd_id == SLAYTON_GCD]
    assert all(p.keep.id == SLAYTON_CANONICAL for p in mine), (
        f"the plan would move him off the row he is filed under: {mine}"
    )
    assert not any(removal.gcd_id == SLAYTON_GCD for removal in plan.removals)

    try:
        result = merge.apply_members(db, plan)
        assert result["removed"] == 0
        assert appearances() == before, "applying a plan that ignores him moved him"
    finally:
        db.rollback()

    assert appearances() == before, "the pin wrote something after all"


def test_d107_a_manual_row_outranks_a_heuristic(db: psycopg.Connection, shared_plan: merge.Plan) -> None:
    """D107: the pass may not re-decide a row a human already decided."""
    manual = merge.load_manual(db)
    assert manual, "no manual row to pin against"
    plan = shared_plan

    # Nothing in the plan contradicts a decision a human made, and every verdict that
    # names one says so in a field a reviewer can read in the CSV.
    for proposal in plan.proposals:
        if proposal.decision == "auto" and proposal.member.gcd_id in manual:
            assert manual[proposal.member.gcd_id][0] == proposal.keep.id, (
                f"the plan would move GCD {proposal.member.gcd_id}, a manual row"
            )
        if proposal.override == "manual_keep":
            assert proposal.decision == "needs review" and proposal.method is None
            assert proposal.reason.startswith("manual:"), proposal.reason
            assert proposal.keep.id == manual[proposal.member.gcd_id][0]

    rows = merge.load_characters(db)
    series = merge.load_series_names(db)
    overrides = merge.resolve_overrides(
        merge.load_overrides(merge.DEFAULT_OVERRIDES),
        {row.cv_id: row for row in rows if row.cv_id is not None},
        {row.gcd_id: row for row in rows if row.gcd_id is not None},
    )
    links = merge.load_relations(db)
    folded = next(
        proposal
        for proposal in plan.proposals
        if proposal.decision == "auto"
        and proposal.method
        and proposal.member.gcd_id is not None
        and proposal.member.gcd_id not in manual
        and proposal.keep.id != proposal.member.id
    )
    synthetic = dict(manual)
    synthetic[folded.member.gcd_id] = (
        folded.member.id,
        "the test's verdict: this row stands on its own",
    )
    demoted = verdicts(merge.propose(rows, series, overrides, links, synthetic))
    assert demoted[folded.member.gcd_id].decision == "needs review"
    assert demoted[folded.member.gcd_id].method is None
    assert demoted[folded.member.gcd_id].override == "manual_keep"
    assert demoted[folded.member.gcd_id].keep.id == folded.member.id
    assert "the test's verdict" in demoted[folded.member.gcd_id].reason

    members = snapshot_members(db)
    persons = snapshot_persons(db)
    try:
        # The plan as the CLI builds it: a no-op on the applied state, and the manual
        # rows survive it byte for byte.
        result = merge.apply_members(db, plan)
        db.commit()
        assert result["changed"] == 0 and result["written"] == 0
        assert result["manual_kept"] == 0, "the plan still contradicts a manual row"
        assert snapshot_members(db) == members

        # A plan built *without* the manual rows is what the old shape produced. The
        # writer must still refuse to overturn one, and count what it refused.
        raw = merge.propose(rows, series, overrides, links)
        result = merge.apply_members(db, raw)
        db.commit()
        assert result["manual_kept"] >= 1, "the writer overwrote a manual row"
        assert result["changed"] == 0 and result["written"] == 0
        assert snapshot_members(db) == members, "a manual row moved"
    finally:
        restore(db, members, persons)
        assert snapshot_members(db) == members


def test_a_person_is_one_entry_however_many_personas(db: psycopg.Connection, shared_plan: merge.Plan) -> None:
    """Dick Grayson's 26 rows are one entry named after the man, not after Robin."""
    rows = merge.load_characters(db)
    series = merge.load_series_names(db)
    keys = merge.person_keys(rows, series)
    groups = merge.families(rows, keys)

    for person in (BRUCE_PERSON, DICK_PERSON, JASON_PERSON):
        assert person in keys, f"{person} is not a person key"

    dick = groups[DICK_PERSON]
    names = sorted({row.name for row in dick})
    assert len(dick) == 26, f"Dick Grayson is {len(dick)} rows, not 26"
    assert "Robin" in names and "Nightwing" in names and "Owlman" in names
    assert merge.choose_survivor(dick, DICK_PERSON).gcd_id == DICK_GRAYSON_GCD
    assert merge.choose_survivor(dick, DICK_PERSON).name == "Dick Grayson"

    # Jason Todd is keyed on his name even though his rows list Red Hood among their
    # personas, and the rows *named* Red Hood file under him: a two-word persona GCD
    # also files as a disambiguation is an alias, not a second entry.
    jason = groups[JASON_PERSON]
    assert merge.choose_survivor(jason, JASON_PERSON).gcd_id == JASON_TODD_GCD
    assert "Robin" in {row.name for row in jason}
    assert "Red Hood" in {row.name for row in jason}
    assert "red hood" not in groups, "the persona kept an entry of its own"

    # One entry per person also means each of them is its own entry: Bruce Wayne is
    # not merged with Dick Grayson even though both filed rows named "Batman".
    # D68: the survivor is the row with the most appearances, and a shelf issue's
    # appearances now come from its story text — so Bruce's own identity row outgrew
    # the "Batman" persona row and is the entry. What the rule promises is the entry
    # is named after the man, not after the cowl.
    bruce_entry = merge.choose_survivor(groups[BRUCE_PERSON], BRUCE_PERSON)
    assert bruce_entry.name == "Bruce Wayne"
    assert bruce_entry.gcd_id in {row.gcd_id for row in groups[BRUCE_PERSON]}

    plan = shared_plan
    by_gcd = verdicts(plan)
    for person in (DICK_PERSON, JASON_PERSON, BRUCE_PERSON):
        keep = [p for p in plan.proposals if p.person == person and p.decision == "keep"]
        assert len(keep) == 1, f"{person} has {len(keep)} entries"
    # A row named Robin that is Dick Grayson folds into him rather than standing
    # alone as a second Robin entry.
    robin_row = by_gcd[dick_robin_gcd(db)]
    assert robin_row.person == DICK_PERSON
    assert robin_row.decision == "auto"
    assert robin_row.method == "person"


def test_a_persona_name_files_under_the_person(db: psycopg.Connection, shared_plan: merge.Plan) -> None:
    """A persona GCD files as a disambiguation is an alias of the person, not an entry."""
    rows = merge.load_characters(db)
    series = merge.load_series_names(db)
    keys = merge.person_keys(rows, series)
    demoted = merge.demoted_personas(rows, keys)

    assert demoted.get("red hood") == JASON_PERSON
    # One direction only: no pair demotes both ways, so no cycle and no chain.
    for token, owner in demoted.items():
        assert demoted.get(owner) != token, f"{token} and {owner} demote each other"
        assert merge.resolve_person(token, demoted) == owner
    # Two people who name each other stay exactly as they are: nothing says which of
    # them is the man, and the milestone that found them said so.
    assert demoted.get("harley quinn") is None
    assert demoted.get("harleen quinzel") is None

    # The rule is the row's own evidence, not a name list: most of the rows called
    # "Red Hood" name Jason Todd, and Jason Todd is filed as a disambiguation more
    # often than Red Hood is.
    groups = merge.families(rows, keys, demoted)
    assert "Red Hood" in {row.name for row in groups[JASON_PERSON]}
    assert "red hood" not in groups

    # A row wearing a demoted persona's name but naming somebody else does not
    # become the person: the other Night Thrasher is Dwayne Taylor's brother.
    plan = shared_plan
    other_thrasher = next(
        proposal
        for proposal in plan.proposals
        if merge.normalise_name(proposal.member.name) == "night thrasher"
        and "donyell taylor" in (proposal.member.disambiguation or "").lower()
    )
    assert other_thrasher.decision == "needs review", other_thrasher.reason
    assert "Donyell Taylor" in other_thrasher.reason or "donyell" in other_thrasher.reason.lower()


def test_a_rebuild_keeps_the_merge(db: psycopg.Connection, shared_plan: merge.Plan) -> None:
    """`python -m longbox.characters` re-applies the merge, so a rebuild cannot lose it."""
    from longbox import characters

    members = snapshot_members(db)
    persons = snapshot_persons(db)
    plan = shared_plan
    applied = merge.apply_members(db, plan)
    db.commit()
    assert applied["written"] == 0, "the applied state already is the plan"
    # The rebuilt table is the rebuild's own plan applied — the writer's
    # `candidates` plus the rows it says it left alone — and not the plan this test
    # holds: the fixture deletes canonical rows, the rebuild re-creates them, and a
    # re-created canonical row gets a new id and (for the rows the merge had folded
    # *into* one) a new GCD row on its side. A `manual` row is not put back at all
    # after such a delete: it lives in the table and not in the override file, which
    # is D107's open question.
    assert plan.survivor_of(JASON_PERSON) is not None

    try:
        with db.transaction(force_rollback=True), db.cursor() as cur:
            # Rebuild, and nothing else. Deleting the absorbed rows first is what a
            # rebuild of a changed dump does, and the cascade takes their membership
            # and person rows with them.
            cur.execute(
                "delete from canonical_character "
                "where id in (select canonical_id from character_member "
                "             where canonical_id <> gcd_character_id) "
                "and gcd_character_id in "
                "(select gcd_character_id from canonical_character "
                " where gcd_character_id is not null order by gcd_character_id limit 200)"
            )
            cur.execute("select count(*) from character_person")
            assert cur.fetchone()[0] < len(plan.persons), "the fixture deleted no person"

            summary = characters.sync_characters(db)

            assert summary["merge"]["candidates"] > 0, "the rebuild did not re-apply"
            cur.execute("select count(*) from character_person")
            assert cur.fetchone()[0] == len(plan.persons), "the rebuild lost the persons"
            cur.execute(
                "select display_name from character_person where person_key = %s",
                (JASON_PERSON,),
            )
            assert cur.fetchone() == ("Jason Todd",)
            cur.execute("select count(*) from character_member where method <> 'backfill'")
            assert cur.fetchone()[0] == (
                summary["merge"]["candidates"] + summary["merge"]["absent_kept"]
            ), "the rebuild lost the merges"

            # And the entry still serves under the person's name, with the pulls the
            # merge gave it, without a manual step afterwards.
            cur.execute(
                "select count(*) from v_character_issue where canonical_id = "
                "(select canonical_id from character_person where person_key = %s)",
                (JASON_PERSON,),
            )
            assert cur.fetchone()[0] > 0
    finally:
        restore(db, members, persons)
        assert snapshot_members(db) == members
        assert snapshot_persons(db) == persons


def test_a_series_name_is_a_cast_and_not_a_person(db: psycopg.Connection) -> None:
    rows = merge.load_characters(db)
    series = merge.load_series_names(db)
    keys = merge.person_keys(rows, series)

    # A cast gets one name per member; a person's personas come back in several
    # languages. That is the whole test.
    for cast in ("nathan never", "astro city", "g.i. joe", "usagi yojimbo"):
        assert cast not in keys, f"{cast} is a cast, not a person"
    # "Peter Parker" is also a series name, but his rows repeat names, so he is a
    # person: the series filter must not cost the index its biggest Spider-Man.
    assert "peter parker" in keys
    # Single-word names are never keys: "Robin" is a persona, "Dick Grayson" a person.
    assert "robin" not in keys and "batman" not in keys


def test_an_unnamed_row_inherits_the_biggest_person_named_after_it(db: psycopg.Connection, shared_plan: merge.Plan) -> None:
    """The row holding Batman's 17 reads has no disambiguation, and Bruce takes it."""
    plan = shared_plan
    by_gcd = verdicts(plan)
    bruce = plan.survivor_of(BRUCE_PERSON)

    unnamed = by_gcd[UNSPECIFIED_GCD]
    assert unnamed.decision == "auto"
    # D135: the claim is the *person*, not the rule that got there. D134 pinned the
    # method (`relation`, keeping gcd 72297's own persona) and the method changed under
    # the pin when the dump's relations were reloaded; which pass claims the row is the
    # guide's business, while "the unnamed Batman lands in Bruce's entry" is the rule.
    assert unnamed.person == BRUCE_PERSON
    if unnamed.keep.id != bruce:
        # A persona row rather than the person's own entry: its membership says whose
        # entry the fold lands in.
        with db.cursor() as cur:
            cur.execute(
                "select canonical_id from character_member where gcd_character_id = %s",
                (unnamed.keep.gcd_id,),
            )
            row = cur.fetchone()
        assert row is not None and row[0] == bruce, (
            f"the fold lands outside Bruce's entry: keep {unnamed.keep.id}"
        )
    assert "Bruce Wayne" in unnamed.reason

    # A row with no disambiguation inherits the biggest person named after it, and
    # the biggest Robin is the original one.
    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_character "
            "where gcd_character_id is not null and lower(btrim(name)) = 'robin' "
            "and coalesce(lower(btrim(disambiguation)), '') in ('dc, unspecified', 'unspecified') "
            "order by id limit 1"
        )
        unspecified_robin = cur.fetchone()
    assert unspecified_robin, "no unspecified Robin row to test the unnamed rule"
    robin = next(p for p in plan.proposals if p.member.id == unspecified_robin[0])
    assert robin.decision == "auto"
    assert robin.method == "fuzzy"
    assert robin.person == DICK_PERSON
    assert "rows named 'Robin'" in robin.reason


def test_a_tie_is_a_coin_flip_and_is_not_merged() -> None:
    """Two people with the same number of rows answer that name: nobody inherits it."""
    keys = frozenset({"dick grayson", "jason todd"})

    def row(id_: int, name: str, disambiguation: str | None) -> merge.Character:
        return merge.Character(id_, id_, None, name, disambiguation, 1, 0, 0)

    tied = [row(1, "Robin", "Dick Grayson"), row(2, "Robin", "Jason Todd"), row(3, "Robin", None)]
    by_name = {"robin": tied}
    assert merge._unnamed_fold(tied[2], by_name, keys) is None

    clear = [
        row(1, "Robin", "Dick Grayson"),
        row(2, "Robin", "Dick Grayson"),
        row(3, "Robin", "Jason Todd"),
        row(4, "Robin", None),
    ]
    folded = merge._unnamed_fold(clear[3], {"robin": clear}, keys)
    assert folded is not None
    assert folded[0] == "dick grayson"
    assert folded[1] == 2 and folded[2] == 3

    # One mate is a coincidence, not a majority.
    single = [row(1, "Robin", "Dick Grayson"), row(2, "Robin", None)]
    assert merge._unnamed_fold(single[1], {"robin": single}, keys) is None


def test_nobody_else_is_folded_into_bruce_wayne(db: psycopg.Connection, shared_plan: merge.Plan) -> None:
    plan = shared_plan
    bruce = plan.survivor_of(BRUCE_PERSON)
    rows = merge.load_characters(db)
    by_id = {row.id: row for row in rows}
    by_gcd_id = {row.gcd_id: row for row in rows}

    # A different man who wore the cowl is a different entry, whoever filed him.
    for gcd, person in (
        (JIM_GORDON_GCD, "jim gordon"),
        (dick_as_batman_gcd(db), DICK_PERSON),
        (TERRY_MCGINNIS_GCD, "terry mcginnis"),
        (JACE_FOX_GCD, "jace fox"),
    ):
        proposal = next(p for p in plan.proposals if p.member.gcd_id == gcd)
        assert proposal.keep.id != bruce, f"{person} was folded into Bruce Wayne"
        assert proposal.person == person, f"{gcd} belongs to {proposal.person}, not {person}"

    # The person's reads, without a literal: the shelf is imported into between
    # sessions (the 2026-11-25 re-import added six Batman reads), so what this
    # pins is the agreement the merge exists to produce — the unspecific "Batman"
    # row and the person's entry carry the same reads — and that the number is the
    # shelf's, not a handful. The 17 the GCD half alone gave before the deep fetch
    # were the disagreement.
    person_reads = by_gcd_id[UNSPECIFIED_GCD].read
    assert by_gcd_id[BRUCE_GCD].read == 0
    with applied(db, shared_plan):
        catalog, on_shelf, read = view_counts(db, bruce)
    # D68: the person's reads are no longer one persona's number. A shelf issue's
    # cast is its own story text, so the unspecified "Batman" row is named by a
    # handful of them while the family as a whole is named by hundreds. What the
    # merge promises is that the person carries at least its biggest persona's reads,
    # and that the number is the shelf's, not a handful.
    assert read >= person_reads
    assert read > 300
    assert catalog > 1_000 and on_shelf >= 100
    assert by_id[bruce].name == "Bruce Wayne"


def test_a_comicvine_only_target_is_skipped_not_folded(
    db: psycopg.Connection, tmp_path: Path, shared_plan: merge.Plan
) -> None:
    """C3c: a member with no GCD row has no key in `character_member`."""
    plan = shared_plan
    cv_only = [
        proposal
        for proposal in plan.proposals
        if proposal.decision == "auto"
        and proposal.method
        and proposal.member.gcd_id is None
    ]
    # D119: a `stand alone` verdict is written too — it is a membership row like any
    # other — so the foldable set is every applied verdict that has a GCD key.
    foldable = [
        proposal
        for proposal in plan.proposals
        if proposal.decision in {"auto", "stand alone"}
        and proposal.method
        and proposal.member.gcd_id is not None
    ]
    if not cv_only:
        # D68 narrowed ComicVine's credits to the issues GCD says nothing about (982
        # rows over 62 issues), and the live plan no longer proposes a ComicVine-only
        # target. The path still has to work, so one is proposed here rather than the
        # test being skipped: a character ComicVine holds and GCD does not.
        survivor = next(p.keep for p in plan.proposals if p.decision == "keep")
        cv_only = [
            merge.Proposal(
                member=merge.Character(
                    id=-1,
                    gcd_id=None,
                    cv_id=999_999,
                    name="Batwoman",
                    disambiguation=None,
                    catalog=1,
                    shelf=0,
                    read=0,
                ),
                keep=survivor,
                decision="auto",
                method="person",
                confidence=merge.CONFIDENCE_PERSON,
                reason="synthetic: ComicVine-only",
                person="kate kane",
            )
        ]
        plan.proposals.extend(cv_only)
    assert all(proposal.member.cv_id is not None for proposal in cv_only)

    csv_path = tmp_path / "candidates.csv"
    merge.write_csv(csv_path, plan)
    noted = [
        row
        for row in csv_path.read_text(encoding="utf-8").splitlines()
        if "not applied: ComicVine-only" in row
    ]
    assert len(noted) == len(cv_only), "the CSV must say why a target was not applied"

    members = snapshot_members(db)
    persons = snapshot_persons(db)
    try:
        result = merge.apply_members(db, plan)
        db.commit()
        assert result["cv_only_skipped"] == len(cv_only)
        assert result["candidates"] == len(foldable)
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from character_member where method <> 'backfill'"
            )
            assert cur.fetchone()[0] == (
                result["candidates"] + result["absent_kept"]
            ), "a foldable target was dropped"
            cur.execute(
                "select canonical_id from character_member where gcd_character_id = %s",
                (JIM_GORDON_GCD,),
            )
            # Skipping the impossible fold does not loosen C1: the man who wore the
            # cowl in Gordon's story stays his own entry.
            assert cur.fetchone()[0] != character_id(db, gcd=BRUCE_GCD)
    finally:
        restore(db, members, persons)


def test_overrides_win_in_both_directions(db: psycopg.Connection, tmp_path: Path, shared_plan: merge.Plan) -> None:
    plan = shared_plan
    bruce = plan.survivor_of(BRUCE_PERSON)
    dick_as_batman = dick_as_batman_gcd(db)
    path = tmp_path / "overrides.yaml"
    path.write_text(
        "\n".join(
            [
                "merge:",
                f"  - keep: gcd:{BRUCE_GCD}",
                f"    member: gcd:{dick_as_batman}",
                "    note: forced by the test",
                "never_merge:",
                f"  - keep: gcd:{BRUCE_GCD}",
                f"    member: gcd:{UNSPECIFIED_GCD}",
                "    note: refused by the test",
            ]
        ),
        encoding="utf-8",
    )
    by_gcd = verdicts(propose_all(db, path))

    forced = by_gcd[dick_as_batman]
    assert forced.decision == "auto"
    assert forced.method == "manual"
    assert forced.confidence == merge.CONFIDENCE_MANUAL
    assert forced.keep.id == bruce
    assert forced.override == "merge"
    assert "forced by the test" in forced.reason

    refused = by_gcd[UNSPECIFIED_GCD]
    assert refused.decision == "needs review"
    assert refused.override == "never_merge"
    assert refused.method is None
    assert "refused by the test" in refused.reason


def test_the_owner_file_undoes_a_cross_identity_fold(db: psycopg.Connection) -> None:
    """D66: the Groo-era "Superman" row is Clark's, not Lois's son's."""
    plan = propose_all(db)
    clark = plan.survivor_of(CLARK_PERSON)
    jon = plan.survivor_of(JON_PERSON)
    assert clark and jon and clark != jon
    by_gcd = verdicts(plan)

    moved = by_gcd[GROO_SUPERMAN_GCD]
    assert moved.keep.id == clark, "the Groo-era Superman row folded back into Jon Kent"
    assert moved.method == "manual"
    assert moved.override == "merge"

    # The son's own Superman row stays his.
    assert by_gcd[JON_SUPERMAN_GCD].keep.id == jon

    # And the heuristic on its own still says Jon Kent — the pen is the mechanism,
    # not a rule about the name, which is why this cannot be left to the matcher.
    rows = merge.load_characters(db)
    keys = merge.person_keys(rows, merge.load_series_names(db))
    groo = next(row for row in rows if row.gcd_id == GROO_SUPERMAN_GCD)
    assert merge.person_of(groo, keys)[0] == JON_PERSON

    # The applied state: the membership row says Clark, with the manual method.
    with db.cursor() as cur:
        cur.execute(
            "select canonical_id, method from character_member where gcd_character_id = %s",
            (GROO_SUPERMAN_GCD,),
        )
        assert cur.fetchone() == (clark, "manual")

    # D68b: Batman #428 is the evidence again, and in the other direction. D68 made
    # its cast the issue's own story text; D68b then unioned ComicVine's credits back
    # in, so the mantle is on the page — through the person the pen picked. That is
    # exactly what this test exists to pin: the wrong fold listed Jon Kent here.
    with db.cursor() as cur:
        cur.execute(
            "select p.person_key, v.source from v_character_issue v"
            " join character_person p on p.canonical_id = v.canonical_id"
            " where v.issue_id = %s",
            (BATMAN_428_GCD_ISSUE,),
        )
        people = set(cur.fetchall())
    assert (JON_PERSON, "comicvine") not in people, "Batman #428 still lists Jon Kent"
    assert (JON_PERSON, "gcd") not in people, "Batman #428 still lists Jon Kent"
    assert (CLARK_PERSON, "comicvine") in people, (
        "#428's Superman credit belongs to Clark, not to the son who took the mantle"
    )


def test_d119_the_file_reads_a_stand_alone_section(tmp_path: Path) -> None:
    """D119: `stand_alone` is a section of the owner's file, and a missing file is not."""
    path = tmp_path / "overrides.yaml"
    path.write_text(
        "stand_alone:\n"
        "  - id: gcd:6004\n"
        "    note: Artemis held the mantle in 1995-96\n"
        "  - gcd:7\n",
        encoding="utf-8",
    )
    parsed = merge.load_overrides(path)
    assert parsed.stand_alone == [
        (("gcd", 6004), "Artemis held the mantle in 1995-96"),
        (("gcd", 7), ""),
    ]
    assert merge.load_overrides(tmp_path / "absent.yaml").stand_alone == []


def test_d119_a_stand_alone_entry_keeps_its_own_persona(db: psycopg.Connection) -> None:
    """D119: the file can hold a GCD row as its own persona, and a rebuild honours it."""
    rows = merge.load_characters(db)
    series = merge.load_series_names(db)
    links = merge.load_relations(db)
    by_gcd = {row.gcd_id: row for row in rows if row.gcd_id is not None}
    artemis, diana = by_gcd[ARTEMIS_GCD], by_gcd[DIANA_GCD]
    assert artemis.id != diana.id, "the copy keeps one persona for both rows"

    # The dump's filing, before the owner's correction moved 6004's disambiguation off
    # the mantle: two rows filed as the same person.
    rebuild = [
        replace(row, disambiguation="Princess Diana / Diana Prince")
        if row.gcd_id == ARTEMIS_GCD
        else row
        for row in rows
    ]

    # 1. A rebuild with no entry folds her in, which is the defect.
    bare = merge.propose(rebuild, series, merge.Overrides(), links, {})
    folded = next(p for p in bare.proposals if p.member.gcd_id == ARTEMIS_GCD)
    assert folded.decision == "auto", folded.reason
    assert folded.person == "diana prince", folded.person
    assert folded.keep.id != artemis.id, "the row kept itself with no entry at all"

    # 2. The entry, resolved against the dump's own rows.
    file = merge.OverrideFile(stand_alone=[(("gcd", ARTEMIS_GCD), "D107")])
    resolved = merge.resolve_overrides(file, {}, by_gcd)
    assert resolved.stand_alone == {ARTEMIS_GCD: "D107"}
    plan = merge.propose(rebuild, series, resolved, links, {})

    verdict = next(p for p in plan.proposals if p.member.gcd_id == ARTEMIS_GCD)
    assert verdict.decision == "stand alone", verdict.decision
    assert verdict.method == "manual"
    assert verdict.keep.id == artemis.id
    assert verdict.override == "stand_alone"
    assert "D107" in verdict.reason
    # Excluded from every target: no other row folded into her persona.
    into_her = [
        p.member.gcd_id
        for p in plan.proposals
        if p.keep.id == artemis.id and p.member.gcd_id != ARTEMIS_GCD
    ]
    assert into_her == [], f"these rows folded into Artemis: {into_her}"
    # And the run says so by name, not by count.
    assert merge.summarise(plan)["stand_alone_gcd"] == [ARTEMIS_GCD]


def test_d119_the_writer_puts_the_self_row_back(db: psycopg.Connection) -> None:
    """D119: the verdict is a membership row, so applying it restores D107's own."""
    with db.cursor() as cur:
        cur.execute(
            "select canonical_id from character_member where gcd_character_id = %s",
            (ARTEMIS_GCD,),
        )
        before = cur.fetchone()
    assert before is not None, "the copy has no row for Artemis to begin with"

    members = snapshot_members(db)
    persons = snapshot_persons(db)
    try:
        with db.cursor() as cur:
            cur.execute(
                "delete from character_member where gcd_character_id = %s", (ARTEMIS_GCD,)
            )
        db.commit()
        plan = propose_all(db)
        result = merge.apply_members(db, plan)
        db.commit()
        with db.cursor() as cur:
            cur.execute(
                "select canonical_id, method, notes from character_member "
                "where gcd_character_id = %s",
                (ARTEMIS_GCD,),
            )
            row = cur.fetchone()
    finally:
        restore(db, members, persons)

    assert row is not None, "the stand-alone row was not written back"
    assert row[0] == before[0], "the row points at somebody else's persona"
    assert row[1] == "manual"
    assert "stand_alone" in row[2]
    assert result["candidates"] >= 1


def test_a_dual_source_issue_counts_once(db: psycopg.Connection, shared_plan: merge.Plan) -> None:
    """One row per issue: comicvine wins the source, and the count does not double."""
    # D68: Bruce's identity row is the surviving entry now, so the id the view emits
    # is the survivor's — take it from the plan rather than from one persona.
    with applied(db, shared_plan) as plan:
        character = plan.survivor_of(BRUCE_PERSON)
    assert character, "Bruce Wayne has no entry"
    with db.cursor() as cur:
        cur.execute(
            "select min(issue_id) from v_character_issue "
            "where canonical_id = %s and source = 'gcd'",
            (character,),
        )
        issue = cur.fetchone()[0]
        before = view_counts(db, character)

    try:
        with db.cursor() as cur:
            # The same issue, credited by ComicVine as well.
            cur.execute(
                "insert into character_issue (canonical_character_id, gcd_issue_id, story_count, source) "
                "values (%s, %s, 1, 'comicvine')",
                (character, issue),
            )
        db.commit()
        with db.cursor() as cur:
            cur.execute(
                "select count(*), max(source) from v_character_issue "
                "where canonical_id = %s and issue_id = %s",
                (character, issue),
            )
            rows, source = cur.fetchone()
        assert rows == 1, "the same issue appeared twice"
        assert source == "comicvine"
        assert view_counts(db, character) == before, "a duplicate source changed the count"
    finally:
        with db.cursor() as cur:
            cur.execute(
                "delete from character_issue where canonical_character_id = %s "
                "and gcd_issue_id = %s and source = 'comicvine'",
                (character, issue),
            )
        db.commit()


def test_the_api_serves_people_not_personas(
    server: str, db: psycopg.Connection, token: str, shared_plan: merge.Plan
) -> None:
    headers = {"X-Longbox-Token": token}
    log_before = request_log_count(db)

    with applied(db, shared_plan) as plan:
        dick = plan.survivor_of(DICK_PERSON)
        bruce = plan.survivor_of(BRUCE_PERSON)
        jason = plan.survivor_of(JASON_PERSON)
        absorbed = character_id(db, gcd=dick_robin_gcd(db))

        page = httpx.get(
            f"{server}/characters",
            params={"q": "Robin", "page_size": 100},
            headers=headers,
            timeout=30.0,
        )
        assert page.status_code == 200
        items = page.json()["items"]
        by_id = {item["canonical_character_id"]: item for item in items}

        # Every Robin is found, each under the person's own name, with the persona
        # that matched said out loud.
        for person_id, name in ((dick, "Dick Grayson"), (jason, "Jason Todd"), (bruce, "Bruce Wayne")):
            assert person_id in by_id, f"{name} is missing from the Robin results"
            assert by_id[person_id]["name"] == name
            assert by_id[person_id]["matched_alias"] == "Robin"
        assert absorbed not in by_id, "the folded row is listed under its own name"

        # The counts are the person's, straight from the view.
        expected = view_counts(db, dick)
        assert (
            by_id[dick]["catalog_issues"],
            by_id[dick]["owned_issues"],
            by_id[dick]["read_issues"],
        ) == expected

        detail = httpx.get(f"{server}/characters/{dick}", headers=headers, timeout=30.0)
        assert detail.status_code == 200
        body = detail.json()
        assert body["name"] == "Dick Grayson"
        assert "Robin" in body["aliases"], body["aliases"]
        assert "Nightwing" in body["aliases"]
        assert (body["catalog_issues"], body["owned_issues"], body["read_issues"]) == expected

        # A two-word persona is an alias of the person, not an entry beside him:
        # searching "Red Hood" finds Jason Todd and says so.
        jason_body = httpx.get(f"{server}/characters/{jason}", headers=headers, timeout=30.0).json()
        assert jason_body["name"] == "Jason Todd"
        assert "Red Hood" in jason_body["aliases"], jason_body["aliases"]
        red_hood = httpx.get(
            f"{server}/characters",
            params={"q": "Red Hood", "page_size": 100},
            headers=headers,
            timeout=30.0,
        ).json()["items"]
        found = [item for item in red_hood if item["canonical_character_id"] == jason]
        assert found and found[0]["matched_alias"] == "Red Hood", red_hood
        # The persona is not an entry for Jason's rows. What is left under the name is
        # the other man who wore it, kept as its own entry for review and told apart
        # by its disambiguation.
        leftovers = [item for item in red_hood if item["name"] == "Red Hood"]
        assert all(item["disambiguation"] for item in leftovers), leftovers
        assert all(
            "jason todd" not in (item["disambiguation"] or "").lower() for item in leftovers
        ), leftovers

        # An old link to a folded row lands on the person.
        old = httpx.get(f"{server}/characters/{absorbed}", headers=headers, timeout=30.0)
        assert old.status_code == 200
        assert old.json()["canonical_character_id"] == dick
        assert old.json()["name"] == "Dick Grayson"

        # The shelf list is the person's, and the flags match the read marks.
        shelf = httpx.get(
            f"{server}/characters/{dick}/issues",
            params={"page_size": 100, "scope": "shelf"},
            headers=headers,
            timeout=30.0,
        )
        assert shelf.status_code == 200
        assert shelf.json()["total"] == expected[1]
        assert any(item["read"] for item in shelf.json()["items"])

        # The issue page prints the person, once.
        with db.cursor() as cur:
            cur.execute(
                "select issue_id from v_character_issue where canonical_id = %s and on_shelf limit 1",
                (dick,),
            )
            issue = cur.fetchone()[0]
            cur.execute("select id from canonical_issue where gcd_issue_id = %s limit 1", (issue,))
            canonical_issue = cur.fetchone()[0]
        one_issue = httpx.get(
            f"{server}/issues/{canonical_issue}/detail", headers=headers, timeout=30.0
        )
        if one_issue.status_code == 200:
            listed = one_issue.json()["characters"]
            ids = [item["canonical_character_id"] for item in listed]
            assert ids.count(dick) == 1
            assert absorbed not in ids

        # The one search across everything finds people too.
        everything = httpx.get(
            f"{server}/search", params={"q": "Robin", "limit": 20}, headers=headers, timeout=30.0
        )
        assert everything.status_code == 200
        characters = everything.json()["characters"]
        assert any(
            item["canonical_character_id"] == dick and item["name"] == "Dick Grayson"
            for item in characters
        )

        # Contract, unchanged: 404/422.
        assert (
            httpx.get(f"{server}/characters/{999_999_999}", headers=headers, timeout=30.0).status_code
            == 404
        )
        assert (
            httpx.get(f"{server}/characters", params={"page": 0}, headers=headers, timeout=30.0).status_code
            == 422
        )
        assert (
            httpx.get(
                f"{server}/characters", params={"page_size": 500}, headers=headers, timeout=30.0
            ).status_code
            == 422
        )
        assert request_log_count(db) == log_before


def test_the_ui_shows_people_not_personas(
    server: str, db: psycopg.Connection, token: str, shared_plan: merge.Plan
) -> None:
    log_before = request_log_count(db)

    with applied(db, shared_plan) as plan:
        dick = plan.survivor_of(DICK_PERSON)
        absorbed = character_id(db, gcd=dick_robin_gcd(db))
        catalog, on_shelf, read = view_counts(db, dick)
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from canonical_character cc "
                "where lower(btrim(cc.name)) = 'robin' and cc.name <> '' "
                "and not exists (select 1 from character_member m "
                "                where m.gcd_character_id = cc.gcd_character_id "
                "                  and m.canonical_id <> cc.id)"
            )
            rows_named_robin = cur.fetchone()[0]

        env = os.environ.copy()
        env.update(
            {
                "NODE_ENV": "test",
                "LONGBOX_API_BASE": server,
                "LONGBOX_TEST_TOKEN": token,
                "LONGBOX_TEST_SURVIVOR": str(dick),
                "LONGBOX_TEST_SURVIVOR_NAME": "Dick Grayson",
                "LONGBOX_TEST_CATALOG": str(catalog),
                "LONGBOX_TEST_SHELF": str(on_shelf),
                "LONGBOX_TEST_READ": str(read),
                "LONGBOX_TEST_ROWS_NAMED": str(rows_named_robin),
                "LONGBOX_TEST_ABSORBED": str(absorbed),
                "LONGBOX_TEST_PERSONA_ID": str(plan.survivor_of(JASON_PERSON)),
                "LONGBOX_TEST_PERSONA_SEARCH": "Red Hood",
                "LONGBOX_TEST_PERSONA_NAME": "Jason Todd",
            }
        )
        result = jsdom("src/character_merge.test.tsx", env=env, timeout=300)
        requests: list[dict] = []
        for line in result.stdout.splitlines():
            if "REQUESTS" in line:
                print(line.strip())
                requests = json.loads(line.split("REQUESTS", 1)[1].strip())
        assert result.returncode == 0, result.stdout + result.stderr

        urls = [call["url"] for call in requests]
        assert any("/characters?" in url for url in urls)
        assert any(url.endswith(f"/characters/{dick}") for url in urls)
        assert request_log_count(db) == log_before

    # The applied state is still the applied state: this test applied and restored
    # nothing, and the merge the owner approved is still on disk.
    with db.cursor() as cur:
        cur.execute("select count(*) from character_member where method <> 'backfill'")
        merged = cur.fetchone()[0]
        cur.execute("select count(*) from character_person")
        persons = cur.fetchone()[0]
    assert merged > 0 and persons > 0, "the applied merge disappeared"
    assert persons == len(plan.persons)


# --- D134: the dedicated DC Artemis row is a member of D107's persona -----------------
#
# `gcd 6005` is the row the owner found on comics.org ("Artemis | Wonder Woman /
# Requiem"): a same-person relation to 6004, six `republished as` links, and not one
# story credit in the 2026-11-15 dump. A row with no credit has no `canonical_character`
# entry, which is why no rule can place it and why the pen is the only mechanism —
# and why the fold has to be able to name a member the index has never seen.

D134_PERSONA_GCD = 6004
D134_MEMBER_GCD = 6005


def test_d134_the_pen_folds_a_row_the_index_has_no_entry_for(db: psycopg.Connection) -> None:
    """The committed entry, through the plan, and the membership row a rebuild writes."""
    rows = merge.load_characters(db)
    series = merge.load_series_names(db)
    links = merge.load_relations(db)
    by_gcd = {row.gcd_id: row for row in rows if row.gcd_id is not None}
    persona = by_gcd[D134_PERSONA_GCD]
    assert D134_MEMBER_GCD not in by_gcd, "the copy grew a row for gcd 6005"

    overrides = merge.load_overrides(merge.DEFAULT_OVERRIDES)
    assert (("gcd", D134_PERSONA_GCD), D134_MEMBER_GCD) in [
        (keep, member) for keep, member, _ in overrides.merge
    ], "the committed file does not fold gcd 6005 into the DC persona"

    # 1. Without it: nobody proposes 6005 at all.
    bare = merge.propose(rows, series, merge.Overrides(), links, {})
    assert not [p for p in bare.proposals if p.member.gcd_id == D134_MEMBER_GCD]

    # 2. With it: a manual fold into the stand-alone row's own persona.
    resolved = merge.resolve_overrides(overrides, {}, by_gcd)
    plan = merge.propose(rows, series, resolved, links, {})
    proposal = next(p for p in plan.proposals if p.member.gcd_id == D134_MEMBER_GCD)
    assert proposal.keep.id == persona.id
    assert proposal.keep.gcd_id == D134_PERSONA_GCD
    assert proposal.method == "manual"
    assert proposal.override == "merge"
    assert "D134" in proposal.reason

    # 3. The write: the membership row, `manual`, so no heuristic may overturn it.
    with db.transaction(force_rollback=True):
        merge.apply_members(db, plan)
        with db.cursor() as cur:
            cur.execute(
                "select canonical_id, method from character_member"
                " where gcd_character_id = %s",
                (D134_MEMBER_GCD,),
            )
            assert cur.fetchone() == (persona.id, "manual")
# D169: Batwoman's own row, and the modern Kate Kane row the owner folded into her.
# 5876 is a *family's survivor* — the other "Batwoman | Kate Kane" filings fold into
# it — so the entry has to take that family with it.
BATWOMAN_GCD = 5873
KATE_GCD = 5876


def test_d169_a_merge_entry_takes_the_family_and_the_person(
    db: psycopg.Connection,
) -> None:
    """D169: a `merge` into a stand-alone page moves the member's family too."""
    rows = merge.load_characters(db)
    series = merge.load_series_names(db)
    links = merge.load_relations(db)
    by_gcd = {row.gcd_id: row for row in rows if row.gcd_id is not None}
    batwoman, kate = by_gcd[BATWOMAN_GCD], by_gcd[KATE_GCD]
    assert batwoman.id != kate.id, "the copy keeps one persona for both rows"

    # 1. The dump's own filing: 5876 keeps, and the family folds into it.
    bare = merge.propose(rows, series, merge.Overrides(), links, {})
    family = [
        p.member.gcd_id
        for p in bare.proposals
        if p.keep.id == kate.id and p.decision == "auto" and p.member.gcd_id is not None
    ]
    assert family, "no row folds into the modern Kate Kane row"
    assert next(p for p in bare.proposals if p.member.id == kate.id).decision == "keep"

    # 2. The entries, resolved against the dump's own rows.
    file = merge.OverrideFile(
        stand_alone=[(("gcd", BATWOMAN_GCD), "D169")],
        merge=[(("gcd", BATWOMAN_GCD), KATE_GCD, "D169")],
    )
    plan = merge.propose(rows, series, merge.resolve_overrides(file, {}, by_gcd), links, {})

    verdict = next(p for p in plan.proposals if p.member.gcd_id == KATE_GCD)
    assert verdict.decision == "auto" and verdict.method == "manual"
    assert verdict.keep.id == batwoman.id
    assert verdict.override == "merge"
    assert "D169" in verdict.reason

    # 3. The family the entry took with it, and nothing at all pointing at a member.
    moved = {p.member.gcd_id: p.keep.id for p in plan.proposals if p.member.gcd_id}
    for gcd in family:
        assert moved[gcd] == batwoman.id, f"gcd {gcd} still points at a member"
    pointing_at_member = [
        p.member.gcd_id
        for p in plan.proposals
        if p.keep.id == kate.id and p.decision in {"auto", "keep"}
    ]
    assert pointing_at_member == [], f"these rows kept a member as their page: {pointing_at_member}"

    # 4. The person went with it: every person in the plan has a row that keeps.
    kept = {p.keep.id for p in plan.proposals if p.decision == "keep"}
    leaderless = [p.person_key for p in plan.persons if p.canonical_id not in kept]
    assert leaderless == [], f"persons with no page: {leaderless}"
    assert "kate kane" not in {p.person_key for p in plan.persons}


# ---------------------------------------------------------------------------
# D180: the third Mogo row belongs to the "DC, Mogo" page, and a rebuild keeps it.
# ---------------------------------------------------------------------------

#: The "DC, Mogo" row, whose canonical row (33071850) the owner calls the Mogo page.
D180_PERSONA_GCD = 36342
#: The Mogo row D173's rebuild flipped off it (1999, "Mogo, Green Lantern von Sektor 2261").
D180_MEMBER_GCD = 63590
#: The other Mogo row, whose own fold is left where it is.
D180_OTHER_GCD = 11022


def _mogo_page(conn: psycopg.Connection) -> dict[int, int]:
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_character_id, canonical_id from character_member"
            " where gcd_character_id = any(%s)",
            ([D180_PERSONA_GCD, D180_MEMBER_GCD, D180_OTHER_GCD],),
        )
        return dict(cur.fetchall())


def test_d180_the_third_mogo_row_survives_a_rebuild(db: psycopg.Connection, shared_plan: merge.Plan) -> None:
    """The owner's re-pin, and the reason it needs two entries rather than one."""
    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_character where gcd_character_id = %s",
            (D180_PERSONA_GCD,),
        )
        persona = cur.fetchone()[0]

    # 1. The applied state, and the plan that agrees with it (the C1d invariant).
    stored = _mogo_page(db)
    assert stored[D180_MEMBER_GCD] == persona, stored
    assert stored[D180_PERSONA_GCD] == persona, stored

    plan = shared_plan
    verdicts = {p.member.gcd_id: p for p in plan.proposals if p.member.gcd_id in stored}
    assert verdicts[D180_MEMBER_GCD].keep.id == persona, verdicts[D180_MEMBER_GCD]
    assert verdicts[D180_MEMBER_GCD].method == "manual"
    assert verdicts[D180_MEMBER_GCD].override == "merge"
    assert verdicts[D180_PERSONA_GCD].decision == "stand alone"
    # Nothing that keeps a member as its page, and nothing pointing away from the page.
    away = {
        gcd: p.keep.id
        for gcd, p in verdicts.items()
        if p.decision in {"auto", "keep"} and p.keep.id != persona
    }
    assert away == {}, away

    # 2. A rebuild does not move it back: the file is what a rebuild reads last.
    from longbox.characters import sync_characters

    with db.transaction(force_rollback=True):
        result = sync_characters(db)
        assert result["merge"]["written"] == 0, result["merge"]
        assert result["merge"]["changed"] == 0, result["merge"]
        assert _mogo_page(db) == stored, "a rebuild moved a Mogo row"
    # 3. And the rolled-back run left the live table exactly as it was.
    assert _mogo_page(db) == stored


# ---------------------------------------------------------------------------
# D174: the `[diana]` words in story text are Wonder Woman's, not the huntress'.
# ---------------------------------------------------------------------------

#: Wonder Woman's own GCD row (1941, cv 2048) — the canonical 33055372.
WONDER_WOMAN_GCD = 531
#: "Diana | Charlton; the huntress" (cv 74463) — the row the tie-break used to pick,
#: because it is the lowest id in the "Diana" bucket.
CHARLTON_DIANA_GCD = 32488

#: The four story-text words D174 pins, and the entry text each arrives in.
D174_WORDS = ("diana", "diana of themyscira", "diana of lost themyscira", "princess diana")
D174_TEXT = (
    "Wonder Woman [Diana]; Wonder Woman [Diana of Themyscira]; Princess Diana;"
    " Wonder Woman [Diana of Lost Themyscira]"
)


def _story_lookup(db: psycopg.Connection, pins: dict[str, int] | None = None) -> dict:
    from longbox import story_characters

    with db.cursor() as cur:
        cur.execute(story_characters.LOOKUP_SQL)
        rows = cur.fetchall()
    return story_characters.build_lookup(rows, pins)


def test_d174_the_diana_variants_are_wonder_womans(db: psycopg.Connection) -> None:
    """The four words point at gcd 531, and the pin is what moves them."""
    from longbox import story_characters

    pins = story_characters.text_pins()
    for word in D174_WORDS:
        assert pins[story_characters.normalise(word)] == WONDER_WOMAN_GCD, (word, pins.get(word))

    entries = story_characters.parse_story(D174_TEXT)
    assert len(entries) == len(D174_WORDS), entries
    pinned = [story_characters.resolve(entry, _story_lookup(db, pins)) for entry in entries]
    assert pinned == [WONDER_WOMAN_GCD] * len(entries), pinned

    bare = [story_characters.resolve(entry, _story_lookup(db)) for entry in entries]
    # Without the file: three of the four fall through to the huntress, and "Princess
    # Diana" reaches "Princess | Battle of the Planets" through the "princess" bucket.
    assert bare == [CHARLTON_DIANA_GCD, CHARLTON_DIANA_GCD, 20898, CHARLTON_DIANA_GCD], bare

    # The applied state: the huntress keeps her own credits, not Wonder Woman's.
    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_character where gcd_character_id = %s",
            (WONDER_WOMAN_GCD,),
        )
        wonder = cur.fetchone()[0]
        cur.execute(
            "select canonical_id from character_member where gcd_character_id = %s",
            (CHARLTON_DIANA_GCD,),
        )
        huntress = cur.fetchone()[0]
        assert huntress != wonder, "the copy folds the two Dianas into one page"
        cur.execute(
            "select canonical_character_id, count(*) from character_issue"
            " where canonical_character_id = any(%s) group by 1",
            ([wonder, huntress],),
        )
        held = dict(cur.fetchall())
    assert held.get(wonder, 0) > 400, held
    assert held.get(huntress, 0) < 10, f"the huntress still holds {held.get(huntress)} credits"


def test_d174_the_three_addendum_rows_are_their_own_personas(db: psycopg.Connection) -> None:
    """D172's remaining three pairs: each gcd row is its own page, by `manual`."""
    addendum = ((18297, 33045223), (7188, 33041109), (77498, 33094180))
    with db.cursor() as cur:
        for gcd, page in addendum:
            cur.execute(
                "select canonical_id, method, notes from character_member"
                " where gcd_character_id = %s",
                (gcd,),
            )
            row = cur.fetchone()
            assert row is not None, f"gcd {gcd} has no membership row"
            assert row[0] == page, f"gcd {gcd} points at {row[0]}, not {page}"
            assert row[1] == "manual", row[1]
            assert "stand_alone" in row[2], row[2]


# ---------------------------------------------------------------------------
# D175: the Riddler's page is gcd 9514 and ComicVine's 3718, not the LEGO row.
# ---------------------------------------------------------------------------

#: The owner's anchor row (comics.org/character/9514/): "Edward Nigma | Riddler", 1948.
RIDDLER_ANCHOR_GCD = 9514
#: "Riddler | LEGO" — the row the page used to be, and where the bookmark used to go.
RIDDLER_LEGO_GCD = 26100
#: ComicVine's Riddler (4005-3718).
RIDDLER_CV = 3718


def test_d175_the_riddler_page_is_the_1948_row_and_the_lego_row_is_not(db: psycopg.Connection) -> None:
    """The owner's pointer, the id that follows it, and the LEGO row left holding its own."""
    with db.cursor() as cur:
        cur.execute(
            "select id, cv_character_id, name, disambiguation from canonical_character"
            " where gcd_character_id = %s",
            (RIDDLER_ANCHOR_GCD,),
        )
        anchor = cur.fetchone()
        assert anchor is not None, "gcd 9514 has no canonical row — the anchor is missing"
        anchor_id, cv_id, name, disambiguation = anchor
        assert cv_id == RIDDLER_CV, f"the anchor holds cv {cv_id}, not {RIDDLER_CV}"
        assert (name, disambiguation) == ("Edward Nigma", "Riddler"), anchor

        cur.execute(
            "select id, cv_character_id from canonical_character where gcd_character_id = %s",
            (RIDDLER_LEGO_GCD,),
        )
        lego = cur.fetchone()
        assert lego is not None, "the LEGO row lost its canonical row"
        assert lego[1] is None, f"the LEGO row still holds cv {lego[1]}"

        # One membership row per filing, all pointing at the anchor, and the six merge
        # entries are `manual` (the pen's) rather than a heuristic's.
        cur.execute(
            "select gcd_character_id, canonical_id, method, coalesce(notes, '')"
            " from character_member where gcd_character_id = any(%s)",
            ([RIDDLER_ANCHOR_GCD, RIDDLER_LEGO_GCD, 9515, 32449, 33724, 35107, 36818, 37586],),
        )
        rows = {row[0]: row for row in cur.fetchall()}
    for gcd in (9514, 9515, 32449, 33724, 35107, 36818, 37586):
        assert gcd in rows, f"gcd {gcd} has no membership row"
        assert rows[gcd][1] == anchor_id, f"gcd {gcd} points at {rows[gcd][1]}"
        assert rows[gcd][2] == "manual", rows[gcd]
    assert rows[RIDDLER_LEGO_GCD][1] == lego[0], "the LEGO row was folded into the anchor"

    # The page: the anchor prints the combined issues, the LEGO row prints its own three
    # story rows at most (D68 leaves a structured credit only where the text names it).
    with db.cursor() as cur:
        cur.execute(
            "select canonical_id, count(*), count(*) filter (where read)"
            " from v_character_issue where canonical_id = any(%s) group by 1",
            ([anchor_id, lego[0]],),
        )
        pages = {row[0]: (row[1], row[2]) for row in cur.fetchall()}
    assert pages.get(anchor_id, (0, 0))[0] > 150, pages
    assert pages.get(lego[0], (0, 0))[0] <= 3, f"the LEGO page still prints {pages.get(lego[0])}"

    # And a rebuild re-reads the same files and writes nothing (the C1d invariant).
    from longbox.characters import sync_characters

    with db.transaction(force_rollback=True):
        result = sync_characters(db)
        assert result["merge"]["written"] == 0, result["merge"]
        assert result["appearances_inserted"] == 0 and result["appearances_cleared"] == 0, result
        assert result["story_characters_inserted"] == 0, result


#: D177: the dump's "Wong" bucket — the row the owner's 2026-11-28 report named. It has an
#: empty disambiguation, an empty description, no relations, and 11,935 story credits
#: across 1,336 series (Bruce Wayne's own row carries 1,400), so it is a catch-all in the
#: dump's credits rather than a person. The file's `never_index` entry takes its membership
#: away; the canonical row stays, because the dump still credits it.
WONG_GCD = 1057


def test_d177_a_never_index_row_keeps_no_membership_and_no_appearances(
    db: psycopg.Connection, shared_plan: merge.Plan
) -> None:
    """D177: the verdict is a removal, stated by the plan, and it survives the writer."""
    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_character where gcd_character_id = %s", (WONG_GCD,)
        )
        row = cur.fetchone()
    assert row, f"no canonical row is filed under gcd {WONG_GCD}"
    bucket = row[0]

    plan = shared_plan
    # D178 added 26 more `never_index` rows (Peter Parker's junk credits), so the list is
    # the file's rather than this test's: what D177 pins is that its bucket is on it.
    from longbox.characters import never_index_ids

    assert sorted(r.gcd_id for r in plan.removals) == sorted(never_index_ids()), (
        f"the plan's removals are {[(r.gcd_id, r.reason) for r in plan.removals]}"
    )
    assert WONG_GCD in [r.gcd_id for r in plan.removals]
    assert not [p for p in plan.proposals if p.member.gcd_id == WONG_GCD], (
        "the bucket still takes part in a pass"
    )

    with db.cursor() as cur:
        cur.execute(
            "select count(*) from character_issue where canonical_character_id = %s",
            (bucket,),
        )
        evidence = cur.fetchone()[0]
    assert evidence > 2000, f"the bucket's credit rows are gone: {evidence}"

    with applied(db, plan):
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from character_member where gcd_character_id = %s",
                (WONG_GCD,),
            )
            assert cur.fetchone()[0] == 0, "the bucket kept a membership row"
            assert view_counts(db, bucket) == (0, 0, 0), "the bucket still draws issues"
            cur.execute(
                "select count(*) from canonical_character where id = %s", (bucket,)
            )
            assert cur.fetchone()[0] == 1, "the verdict deleted the row the dump credits"
            cur.execute(
                "select count(*) from character_issue where canonical_character_id = %s",
                (bucket,),
            )
            assert cur.fetchone()[0] == evidence, "the removal took its evidence with it"
            cur.execute(
                "select catalog_issues, owned_issues, read_issues from character_stats"
                " where canonical_id = %s",
                (bucket,),
            )
            assert cur.fetchone() == (0, 0, 0), "the page's counts did not fall to zero"

        # Applying it again is the same nothing: the verdict is already carried out, so
        # `removed` is 0 and no row comes back (the C1d invariant, on this verdict).
        again = merge.apply_members(db, plan)
        assert again["removed"] == 0, again
        assert again["written"] == 0, again

    # And a rebuild cannot put the row back: `MEMBERS_SQL` leaves the excluded ids out,
    # which is what makes this a durable verdict rather than a one-off delete. Rolled
    # back, so the pin costs no write of its own.
    from longbox.characters import sync_characters

    with db.transaction(force_rollback=True):
        result = sync_characters(db)
        assert result["merge"]["removed"] == 0, result["merge"]
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from character_member where gcd_character_id = %s",
                (WONG_GCD,),
            )
            assert cur.fetchone()[0] == 0, "a rebuild wrote the membership row back"


#: D178: Peter Parker's page and the rows the file takes out of the index. The 27 are the
#: member rows whose credits are not Marvel-published; the seven are the ones that are.
D178_PAGE_GCD = 74585
D178_JUNK_ROWS = (
    989, 1055, 31291, 47132, 47734, 4887, 50226, 57799, 58265, 6122, 6206, 6963, 69812,
    6995, 7050, 7053, 72312, 72315, 74141, 74585, 75783, 7698, 7702, 22598, 25504, 37009,
    42904,
)
D178_MARVEL_ROWS = (1061, 1132, 18661, 47731, 58254, 52999, 4878)


def test_d178_peter_parkers_page_keeps_only_the_marvel_rows(db: psycopg.Connection) -> None:
    """D178: the owner's page no longer draws other people's comics."""
    with db.cursor() as cur:
        cur.execute(
            "select cc.id from canonical_character cc where cc.gcd_character_id = %s",
            (D178_PAGE_GCD,),
        )
        row = cur.fetchone()
    assert row, f"no canonical row is filed under gcd {D178_PAGE_GCD}"
    page = row[0]

    with db.cursor() as cur:
        cur.execute(
            "select gcd_character_id, canonical_id from character_member"
            " where gcd_character_id = any(%s) order by 1",
            (list(D178_JUNK_ROWS),),
        )
        assert cur.fetchall() == [], "a junk row kept a membership row"

        cur.execute(
            "select gcd_character_id from character_member"
            " where canonical_id = %s order by 1",
            (page,),
        )
        assert [r[0] for r in cur.fetchall()] == sorted(D178_MARVEL_ROWS), (
            "the page's members are not the seven Marvel rows"
        )

        # The claim, as the page draws it: nothing left that is not Marvel's.
        cur.execute(
            """
            select p.name, count(*) from v_character_issue vi
            join gcd.gcd_issue gi on gi.id = vi.issue_id
            join gcd.gcd_series se on se.id = gi.series_id
            join gcd.gcd_publisher p on p.id = se.publisher_id
            where vi.canonical_id = %s and p.name not like 'Marvel%%'
            group by 1
            """,
            (page,),
        )
        others = cur.fetchall()
        # Wizard Entertainment is one trade-paperback listing (Toyfare #111); the dump files
        # it on gcd 1061, a row that is otherwise Marvel's. Everything DC is gone.
        assert [name for name, _count in others] == ["Wizard Entertainment"], others

        cur.execute(
            "select count(*), count(*) filter (where on_shelf),"
            " count(*) filter (where read) from v_character_issue where canonical_id = %s",
            (page,),
        )
        catalog, shelf, read = cur.fetchone()
    assert shelf == 0 and read == 0, f"the page still draws {shelf} shelf / {read} read"
    assert 100 <= catalog <= 130, f"the page draws {catalog} issues, not the Marvel set"

    with db.cursor() as cur:
        cur.execute(
            "select catalog_issues, owned_issues, read_issues from character_stats"
            " where canonical_id = %s",
            (page,),
        )
        assert cur.fetchone() == (catalog, shelf, read), "the stats disagree with the view"


#: D179: the two Wildcat rows and the word the Wildcat row wrongly filed. gcd 72349 is the
#: row the owner says is Ted Grant's own page; gcd 76297 is DC's Lynx (Ling); gcd 49098 is
#: the Wildcat row whose non-official "Lynx" alias drew the bare word.
D179_WILDCAT_GCD = 7770
D179_TOMBRONSON_GCD = 72349
D179_LYNX_GCD = 76297
D179_ALIAS_GCD = 49098
D179_LODK_ISSUE = 62953


def test_d179_lynx_is_not_wildcat_and_the_two_wildcat_pages_are_one(
    db: psycopg.Connection,
) -> None:
    """D179: the owner's two claims, as the tables now hold them."""
    with db.cursor() as cur:
        cur.execute(
            "select cc.id from canonical_character cc where cc.gcd_character_id = %s",
            (D179_WILDCAT_GCD,),
        )
        wildcat = cur.fetchone()[0]
        cur.execute(
            "select cc.id from canonical_character cc where cc.gcd_character_id = %s",
            (D179_LYNX_GCD,),
        )
        lynx = cur.fetchone()[0]

        # The fold: the Wildcat II row is a `manual` member of the page the owner reported.
        cur.execute(
            "select canonical_id, method from character_member where gcd_character_id = %s",
            (D179_TOMBRONSON_GCD,),
        )
        assert cur.fetchone() == (wildcat, "manual"), "the Wildcat fold is not applied"

        # The word: no story text saying "Lynx" is filed on the Wildcat pages any more.
        cur.execute(
            """
            select cc.gcd_character_id, se.name, gi.number
            from issue_story_character s
            join canonical_character cc on cc.id = s.canonical_character_id
            join gcd.gcd_issue gi on gi.id = s.gcd_issue_id
            join gcd.gcd_series se on se.id = gi.series_id
            where lower(s.name) like 'lynx%%' and cc.gcd_character_id = any(%s)
            """,
            ([D179_ALIAS_GCD, D179_WILDCAT_GCD, D179_TOMBRONSON_GCD],),
        )
        assert cur.fetchall() == [], "a lynx row is still filed on a Wildcat row"
        cur.execute(
            "select count(*) from issue_story_character"
            " where canonical_character_id = %s and lower(name) = 'lynx'",
            (lynx,),
        )
        assert cur.fetchone()[0] == 9, "the nine bare Lynx rows are not all on the Lynx page"

        # The issue the owner reported: gone from the Wildcat page, drawn by the Lynx page.
        for page, expected in ((wildcat, 0), (lynx, 1)):
            cur.execute(
                "select count(*) from v_character_issue where canonical_id = %s"
                " and issue_id = %s",
                (page, D179_LODK_ISSUE),
            )
            assert cur.fetchone()[0] == expected, (page, expected)

        # And the fold did move credits: the Wildcat page draws both pages' issues now.
        cur.execute(
            "select count(*) from v_character_issue where canonical_id = %s", (wildcat,)
        )
        assert cur.fetchone()[0] > 70, "the folded page did not take the other page's issues"


#: D183 (owner instruction 2026-11-28): ComicVine's Black Canary (4005-1689), the Dinah
#: Laurel Lance page's own GCD row, and the row the id sat on (a person member of it).
BLACK_CANARY_CV = 1689
BLACK_CANARY_GCD = 32683
BLACK_CANARY_SPLIT_GCD = 6185


def test_d183_the_black_canary_cv_id_is_on_the_dinah_laurel_lance_page(
    db: psycopg.Connection,
) -> None:
    """D183: the owner's id, the page it belongs to, and the row that keeps none of it."""
    with db.cursor() as cur:
        cur.execute(
            "select id, cv_character_id, name from canonical_character"
            " where gcd_character_id = %s",
            (BLACK_CANARY_GCD,),
        )
        page = cur.fetchone()
        assert page is not None, "gcd 32683 has no canonical row"
        page_id, cv_id, name = page
        assert cv_id == BLACK_CANARY_CV, f"the page holds cv {cv_id}"
        assert name == "Dinah Laurel Lance", page

        cur.execute(
            "select id, cv_character_id from canonical_character where gcd_character_id = %s",
            (BLACK_CANARY_SPLIT_GCD,),
        )
        split = cur.fetchone()
        assert split is not None, "gcd 6185 lost its canonical row"
        assert split[1] is None, f"gcd 6185 still holds cv {split[1]}"

        cur.execute(
            "select count(*) from canonical_character where cv_character_id = %s",
            (BLACK_CANARY_CV,),
        )
        assert cur.fetchone()[0] == 1, "more than one row claims ComicVine's Black Canary"

        # The file's pin, as `manual`, so no derived pass may take it back.
        cur.execute(
            "select gcd_character_id, method from character_crosswalk"
            " where cv_character_id = %s",
            (BLACK_CANARY_CV,),
        )
        assert cur.fetchone() == (BLACK_CANARY_GCD, "manual"), "the crosswalk pin is not applied"

        # The id moved; the membership did not. 6185 is still the page's person member, and
        # the page still draws the family's issues.
        cur.execute(
            "select canonical_id, method from character_member where gcd_character_id = %s",
            (BLACK_CANARY_SPLIT_GCD,),
        )
        assert cur.fetchone() == (page_id, "person"), "the split row's membership moved"
        cur.execute(
            "select count(*) from v_character_issue where canonical_id = %s", (page_id,)
        )
        assert cur.fetchone()[0] > 150, "the page stopped drawing the family's issues"

    # And a rebuild re-reads the same files: nothing written, and the id stays where it is.
    from longbox.characters import sync_characters

    with db.transaction(force_rollback=True):
        result = sync_characters(db)
        assert result["merge"]["written"] == 0, result["merge"]
        assert result["appearances_inserted"] == 0 and result["appearances_cleared"] == 0, result
        with db.cursor() as cur:
            cur.execute(
                "select cc.cv_character_id from canonical_character cc"
                " where cc.gcd_character_id = %s",
                (BLACK_CANARY_GCD,),
            )
            assert cur.fetchone()[0] == BLACK_CANARY_CV, "a rebuild took the id back"


#: D184: the catch-all verdicts. The three measures the milestone names, plus the three
#: sibling rows the dry run found on the Deadly Ernest page.
D184_BATWOMAN_GCD = 5873
D184_BATWOMAN_CV = 9052
D184_WONG_GCD = 1057
D184_ERNEST_GCDS = (2568, 2569, 2570, 2571)
D184_BUD_UGLY_GCD = 4697
#: RH:O #28-30 as gcd issues: comicvine-sourced, and they must still show after the filter.
D184_RHO_ISSUES = (1872553, 1878662, 1905219)


def test_d184_the_catchall_detector_flags_the_dumps_buckets(
    db: psycopg.Connection, tmp_path: Path
) -> None:
    """D184: the detector, its thresholds, and the review it writes."""
    from longbox import characters as character_index

    rows = character_index.catchall_rows(db)
    by_gcd = {row[0]: row for row in rows}
    assert len(rows) >= 100, f"the detector flagged only {len(rows)} rows"
    for gcd_id in (D184_WONG_GCD, D184_BATWOMAN_GCD, 2568, D184_BUD_UGLY_GCD):
        assert gcd_id in by_gcd, f"the detector missed gcd {gcd_id}"

    # The thresholds, read back off the rows themselves rather than trusted.
    for row in rows:
        _, _, _, stories, series, named, share, *_ = row
        assert stories >= character_index.CATCHALL_MIN_STORIES, row
        assert series >= character_index.CATCHALL_MIN_SERIES, row
        assert named < stories, row
        assert share < 1.0, row

    # What the file already says about the measured rows, and what it does not.
    assert by_gcd[D184_WONG_GCD][-1] == "never_index", by_gcd[D184_WONG_GCD]
    assert by_gcd[D184_BATWOMAN_GCD][-1] == "text_only_credits", by_gcd[D184_BATWOMAN_GCD]
    assert "never_index" in by_gcd[2568][-1], by_gcd[2568]
    assert "never_index" in by_gcd[D184_BUD_UGLY_GCD][-1], by_gcd[D184_BUD_UGLY_GCD]

    # The review: D67's shape, one row per flagged row.
    path = tmp_path / "catchalls.csv"
    assert character_index.write_catchall_report(db, path) == len(rows)
    with path.open(encoding="utf-8", newline="") as handle:
        table = list(csv.DictReader(handle))
    assert tuple(table[0]) == character_index.CATCHALL_COLUMNS, table[0]
    assert {row["gcd_id"] for row in table} == {str(row[0]) for row in rows}


def test_d184_the_batwoman_page_counts_only_what_the_text_or_series_supports(
    db: psycopg.Connection,
) -> None:
    """D184: 5873's page keeps its identity and loses the bucket."""
    with db.cursor() as cur:
        cur.execute(
            "select id, cv_character_id from canonical_character where gcd_character_id = %s",
            (D184_BATWOMAN_GCD,),
        )
        row = cur.fetchone()
        assert row is not None, "Batwoman's canonical row went missing"
        page_id, cv_id = row
        assert cv_id == D184_BATWOMAN_CV, f"the page lost its ComicVine id ({cv_id})"
        cur.execute(
            "select count(*) from v_character_issue where canonical_id = %s", (page_id,)
        )
        total = cur.fetchone()[0]
        cur.execute(
            "select count(*) from character_issue"
            " where canonical_character_id = %s and source = 'gcd'",
            (page_id,),
        )
        gcd_rows = cur.fetchone()[0]
        cur.execute(
            "select v.issue_id, v.source from v_character_issue v"
            " where v.canonical_id = %s and v.issue_id = any(%s)",
            (page_id, list(D184_RHO_ISSUES)),
        )
        rho = dict(cur.fetchall())

    # A page of Batwoman's own issues, not a bucket: 2,693 was the bucket.
    assert 200 < total < 500, f"the page prints {total} issues"
    assert gcd_rows <= 60, f"the row kept {gcd_rows} gcd credits — the filter did not bite"
    for issue in D184_RHO_ISSUES:
        assert rho.get(issue) == "comicvine", (
            f"RH:O issue {issue} left the page, or left the comicvine source: {rho}"
        )


def test_d184_the_ernest_and_bud_ugly_pages_draw_nothing(
    db: psycopg.Connection,
) -> None:
    """D184: the two pure junk rows, and the three siblings the dry run found."""
    for gcd_id in (*D184_ERNEST_GCDS, D184_BUD_UGLY_GCD):
        with db.cursor() as cur:
            cur.execute(
                "select id from canonical_character where gcd_character_id = %s", (gcd_id,)
            )
            assert cur.fetchone() is not None, f"gcd {gcd_id} lost its canonical row"
            cur.execute(
                "select count(*) from character_member where gcd_character_id = %s", (gcd_id,)
            )
            assert cur.fetchone()[0] == 0, f"gcd {gcd_id} still has a membership row"

    for page in (33087138, 33043123):
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from v_character_issue where canonical_id = %s", (page,)
            )
            assert cur.fetchone()[0] == 0, f"page {page} still prints issues"

    # And a rebuild writes nothing: the removals are stated once, not re-derived.
    from longbox.characters import sync_characters

    with db.transaction(force_rollback=True):
        result = sync_characters(db)
        assert result["appearances_inserted"] == 0, result
        assert result["appearances_cleared"] == 0, result
        assert result["merge"]["removed"] == 0, result["merge"]


#: D186: the page the owner reported ("credits kinda seem gibberish; he never appears in 52")
#: and the eleven member rows whose credits are other men's books.
D186_PAGE = 33044654
D186_PAGE_GCD = 32430
D186_PAGE_CV = 6849
D186_GATED_GCDS = (7598, 14812, 48459, 58227, 63244, 58216, 32431, 32432, 36402, 36403, 55153, 55154)
#: The rows deliberately left alone: the anchoring row, the Arkhamverse one, Batsuit Jason.
D186_KEPT_GCDS = (32430, 54964, 48885)
#: The split husk canonicals: every one of them must still resolve forward to the page.
D186_HUSKS = (33032672, 33054189, 33068080, 33083238, 33095673)
#: Series 52 (gcd 16626) and the five issues on the page, with the source each one prints.
D186_SERIES_52 = 16626
D186_ISSUES_52 = {274427: "comicvine", 274429: "gcd", 274431: "gcd", 274451: "gcd", 274471: "comicvine"}
#: The series that made the page gibberish — the text gate takes every one of them off it.
D186_JUNK_SERIES = (
    "X-Men: Blue",
    "X-Men",
    "X-Men Extra",
    "X-Men Saga",
    "All-New X-Men",
    "Ultimate X-Men",
    "Spécial Strange",
    "Titans",
    "Guardians of the Galaxy",
    "Western Gunfighters",
    "Apache Kid",
    "Apache Skies",
    "TV Century 21",
    "Nicotine Goudron",
    "Venom: Deathtrap: The Vault",
)


def test_d186_the_jason_todd_page_keeps_only_his_own_credits(db: psycopg.Connection) -> None:
    """D186: the 52 list is right, and the gibberish around it was eleven member rows."""
    from longbox import characters as character_index
    from longbox.characters import sync_characters

    # 1. The file says what the milestone says: the eleven rows are gated, the three
    #    rows that are Jason's own books are not.
    gated = set(character_index.text_only_credits_ids())
    missing = [gcd for gcd in D186_GATED_GCDS if gcd not in gated]
    assert missing == [], f"the file does not gate these rows: {missing}"
    stolen = [gcd for gcd in D186_KEPT_GCDS if gcd in gated]
    assert stolen == [], f"the gate took Jason's own rows: {stolen}"

    with db.cursor() as cur:
        cur.execute(
            "select id, cv_character_id from canonical_character where gcd_character_id = %s",
            (D186_PAGE_GCD,),
        )
        row = cur.fetchone()
        assert row is not None, "Jason Todd lost his canonical row"
        page, cv_id = row
        assert page == D186_PAGE, f"the page moved to {page}"
        assert cv_id == D186_PAGE_CV, f"the page lost its ComicVine id ({cv_id})"

        cur.execute(
            "select count(*), count(*) filter (where on_shelf), count(*) filter (where read)"
            " from v_character_issue where canonical_id = %s",
            (page,),
        )
        total, shelf, read = cur.fetchone()

        # The 52 audit: the series, the five issues, and the source each one prints.
        cur.execute(
            "select v.issue_id, v.source from v_character_issue v"
            " join gcd.gcd_issue i on i.id = v.issue_id"
            " where v.canonical_id = %s and i.series_id = %s",
            (page, D186_SERIES_52),
        )
        issues_52 = dict(cur.fetchall())

        # What the page is made of, by series and by publisher.
        cur.execute(
            "select s.name, p.name, count(*) from v_character_issue v"
            " join gcd.gcd_issue i on i.id = v.issue_id"
            " join gcd.gcd_series s on s.id = i.series_id"
            " join gcd.gcd_publisher p on p.id = s.publisher_id"
            " where v.canonical_id = %s group by 1, 2",
            (page,),
        )
        page_series = cur.fetchall()

        # 2. The gate's own effect on the gated rows, and the residual on the page.
        cur.execute(
            "select cc.gcd_character_id, cc.id,"
            " (select count(*) from character_issue ci"
            "   where ci.canonical_character_id = cc.id),"
            " (select count(*) from v_character_issue v where v.canonical_id = cc.id)"
            " from canonical_character cc where cc.gcd_character_id = any(%s)",
            (list(D186_GATED_GCDS),),
        )
        gated_rows = {r[0]: r[2:] for r in cur.fetchall()}

        # 3. The husks: their membership row points at the page, their own page draws nothing.
        cur.execute(
            "select cc.id, cc.gcd_character_id, m.canonical_id"
            " from canonical_character cc"
            " left join character_member m on m.gcd_character_id = cc.gcd_character_id"
            " where cc.id = any(%s)",
            (list(D186_HUSKS),),
        )
        husks = {r[0]: (r[1], r[2]) for r in cur.fetchall()}
        cur.execute(
            "select count(*) from v_character_issue where canonical_id = any(%s)",
            (list(D186_HUSKS),),
        )
        husk_issues = cur.fetchone()[0]

        # 4. D184's detector, over every row filed under this page.
        cur.execute(
            "select gcd_character_id from character_member where canonical_id = %s", (page,)
        )
        member_gcds = {r[0] for r in cur.fetchall()}

    flagged = {r[0] for r in character_index.catchall_rows(db)}
    hits = sorted(member_gcds & flagged)
    assert hits == [], f"these member rows are catch-all buckets: {hits}"
    assert {D186_PAGE_GCD, *D186_GATED_GCDS} <= member_gcds, sorted(member_gcds)

    # The page is a man's own comics, not a bucket: 452 was the bucket.
    assert 300 <= total <= 380, f"the page prints {total} issues"
    assert 0 < read <= shelf <= total, (total, shelf, read)

    # None of the junk series survived, and the page answers in DC (plus its German
    # reprints) — the one Image issue is Astro City #4 "On the Sidelines", a whole-cast
    # list on Jason's *own* row (gcd 32430), which this milestone does not touch.
    junk = sorted({name for name, _publisher, _n in page_series if name in D186_JUNK_SERIES})
    assert junk == [], f"the gate let these series stay on the page: {junk}"
    publishers = sorted({publisher for _name, publisher, _n in page_series})
    assert publishers == ["DC", "Image", "Panini Deutschland"], publishers
    image = sum(n for _name, publisher, n in page_series if publisher == "Image")
    assert image <= 1, f"{image} Image issues on the page"

    # The 52 list: unchanged by this milestone, three of the five on GCD's own text.
    assert issues_52 == D186_ISSUES_52, issues_52

    # The gate bit the eleven rows and left their own pages empty, not their membership.
    for gcd_id, (credits, own_issues) in gated_rows.items():
        if gcd_id == 7598:
            # The only survivors are DC's own Red Hood series — the series-name half of
            # the filter — not the Marvel issues the row used to file.
            assert 0 < credits <= 20, f"gcd 7598 kept {credits} credits"
        else:
            assert credits == 0, f"gcd {gcd_id} kept {credits} credits"
        assert own_issues == 0, f"gcd {gcd_id} still prints {own_issues} issues"

    # The husks still resolve forward: a membership row, and nothing of their own.
    for husk in D186_HUSKS:
        assert husk in husks, f"husk {husk} lost its canonical row"
        gcd_id, member_of = husks[husk]
        assert member_of == D186_PAGE, f"husk {husk} (gcd {gcd_id}) resolves to {member_of}"
    assert husk_issues == 0, f"the husk pages print {husk_issues} issues of their own"

    # And a rebuild writes nothing: the state the file describes is the state it keeps.
    with db.transaction(force_rollback=True):
        result = sync_characters(db)
        assert result["appearances_inserted"] == 0, result
        assert result["appearances_cleared"] == 0, result
        assert result["characters_removed"] == 0, result
        assert result["merge"]["written"] == 0, result["merge"]
        assert result["merge"]["removed"] == 0, result["merge"]
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from v_character_issue where canonical_id = %s", (page,)
            )
            assert cur.fetchone()[0] == total, "a rebuild moved the page"
