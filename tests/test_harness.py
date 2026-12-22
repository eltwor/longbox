"""D102 done-check: the suite cannot reach the owner's database, and does not."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import harness
import httpx
import pytest

from support import ROOT, free_port, read_log
TESTS = Path(__file__).resolve().parent

#: M27's gate, live for the mutating half: this module writes through the real route.
SECRET = "d102-harness-secret"

#: A connection string, in any spelling. A test file has no business typing one.
DSN_LITERAL = re.compile(r"postgres(?:ql)?://")
#: The password the live DSN carries, for a file that copies it half-way.
LIVE_PASSWORD = "root1234"
#: Files allowed to spell one: this one states the rule and quotes it, the harness
#: holds the single DSN the suite does not write, and conftest makes the switch.
EXEMPT = {"test_harness.py", "harness.py", "conftest.py"}


@contextmanager
def serve() -> Iterator[str]:
    """One uvicorn on the copy, with M27's gate live."""
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT / "backend"), env.get("PYTHONPATH", "")]
    )
    env[harness.LIVE_ENV] = harness.dsn()
    env[harness.TEST_ENV] = harness.dsn()
    env["LONGBOX_SESSION_SECRET"] = SECRET
    env["LONGBOX_COOKIE_SECURE"] = "0"
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as log:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "longbox.api.app:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--log-level",
                "warning",
            ],
            cwd=ROOT,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            text=True,
        )
        deadline = time.monotonic() + 60
        try:
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(f"uvicorn exited early:\n{read_log(log)}")
                try:
                    if httpx.get(f"{base}/health", timeout=1.0).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.1)
            else:
                raise RuntimeError(f"uvicorn did not start:\n{read_log(log)}")
            yield base
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)


def unread_issue(conn) -> int:
    """An issue in the copy with no read mark, so a mark writes a row and no update."""
    with conn.cursor() as cur:
        cur.execute(
            "select i.id from canonical_issue i"
            " left join user_issue_read r on r.canonical_issue_id = i.id"
            " where r.canonical_issue_id is null"
            "   and exists ("
            "       select 1 from character_issue c where c.gcd_issue_id = i.gcd_issue_id"
            "   )"
            " order by i.id"
            " limit 1"
        )
        row = cur.fetchone()
    assert row is not None, "the copy has no unread issue with characters, which it should"
    return int(row[0])


def test_the_suite_connects_to_a_copy_of_the_database() -> None:
    """The one statement everything else rests on: which database answers."""
    here = harness.dsn()
    if harness.preprovisioned():
        # CI-2: the workflow supplied a disposable child on another host; there
        # is no production DSN to read, only its non-secret host/port identity.
        host, _port = harness.endpoint_identity(here)
        live_host, _live_port = harness.live_identity()
        assert host != live_host
        with harness.connect() as conn, conn.cursor() as cur:
            cur.execute("select current_database()")
            assert cur.fetchone()[0] == harness.database_name(here)
        return
    live = harness.production_dsn()
    assert harness.database_name(here) == harness.database_name(live) + harness.SUFFIX
    assert here != live
    with harness.connect() as conn, conn.cursor() as cur:
        cur.execute("select current_database()")
        assert cur.fetchone()[0] == harness.database_name(here)


def test_the_copy_has_the_schema_the_live_database_has() -> None:
    """A copy without the newest migration tests a shape nobody runs."""
    if harness.preprovisioned():
        pytest.skip("preprovisioned mode has no production DSN to compare schemas with")
    assert harness.migrations(harness.dsn()) == harness.migrations(
        harness.production_dsn()
    )


def test_the_copy_is_a_copy_and_not_an_empty_skeleton() -> None:
    """Rows, so the pins above are about the real projection and not about nothing."""
    with harness.connect() as conn, conn.cursor() as cur:
        cur.execute(
            "select (select count(*) from canonical_issue),"
            " (select count(*) from user_issue_read),"
            " (select count(*) from cv.catalog_volume)"
        )
        issues, reads, catalogue = cur.fetchone()
    assert issues > 1000, f"the copy holds {issues} canonical issues"
    assert reads > 100, f"the copy holds {reads} read marks"
    assert catalogue > 1000, f"the copy holds {catalogue} catalogue volumes"


def test_the_guard_refuses_the_live_database() -> None:
    """`assert_not_live` is the only thing standing between a test and the owner."""
    if harness.preprovisioned():
        live_host, live_port = harness.live_identity()
        other_port = 1 if live_port == 65535 else live_port + 1
        for port in (live_port, other_port):
            planted = f"postgresql://someone:planted@{live_host}:{port}/anything"
            with pytest.raises(harness.LiveDatabaseRefused) as refused:
                harness.assert_not_live(planted)
            assert live_host in str(refused.value)
        # The child's own string passes, and comes back unchanged.
        assert harness.assert_not_live(harness.test_dsn()) == harness.test_dsn()
        return
    with pytest.raises(harness.LiveDatabaseRefused) as refused:
        harness.assert_not_live(harness.production_dsn())
    assert harness.database_name(harness.production_dsn()) in str(refused.value)
    assert harness.TEST_ENV in str(refused.value)
    # The copy's own string passes, and comes back unchanged.
    assert harness.assert_not_live(harness.test_dsn()) == harness.test_dsn()


def test_an_unset_variable_still_names_the_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    """No variable, no live database: the default is isolation."""
    monkeypatch.delenv(harness.TEST_ENV, raising=False)
    if harness.preprovisioned():
        # CI-2: preprovisioned mode has no default child; a missing DSN fails closed.
        with pytest.raises(harness.HarnessError):
            harness.test_dsn()
        return
    derived = harness.test_dsn()
    assert harness.database_name(derived) == (
        harness.database_name(harness.production_dsn()) + harness.SUFFIX
    )
    assert derived != harness.production_dsn()


def test_the_dsn_scan_exempts_exactly_the_original_three_files() -> None:
    """No new exemptions: every other test file must avoid a contiguous DSN literal."""
    assert EXEMPT == {"test_harness.py", "harness.py", "conftest.py"}


def test_no_test_file_hardcodes_a_connection_string() -> None:
    """One DSN, chosen in one place. A typed one is a suite writing somewhere unnamed."""
    offenders: list[str] = []
    for path in sorted(TESTS.glob("*.py")):
        if path.name in EXEMPT:
            continue
        text = path.read_text(encoding="utf-8")
        for number, line in enumerate(text.splitlines(), 1):
            if DSN_LITERAL.search(line):
                offenders.append(f"{path.name}:{number} a connection string")
            elif LIVE_PASSWORD in line:
                offenders.append(f"{path.name}:{number} the live password")
    assert not offenders, (
        "the suite names one database, in tests/harness.py; these files spell their"
        " own: " + ", ".join(offenders)
    )


def test_a_read_mark_lands_in_the_copy_and_not_in_the_live_database() -> None:
    """D97's incident, run on purpose: the mark goes to the copy, and only there."""
    if harness.preprovisioned():
        # CI-2: preprovisioned mode has no live DSN and never reads live counts.
        with pytest.raises(harness.HarnessError):
            harness.live_counts()
        return
    live_before = harness.live_counts()
    with harness.connect() as conn:
        issue = unread_issue(conn)
        with conn.cursor() as cur:
            cur.execute(
                "select count(*) from user_issue_read where canonical_issue_id = %s",
                (issue,),
            )
            assert cur.fetchone()[0] == 0, "the helper promised an unread issue"

    with serve() as base, httpx.Client(base_url=base, timeout=60.0) as client:
        opened = client.post("/session", json={"secret": SECRET})
        assert opened.status_code == 200, opened.text
        # /health is the one route outside the gate.
        assert httpx.get(f"{base}/health", timeout=5.0).status_code == 200

        marked = client.put(f"/issues/{issue}/read")
        assert marked.status_code == 200, marked.text
        assert marked.json()["read"] is True, marked.text

        # It landed in the copy...
        with harness.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select count(*) from user_issue_read where canonical_issue_id = %s",
                    (issue,),
                )
                assert cur.fetchone()[0] == 1, "the mark is not in the copy"
            # ...and the live database, read from outside the test database, has not
            # moved by a single row.
            assert harness.live_counts() == live_before

        # Leave the copy as it was found, so a second run has an unread issue too.
        cleared = client.delete(f"/issues/{issue}/read")
        assert cleared.status_code == 200, cleared.text

    assert harness.live_counts() == live_before


def test_preprovisioned_mode_validates_and_owns_the_child(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CI-2: simulated preprovisioned mode validates the supplied child only."""
    current = harness.dsn()
    monkeypatch.setenv(harness.PREPROVISIONED_ENV, "1")
    monkeypatch.setenv(harness.TEST_ENV, current)
    monkeypatch.setenv(harness.LIVE_HOST_ENV, "prod.example.invalid")
    monkeypatch.setenv(harness.LIVE_PORT_ENV, "5432")
    line = harness.ensure()
    assert line.startswith("preprovisioned "), line
    assert "the workflow helper owns its deletion" in line
    assert harness.NOTES == []
