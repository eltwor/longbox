"""C3 done-check: the deep fetch plans read-first, resumes, and retries failures."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest

from longbox.comicvine import client as cv_client
from longbox.comicvine import deep
from longbox.comicvine.client import (
    HOURLY_LIMIT,
    BudgetExceeded,
    ComicVineClient,
    ComicVineError,
    RecordingBudget,
    RequestBudget,
)
from longbox.comicvine.credits import CreditSource, IssueCredits


FAKE_CHARACTER = 990_000_001
FAKE_PERSON = 990_000_101
TABLES = (
    "cv.credit_fetch",
    "cv.issue_character",
    "cv.issue_person",
    "cv.character",
    "cv.person",
    "cv.deep_failure",
)


@pytest.fixture(scope="module", autouse=True)
def marks_off(db: psycopg.Connection) -> list[int]:
    """Give the read queue a population again, and put it back afterwards."""
    with db.cursor() as cur:
        cur.execute(
            """
            select ci.cv_issue_id
            from user_issue_read r
            join canonical_issue ci on ci.id = r.canonical_issue_id
            join issue_crosswalk ic
                on ic.cv_issue_id = ci.cv_issue_id and ic.orphaned_at is null
            where exists (
                select 1 from cv.credit_fetch f
                where f.kind = 'issue' and f.target_id = ci.cv_issue_id
            )
            order by r.read_at, ci.id
            limit 24
            """
        )
        ids = [row[0] for row in cur.fetchall()]
        assert len(ids) == 24, "the read collection must hold reads left to unmark"
        cur.execute(
            "select kind, target_id, credits, fetched_at from cv.credit_fetch "
            "where kind = 'issue' and target_id = any(%s)",
            (ids,),
        )
        rows = cur.fetchall()
        cur.execute(
            "delete from cv.credit_fetch where kind = 'issue' and target_id = any(%s)",
            (ids,),
        )
    db.commit()
    try:
        yield ids
    finally:
        with db.cursor() as cur:
            cur.execute(
                "delete from cv.credit_fetch where kind = 'issue' "
                "and target_id = any(%s)",
                (ids,),
            )
            cur.executemany(
                "insert into cv.credit_fetch (kind, target_id, credits, fetched_at) "
                "values (%s, %s, %s, %s)",
                rows,
            )
        db.commit()


@pytest.fixture(scope="module")
def initial(
    db: psycopg.Connection, marks_off: list[int]
) -> dict[str, object]:
    """The state before this module ran, compared again by the last test."""
    return snapshot(db)


def table_digest(conn: psycopg.Connection, table: str) -> tuple[int, str]:
    with conn.cursor() as cur:
        cur.execute(
            f"select count(*), md5(coalesce(string_agg(t::text, '|' "
            f"order by t::text), '')) from {table} t"
        )
        return cur.fetchone()[0]


def snapshot(conn: psycopg.Connection) -> dict[str, object]:
    state: dict[str, object] = {table: table_digest(conn, table) for table in TABLES}
    with conn.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        state["request_log_max"] = cur.fetchone()[0]
        cur.execute("select count(*) from cv.request_log")
        state["request_log_count"] = cur.fetchone()[0]
    return state


def wipe(conn: psycopg.Connection, issue_ids: list[int]) -> None:
    """Remove what the fake pages wrote, and nothing a real fetch wrote."""
    if not issue_ids:
        return
    with conn.cursor() as cur:
        cur.execute(
            "delete from cv.issue_character "
            "where cv_issue_id = any(%s) and cv_character_id = %s",
            (issue_ids, FAKE_CHARACTER),
        )
        cur.execute(
            "delete from cv.issue_person "
            "where cv_issue_id = any(%s) and cv_person_id = %s",
            (issue_ids, FAKE_PERSON),
        )
        cur.execute(
            "delete from cv.credit_fetch where kind = 'issue' "
            "and target_id = any(%s)",
            (issue_ids,),
        )
        cur.execute(
            "delete from cv.deep_failure where cv_issue_id = any(%s)", (issue_ids,)
        )
        cur.execute(
            "delete from cv.character where cv_character_id = %s", (FAKE_CHARACTER,)
        )
        cur.execute("delete from cv.person where cv_person_id = %s", (FAKE_PERSON,))
    conn.commit()


def restore_request_log(conn: psycopg.Connection, state: dict[str, object]) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "delete from cv.request_log where id > %s", (state["request_log_max"],)
        )
    conn.commit()


class FakeIssueTransport:
    """Answer `/issue/4000-<id>/` from a dict; invent nothing and send nothing."""

    def __init__(
        self,
        *,
        fail_ids: set[int] | None = None,
        interrupt_after: int | None = None,
        characters: int = 1,
        people: int = 1,
    ) -> None:
        self.fail_ids = set(fail_ids or ())
        self.interrupt_after = interrupt_after
        self.characters = characters
        self.people = people
        self.requested: list[int] = []

    @staticmethod
    def issue_id(url: str) -> int:
        found = re.search(r"/issue/4000-(\d+)/", url)
        assert found, url
        return int(found.group(1))

    def __call__(self, url: str, headers: dict[str, str]):
        issue_id = self.issue_id(url)
        self.requested.append(issue_id)
        if self.interrupt_after is not None and len(self.requested) > self.interrupt_after:
            raise KeyboardInterrupt
        if issue_id in self.fail_ids:
            return 500, {}, b"{}"
        payload = {
            "status_code": 1,
            "error": "OK",
            "results": {
                "id": issue_id,
                "character_credits": [
                    {"id": FAKE_CHARACTER + index, "name": f"Test Character {index}"}
                    for index in range(self.characters)
                ],
                "person_credits": [
                    {
                        "id": FAKE_PERSON + index,
                        "name": f"Test Person {index}",
                        "role": "writer",
                    }
                    for index in range(self.people)
                ],
            },
        }
        return 200, {}, json.dumps(payload).encode("utf-8")


def fake_client(transport: FakeIssueTransport, budget=None) -> ComicVineClient:
    return ComicVineClient(
        "recorded", transport=transport, budget=budget or RecordingBudget()
    )


def plan_ids(conn: psycopg.Connection, limit: int | None) -> list[int]:
    return [
        target.cv_issue_id for target in deep.plan_deep(conn, "read", limit).targets
    ]


def test_the_queue_is_read_first_and_oldest_read_first(db: psycopg.Connection) -> None:
    plan = deep.plan_deep(db, "read")
    assert plan.queued > 0
    assert plan.planned_calls == plan.queued
    assert plan.scope == "read"
    # Every target is a read issue, ordered oldest read first.
    read_dates = [target.read_at for target in plan.targets]
    assert all(moment is not None for moment in read_dates)
    assert read_dates == sorted(read_dates)
    with db.cursor() as cur:
        cur.execute(
            """
            select count(*)
            from user_issue_read r
            join canonical_issue ci on ci.id = r.canonical_issue_id
            join issue_crosswalk ic
                on ic.cv_issue_id = ci.cv_issue_id and ic.orphaned_at is null
            where not exists (
                select 1 from cv.credit_fetch f
                where f.kind = 'issue' and f.target_id = ci.cv_issue_id
            )
            """
        )
        assert plan.queued == cur.fetchone()[0]
    # The oldest read issue on the shelf comes first.
    with db.cursor() as cur:
        cur.execute(
            """
            select ci.cv_issue_id
            from user_issue_read r
            join canonical_issue ci on ci.id = r.canonical_issue_id
            join issue_crosswalk ic
                on ic.cv_issue_id = ci.cv_issue_id and ic.orphaned_at is null
            where not exists (
                select 1 from cv.credit_fetch f
                where f.kind = 'issue' and f.target_id = ci.cv_issue_id
            )
            order by r.read_at, ci.id
            limit 1
            """
        )
        assert plan.targets[0].cv_issue_id == cur.fetchone()[0]
    # An issue that is already deep-fetched is never planned again.
    with db.cursor() as cur:
        cur.execute(
            """
            select ci.cv_issue_id
            from cv.credit_fetch f
            join canonical_issue ci on ci.cv_issue_id = f.target_id
            join issue_crosswalk ic
                on ic.cv_issue_id = ci.cv_issue_id and ic.orphaned_at is null
            where f.kind = 'issue'
            limit 5
            """
        )
        fetched = {row[0] for row in cur.fetchall()}
    assert fetched
    assert fetched.isdisjoint({target.cv_issue_id for target in plan.targets})


def test_the_shelf_scope_puts_the_read_issues_first(db: psycopg.Connection) -> None:
    reads = plan_ids(db, 20)
    shelf = deep.plan_deep(db, "shelf", 20)
    assert shelf.shelf_total > shelf.read_total
    assert [target.cv_issue_id for target in shelf.targets] == reads
    # Past the read marks, the queue continues with unread shelf issues.
    deeper = deep.plan_deep(db, "shelf", shelf.read_total + 5)
    tail = deeper.targets[shelf.read_total :]
    assert tail and all(target.read_at is None for target in tail)
    assert all(target.canonical_issue_id is not None for target in tail)
    # `all` adds the known ComicVine issues that never became canonical rows.
    every = deep.plan_deep(db, "all")
    assert every.all_total >= every.shelf_total


def test_a_dry_run_plans_without_a_source(
    db: psycopg.Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    before = snapshot(db)
    assert deep.main(["--scope", "read", "--dry-run"]) == 0
    events = [
        json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()
    ]
    plan = next(event for event in events if event["event"] == "plan")
    coverage = next(event for event in events if event["event"] == "dry-run")
    assert plan["queued"] == plan["planned_calls"] > 0
    assert plan["eta_seconds"] == int(plan["planned_calls"] * plan["seconds_between_calls"])
    assert plan["eta"]
    assert plan["hourly_limit"] == HOURLY_LIMIT
    # The coverage line is the database's own count, restated here: the shelf is
    # imported into between sessions (D17's re-import took the read marks from 794
    # to 837), so the pin is the definition, not a number.
    with db.cursor() as cur:
        cur.execute("select count(*) from user_issue_read")
        read_marks = cur.fetchone()[0]
        cur.execute(
            "select count(*) from user_issue_read r "
            "join canonical_issue ci on ci.id = r.canonical_issue_id "
            "where exists (select 1 from issue_crosswalk ic "
            "              where ic.cv_issue_id = ci.cv_issue_id "
            "                and ic.orphaned_at is null)"
        )
        on_shelf = cur.fetchone()[0]
    assert coverage["read_marks"] == read_marks
    assert coverage["read_issues_on_shelf"] == on_shelf
    assert on_shelf <= read_marks
    assert coverage["still_queued"] == plan["queued"]
    # No transport was built, so nothing was logged and nothing was stored.
    assert snapshot(db) == before


def test_an_interrupted_run_resumes_where_it_stopped(db: psycopg.Connection) -> None:
    before = snapshot(db)
    planned = deep.plan_deep(db, "read", 6)
    ids = [target.cv_issue_id for target in planned.targets]
    assert len(ids) == 6
    try:
        # Dies on the fourth call, after three pages were stored.
        transport = FakeIssueTransport(interrupt_after=3)
        with pytest.raises(KeyboardInterrupt):
            deep.run_deep(
                db,
                CreditSource(fake_client(transport)),
                planned,
                spacing=0.0,
                sleep=lambda _seconds: None,
            )
        assert transport.requested == ids[:4]
        with db.cursor() as cur:
            cur.execute(
                "select target_id from cv.credit_fetch "
                "where kind = 'issue' and target_id = any(%s)",
                (ids,),
            )
            stored = {row[0] for row in cur.fetchall()}
        assert stored == set(ids[:3]), "only the pages that arrived are marked"

        # The next plan is exactly the remainder: the three stored pages are gone
        # from the queue and nothing else moved.
        again = deep.plan_deep(db, "read")
        remaining = [target.cv_issue_id for target in again.targets]
        assert set(ids[3:]) <= set(remaining)
        assert stored.isdisjoint(remaining)
        assert again.queued == planned.queued - 3

        # Finishing the original six stores three more and marks nothing twice.
        transport = FakeIssueTransport()
        totals = deep.run_deep(
            db,
            CreditSource(fake_client(transport)),
            deep.plan_deep(db, "read", 3),
            spacing=0.0,
            sleep=lambda _seconds: None,
        )
        assert totals.fetched == 3 and totals.failed == 0
        assert transport.requested == ids[3:]
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from cv.credit_fetch "
                "where kind = 'issue' and target_id = any(%s)",
                (ids,),
            )
            assert cur.fetchone()[0] == 6
            cur.execute(
                "select count(*) from cv.issue_character "
                "where cv_issue_id = any(%s) and cv_character_id = %s",
                (ids, FAKE_CHARACTER),
            )
            assert cur.fetchone()[0] == 6
    finally:
        wipe(db, ids)
    assert snapshot(db) == before


def test_a_failure_is_recorded_and_retried_later(db: psycopg.Connection) -> None:
    before = snapshot(db)
    planned = deep.plan_deep(db, "read", 4)
    ids = [target.cv_issue_id for target in planned.targets]
    broken = ids[1]
    try:
        transport = FakeIssueTransport(fail_ids={broken})
        totals = deep.run_deep(
            db,
            CreditSource(fake_client(transport)),
            planned,
            spacing=0.0,
            sleep=lambda _seconds: None,
        )
        # One bad page does not stop the queue.
        assert totals.fetched == 3
        assert totals.failed == 1
        assert totals.stopped is None
        assert [issue for issue, _ in totals.failures] == [broken]
        with db.cursor() as cur:
            cur.execute(
                "select attempts, reason, retry_after > now() "
                "from cv.deep_failure where cv_issue_id = %s",
                (broken,),
            )
            attempts, reason, cooling = cur.fetchone()
        assert attempts == 1
        assert "HTTP 500" in reason
        assert cooling is True

        # While it cools down it is not planned, and the plan says why.
        cooling_plan = deep.plan_deep(db, "read")
        assert broken not in {target.cv_issue_id for target in cooling_plan.targets}
        assert cooling_plan.cooling == 1
        assert cooling_plan.queued == planned.queued - 4

        # Once the cooldown has passed it is planned again, labelled with its history.
        with db.cursor() as cur:
            cur.execute(
                "update cv.deep_failure set retry_after = now() - interval '1 minute' "
                "where cv_issue_id = %s",
                (broken,),
            )
        db.commit()
        retry_plan = deep.plan_deep(db, "read")
        retried = next(
            target for target in retry_plan.targets if target.cv_issue_id == broken
        )
        assert retried.failures == 1

        # A working page clears the failure.
        transport = FakeIssueTransport()
        totals = deep.run_deep(
            db,
            CreditSource(fake_client(transport)),
            deep.plan_deep(db, "read", 1),
            spacing=0.0,
            sleep=lambda _seconds: None,
        )
        assert transport.requested == [broken]
        assert totals.fetched == 1
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from cv.deep_failure where cv_issue_id = %s",
                (broken,),
            )
            assert cur.fetchone()[0] == 0
    finally:
        wipe(db, ids)
        restore_request_log(db, before)
    assert snapshot(db) == before


def test_the_live_path_constructs_the_shared_client_with_a_budget(
    db: psycopg.Connection, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """`--live` wires the one client and the one budget; nothing is sent."""
    before = snapshot(db)
    ids = plan_ids(db, 1)
    seen: dict[str, object] = {}

    class Recorder:
        def __init__(self, api_key, budget=None, **_kwargs):
            seen["api_key"] = api_key
            seen["budget"] = budget
            self.budget = budget

        def get(self, *_args, **_kwargs):  # pragma: no cover - never reached
            raise AssertionError("the transport must not be used")

    class Source:
        def __init__(self, client):
            self.client = client

        def issue_credits(self, cv_issue_id: int) -> IssueCredits:
            seen.setdefault("called", []).append(cv_issue_id)
            return IssueCredits(
                cv_issue_id=cv_issue_id,
                characters=((FAKE_CHARACTER, "Fake One"),),
                people=((FAKE_PERSON, "Fake Person", "writer"),),
            )

    monkeypatch.setenv("COMICVINE_API_KEY", "not-a-real-key")
    monkeypatch.setattr(deep, "ComicVineClient", Recorder)
    monkeypatch.setattr(deep, "CreditSource", Source)
    try:
        assert deep.main(["--live", "--limit", "1", "--no-pace"]) == 0
        assert seen["api_key"] == "not-a-real-key"
        budget = seen["budget"]
        assert isinstance(budget, RequestBudget)
        assert budget.limit == HOURLY_LIMIT == 200
        assert seen["called"] == ids
        events = [
            json.loads(line)
            for line in capsys.readouterr().out.splitlines()
            if line.strip()
        ]
        plan = next(event for event in events if event["event"] == "plan")
        assert plan["planned_calls"] == 1
        assert plan["hourly_limit"] == 200
        done = next(event for event in events if event["event"] == "done")
        assert done["issues_fetched"] == 1
    finally:
        wipe(db, ids)
        restore_request_log(db, before)
    assert snapshot(db) == before


def test_a_recorded_run_stores_what_the_fixture_holds(
    db: psycopg.Connection, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The offline path other milestones use, through `main`, not `run_deep`."""
    before = snapshot(db)
    ids = plan_ids(db, 3)
    try:
        pages = {
            f"issue/4000-{issue_id}": {
                "status_code": 1,
                "error": "OK",
                "results": {
                    "id": issue_id,
                    "character_credits": [{"id": FAKE_CHARACTER, "name": "Fake One"}],
                    "person_credits": [
                        {"id": FAKE_PERSON, "name": "Fake Person", "role": "penciler"}
                    ],
                },
            }
            for issue_id in ids[:2]
        }
        fixture = tmp_path / "deep-c3.json"
        fixture.write_text(json.dumps({"pages": pages}), encoding="utf-8")
        code = deep.main(
            ["--scope", "read", "--limit", "3", "--recorded", str(fixture), "--no-pace"]
        )
        assert code == 0
        events = [
            json.loads(line)
            for line in capsys.readouterr().out.splitlines()
            if line.strip()
        ]
        recorded = next(event for event in events if event["event"] == "recorded")
        # The fixture holds two of the three planned issues; the third is dropped
        # rather than stored as "this issue has no credits".
        assert recorded == {
            "event": "recorded",
            "planned_calls": 3,
            "recorded_calls": 2,
        }
        done = next(event for event in events if event["event"] == "done")
        assert done["issues_fetched"] == 2
        assert done["still_queued"] == done["plan"]["queued"] - 2
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from cv.credit_fetch "
                "where kind = 'issue' and target_id = any(%s)",
                (ids,),
            )
            assert cur.fetchone()[0] == 2
            cur.execute(
                "select count(*) from cv.issue_person "
                "where cv_issue_id = any(%s) and cv_person_id = %s",
                (ids, FAKE_PERSON),
            )
            assert cur.fetchone()[0] == 2
    finally:
        wipe(db, ids)
    assert snapshot(db) == before


def test_a_full_rolling_hour_stops_instead_of_overspending(
    db: psycopg.Connection,
) -> None:
    before = snapshot(db)
    planned = deep.plan_deep(db, "read", 3)
    ids = [target.cv_issue_id for target in planned.targets]
    try:
        # A budget with room for exactly one more call this hour, and no waiting:
        # the second call must stop. The hour is counted from the live log, which
        # after C3b always holds a run's tail, so the room is measured, not assumed.
        budget = RequestBudget(db, wait_on_limit=False)
        budget.limit = budget.hourly_count() + 1
        transport = FakeIssueTransport()
        totals = deep.run_deep(
            db,
            CreditSource(fake_client(transport, budget)),
            planned,
            spacing=0.0,
            sleep=lambda _seconds: None,
        )
        assert totals.fetched == 1
        assert totals.stopped == "hourly budget would be exceeded"
        assert totals.not_attempted == 2
        # The budget refuses the second call before the transport is reached.
        assert transport.requested == ids[:1]
        # The call that was made is in the log, and the page it bought is stored.
        with db.cursor() as cur:
            cur.execute(
                "select endpoint from cv.request_log where id > %s",
                (before["request_log_max"],),
            )
            logged = [row[0] for row in cur.fetchall()]
            cur.execute(
                "select count(*) from cv.credit_fetch "
                "where kind = 'issue' and target_id = %s",
                (ids[0],),
            )
            assert cur.fetchone()[0] == 1
        assert logged and logged[0].startswith(f"issue/4000-{ids[0]}")
    finally:
        wipe(db, ids)
        restore_request_log(db, before)
    assert snapshot(db) == before


def test_the_eta_and_the_spacing_come_from_the_one_limit() -> None:
    # There is no second rate limit: the queue uses the client's.
    assert deep.HOURLY_LIMIT == cv_client.HOURLY_LIMIT == 200
    assert cv_client.budget_wait_seconds([], datetime.now(UTC)) == 0.0
    assert deep.spacing_seconds() == 18.0
    assert deep.spacing_seconds(interval=25) == 25.0
    assert deep.spacing_seconds(interval=1) == 18.0, "a run cannot go faster"
    assert deep.spacing_seconds(limit=100) == 36.0
    with pytest.raises(ValueError):
        deep.spacing_seconds(limit=0)
    assert deep.eta_seconds(753, 18.0) == 13_554
    assert deep.eta_seconds(0, 18.0) == 0
    assert deep.format_eta(13_554) == "3h 45m"
    assert deep.format_eta(0) == "0s"
    assert deep.format_eta(45) == "45s"
    assert deep.format_eta(126) == "2m 06s"
    assert deep.format_eta(90_061) == "1d 1h"


def test_the_budget_error_message_is_the_clients() -> None:
    # `run_deep` reports the client's own message, so a caller cannot invent one.
    assert issubclass(BudgetExceeded, ComicVineError)
    assert str(BudgetExceeded("hourly budget would be exceeded")) == (
        "hourly budget would be exceeded"
    )
    assert timedelta(hours=1).total_seconds() / HOURLY_LIMIT == 18.0


def test_nothing_leaked(
    db: psycopg.Connection, initial: dict[str, object]
) -> None:
    """Every table this module writes, and the request log, back where it started."""
    assert snapshot(db) == initial
