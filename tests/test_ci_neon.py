"""CI-3: the disposable Neon helper, proven against fake CLI and fake runners.

DB-free and credential-free: every Neon call is an injected fake, every suite run
is a fake runner, and every password/DSN/host planted here is synthetic and points
at `.invalid` names. Nothing touches Neon, a database, `.env` or the network.
"""

from __future__ import annotations

import io
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import ci_neon  # noqa: E402

RUN_ID = "12345678901"
RUN_ATTEMPT = "1"
SHARD = "1"
PROJECT = "example-project-12345"
PARENT_NAME = "production"
PARENT_ID = "br-steep-brook-bgszojl2"
DATABASE = "longbox"
PROD_HOST = "ep-production.example.invalid"
CHILD_ID = "br-ci2-child-abcdef"
CHILD_HOST = "ep-ci2-child-000001.example.invalid"
OTHER_ID = "br-fake-other-branch000"

SCHEME = "postgres" + "ql://"
API_KEY = "napi_planted_ci_key_not_real_0001"
PASSWORD = "npg_Pl@nted%secret+2026"
ENCODED = "npg_Pl%40nted%25secret%2B2026"
PLANTED_DSN = f"{SCHEME}longbox_ci:{ENCODED}@{CHILD_HOST}:5432/longbox?sslmode=require"
OTHER_DSN = f"{SCHEME}someone:planted@elsewhere.example.invalid/longbox_test"
UNREGISTERED_PASSWORD = "npg_unregistered_stderr_password_9001"
UNREGISTERED_DSN = (
    f"{SCHEME}stderr_user:{UNREGISTERED_PASSWORD}@stderr.example.invalid:5432/longbox"
)

NOW = datetime(2026, 12, 19, 12, 0, 0, tzinfo=timezone.utc)
EXPIRY = "2026-12-19T14:00:00Z"

NPM_PREFIX = [
    "npm",
    "exec",
    "--yes",
    "--package=npm@11.20.0",
    "--",
    "npm",
    "exec",
    "--yes",
    "--package=neon@9.10.0",
    "--",
    "neon",
]


def base_env(tmp_path: Path, **overrides: str) -> dict[str, str]:
    env = {
        "NEON_API_KEY": API_KEY,
        "NEON_PROJECT_ID": PROJECT,
        "NEON_PARENT_BRANCH": PARENT_NAME,
        "NEON_PARENT_BRANCH_ID": PARENT_ID,
        "NEON_DATABASE": DATABASE,
        "NEON_PRODUCTION_HOST": PROD_HOST,
        "NEON_PRODUCTION_PORT": "5432",
        "GITHUB_RUN_ID": RUN_ID,
        "GITHUB_RUN_ATTEMPT": RUN_ATTEMPT,
        "LONGBOX_CI_SHARD": SHARD,
        "GITHUB_OUTPUT": str(tmp_path / "github-output.txt"),
        "DATABASE_URL": OTHER_DSN,
        "LONGBOX_LIVE_DSN": OTHER_DSN,
        "LONGBOX_TEST_ADMIN_DSN": OTHER_DSN,
        "LONGBOX_TEST_REFRESH": "1",
        "LONGBOX_TEST_DROP": "1",
        "PATH": "/fake/path",
    }
    env.update(overrides)
    return env


def created_payload(
    name: str, host: str = CHILD_HOST, **extra: Any
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "branch": {
            "id": CHILD_ID,
            "name": name,
            "parent_id": PARENT_ID,
            "protected": False,
            "default": False,
            "init_source": "parent-data",
            "expires_at": EXPIRY,
        },
        "endpoints": [
            {
                "id": "ep-pooler",
                "branch_id": CHILD_ID,
                "type": "read_write",
                "host": f"pooler.{host}",
                "pooler_enabled": True,
                "disabled": False,
            },
            {
                "id": "ep-direct",
                "branch_id": CHILD_ID,
                "type": "read_write",
                "host": host,
                "pooler_enabled": False,
                "disabled": False,
            },
            {
                "id": "ep-ro",
                "branch_id": CHILD_ID,
                "type": "read_only",
                "host": f"ro.{host}",
                "pooler_enabled": False,
                "disabled": False,
            },
        ],
    }
    payload.update(extra)
    return payload


def listed_branch(
    name: str,
    *,
    branch_id: str = CHILD_ID,
    parent_id: str = PARENT_ID,
    default: bool = False,
    protected: bool = False,
) -> dict[str, Any]:
    return {
        "id": branch_id,
        "name": name,
        "parent_id": parent_id,
        "default": default,
        "protected": protected,
    }


BRANCH_NAME = f"ci-3-{RUN_ID}-{RUN_ATTEMPT}-{SHARD}"


def broken_created_payloads() -> list[tuple[str, dict[str, Any]]]:
    cases: list[tuple[str, dict[str, Any]]] = []

    def add(label: str, mutate: Callable[[dict[str, Any]], None]) -> None:
        payload = created_payload(BRANCH_NAME)
        mutate(payload)
        cases.append((label, payload))

    add("invalid-id", lambda p: p["branch"].update(id="not-a-branch-id"))
    add("wrong-name", lambda p: p["branch"].update(name="other-name"))
    add("missing-parent-id", lambda p: p["branch"].pop("parent_id"))
    add("wrong-parent-id", lambda p: p["branch"].update(parent_id=OTHER_ID))
    add("missing-default", lambda p: p["branch"].pop("default"))
    add("default-true", lambda p: p["branch"].update(default=True))
    add("missing-protected", lambda p: p["branch"].pop("protected"))
    add("protected-true", lambda p: p["branch"].update(protected=True))
    add("missing-init-source", lambda p: p["branch"].pop("init_source"))
    add(
        "schema-only-init-source",
        lambda p: p["branch"].update(init_source="schema-only"),
    )
    add(
        "parent-schema-init-source",
        lambda p: p["branch"].update(init_source="parent-schema"),
    )
    add("import-init-source", lambda p: p["branch"].update(init_source="import"))
    add("missing-expiry", lambda p: p["branch"].pop("expires_at"))
    add(
        "wrong-expiry",
        lambda p: p["branch"].update(expires_at="2026-12-19T15:00:00Z"),
    )
    add("unparseable-expiry", lambda p: p["branch"].update(expires_at="soon"))
    add("no-endpoints", lambda p: p.update(endpoints=None))
    add(
        "pooler-flag-missing",
        lambda p: p["endpoints"][1].pop("pooler_enabled"),
    )
    add(
        "pooler-flag-true",
        lambda p: p["endpoints"][1].update(pooler_enabled=True),
    )
    add("disabled-flag-missing", lambda p: p["endpoints"][1].pop("disabled"))
    add("disabled-flag-true", lambda p: p["endpoints"][1].update(disabled=True))
    add("endpoint-branch-missing", lambda p: p["endpoints"][1].pop("branch_id"))
    add(
        "endpoint-branch-wrong",
        lambda p: p["endpoints"][1].update(branch_id=OTHER_ID),
    )
    add(
        "two-direct-computes",
        lambda p: p["endpoints"].append(dict(p["endpoints"][1], id="ep-direct-2")),
    )
    add("read-only-only", lambda p: p["endpoints"][1].update(type="read_only"))
    return cases


BROKEN_PAYLOADS = broken_created_payloads()


def role_payload(password: str = PASSWORD, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": ci_neon.ROLE_NAME,
        "password": password,
        "branch_id": CHILD_ID,
        "protected": False,
        "created_at": "2026-12-19T12:00:05Z",
    }
    payload.update(extra)
    return payload


def action_of(argv: list[str]) -> str:
    index = argv.index("neon") + 1
    first = argv[index]
    if first in ("branches", "roles"):
        return f"{first} {argv[index + 1]}"
    return first


class FakeNeon:
    """A fake `neon` executable: records argv/env and answers by subcommand."""

    def __init__(
        self,
        responses: dict[str, Any],
    ) -> None:
        self.responses = responses
        self.calls: list[tuple[list[str], dict[str, str]]] = []

    def __call__(self, argv: Any, env: Any) -> ci_neon.Executed:
        recorded = list(argv)
        self.calls.append((recorded, dict(env)))
        answer = self.responses.get(action_of(recorded))
        if callable(answer):
            answer = answer(recorded, env)
        if isinstance(answer, ci_neon.Executed):
            return answer
        if answer is None:
            return ci_neon.Executed(1, "", f"unexpected call: {recorded}")
        return ci_neon.Executed(0, json.dumps(answer), "")

    def commands(self, action: str) -> list[list[str]]:
        return [argv for argv, _ in self.calls if action_of(argv) == action]


class FakeRunner:
    """A fake suite: records argv/env and emits planted lines through `emit`."""

    def __init__(
        self,
        code: int = 0,
        lines: tuple[str, ...] = (),
        events: list[str] | None = None,
    ) -> None:
        self.code = code
        self.lines = lines
        self.events = events
        self.calls: list[tuple[list[str], dict[str, str]]] = []

    def __call__(self, argv: Any, env: Any, emit: Callable[[str], None]) -> int:
        self.calls.append((list(argv), dict(env)))
        if self.events is not None:
            self.events.append("runner")
        for line in self.lines:
            emit(line + "\n")
        return self.code


class FakeProbe:
    """A fake readiness probe: records the DSN it was asked to prove."""

    def __init__(
        self,
        error: BaseException | None = None,
        events: list[str] | None = None,
    ) -> None:
        self.error = error
        self.events = events
        self.calls: list[str] = []

    def __call__(self, dsn: str) -> None:
        self.calls.append(dsn)
        if self.events is not None:
            self.events.append("probe")
        if self.error is not None:
            raise self.error


class FakeCursor:
    """A fake psycopg cursor recording the SQL it was asked to run."""

    def __init__(self, connection: FakeConnection) -> None:
        self.connection = connection

    def __enter__(self) -> FakeCursor:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def execute(self, sql: str) -> None:
        self.connection.statements.append(sql)
        self.connection.events.append("execute")
        if self.connection.execute_error is not None:
            raise self.connection.execute_error

    def fetchone(self) -> Any:
        return self.connection.row


class FakeConnection:
    """A fake direct connection that records statements and closure."""

    def __init__(
        self,
        row: Any = (1,),
        *,
        events: list[str] | None = None,
        execute_error: BaseException | None = None,
    ) -> None:
        self.row = row
        self.events = events if events is not None else []
        self.execute_error = execute_error
        self.statements: list[str] = []
        self.closed = False

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def close(self) -> None:
        self.closed = True
        self.events.append("close")


class FakeConnect:
    """A fake psycopg.connect: records DSN/timeout and replays outcomes."""

    def __init__(
        self,
        outcomes: list[Any],
        events: list[str] | None = None,
    ) -> None:
        self.outcomes = list(outcomes)
        self.events = events if events is not None else []
        self.calls: list[tuple[str, int]] = []

    def __call__(self, dsn: str, connect_timeout: int) -> Any:
        self.calls.append((dsn, connect_timeout))
        self.events.append("connect")
        index = min(len(self.calls) - 1, len(self.outcomes) - 1)
        outcome = self.outcomes[index]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def default_neon(env: dict[str, str], **overrides: Any) -> FakeNeon:
    name = (
        f"ci-3-{env['GITHUB_RUN_ID']}-{env['GITHUB_RUN_ATTEMPT']}-"
        f"{env['LONGBOX_CI_SHARD']}"
    )
    responses: dict[str, Any] = {
        "branches create": created_payload(name),
        "roles create": role_payload(),
        "branches delete": {"id": CHILD_ID, "name": name},
        "branches list": [listed_branch(name)],
    }
    responses.update(overrides)
    return FakeNeon(responses)


def run_helper(
    env: dict[str, str],
    neon: FakeNeon,
    runner: FakeRunner,
    argv: list[str] | None = None,
    probe: Callable[[str], None] | None = None,
) -> tuple[int, str]:
    out = io.StringIO()
    code = ci_neon.main(
        argv or ["run", "--", "python", "-m", "pytest", "-q"],
        execute=neon,
        runner=runner,
        out=out,
        env=env,
        now=lambda: NOW,
        probe=FakeProbe() if probe is None else probe,
    )
    return code, out.getvalue()


def human_lines(output: str) -> list[str]:
    """Everything except the `::add-mask::` directives GitHub consumes itself."""
    return [line for line in output.splitlines() if not line.startswith("::add-mask::")]


def flag(argv: list[str], name: str) -> str:
    return argv[argv.index(name) + 1]


def test_nested_npm_form_and_full_branch_create_are_pinned(tmp_path: Path) -> None:
    env = base_env(tmp_path)
    neon = default_neon(env)
    runner = FakeRunner(0, ("suite ran",))
    code, output = run_helper(env, neon, runner)

    assert code == 0, output
    assert len(runner.calls) == 1
    calls = neon.commands("branches create")
    assert len(calls) == 1
    argv = calls[0]
    assert argv[: len(NPM_PREFIX)] == NPM_PREFIX
    assert argv[len(NPM_PREFIX) : len(NPM_PREFIX) + 2] == ["branches", "create"]
    assert flag(argv, "--project-id") == PROJECT
    assert flag(argv, "--parent") == PARENT_ID
    assert flag(argv, "--name") == f"ci-3-{RUN_ID}-{RUN_ATTEMPT}-{SHARD}"
    assert flag(argv, "--type") == "read_write"
    assert "--compute" in argv
    assert "--no-secrets" in argv
    assert flag(argv, "--expires-at") == EXPIRY
    assert "--schema-only" not in argv
    assert "--protected" not in argv
    assert flag(argv, "--output") == "json"
    assert flag(argv, "--analytics") == "false"
    assert flag(argv, "--color") == "false"
    # The API key travels in the Neon subprocess env, never in argv or output.
    assert API_KEY not in argv
    assert neon.calls[0][1]["NEON_API_KEY"] == API_KEY
    assert API_KEY not in output


def test_role_is_child_only_admin_and_secrets_never_reach_human_output(
    tmp_path: Path,
) -> None:
    env = base_env(tmp_path)
    neon = default_neon(env)
    runner = FakeRunner(
        0,
        (
            f"child dsn leaked here: {PLANTED_DSN}",
            f"raw password: {PASSWORD} encoded: {ENCODED}",
            "ordinary line",
        ),
    )
    code, output = run_helper(env, neon, runner)

    assert code == 0, output
    role_calls = neon.commands("roles create")
    assert len(role_calls) == 1
    argv = role_calls[0]
    assert argv[: len(NPM_PREFIX)] == NPM_PREFIX
    assert argv[len(NPM_PREFIX) : len(NPM_PREFIX) + 2] == ["roles", "create"]
    assert flag(argv, "--project-id") == PROJECT
    assert flag(argv, "--branch") == CHILD_ID
    assert flag(argv, "--name") == "longbox_ci"
    assert flag(argv, "--access") == "admin"
    assert API_KEY not in argv

    # Masks are registered for raw password, encoded password and the DSN.
    masks = {
        line[len("::add-mask::") :]
        for line in output.splitlines()
        if line.startswith("::add-mask::")
    }
    assert {PASSWORD, ENCODED, PLANTED_DSN} <= masks
    # No human-readable line carries any secret, and the planted lines were scrubbed.
    readable = "\n".join(human_lines(output))
    for secret in (PASSWORD, ENCODED, PLANTED_DSN, API_KEY):
        assert secret not in readable, secret
    assert "***" in readable
    assert "ordinary line" in readable


def test_pytest_child_environment_is_credential_free_and_preprovisioned(
    tmp_path: Path,
) -> None:
    env = base_env(tmp_path)
    neon = default_neon(env)
    runner = FakeRunner(0)
    code, output = run_helper(env, neon, runner)

    assert code == 0, output
    assert len(runner.calls) == 1
    argv, child = runner.calls[0]
    assert argv == ["python", "-m", "pytest", "-q"]
    for scrubbed in (
        "NEON_API_KEY",
        "DATABASE_URL",
        "LONGBOX_LIVE_DSN",
        "LONGBOX_TEST_ADMIN_DSN",
        "LONGBOX_TEST_REFRESH",
        "LONGBOX_TEST_DROP",
    ):
        assert scrubbed not in child, scrubbed
    assert child["LONGBOX_TEST_PREPROVISIONED"] == "1"
    assert child["LONGBOX_TEST_DSN"] == PLANTED_DSN
    assert child["LONGBOX_LIVE_HOST"] == PROD_HOST
    assert child["LONGBOX_LIVE_PORT"] == "5432"
    assert child["PATH"] == "/fake/path"
    joined = "\n".join(child.values())
    assert API_KEY not in joined
    assert OTHER_DSN not in joined


def test_direct_dsn_is_built_from_the_child_host_and_encoded_password() -> None:
    assert ci_neon.direct_dsn(CHILD_HOST, DATABASE, PASSWORD) == PLANTED_DSN
    assert ENCODED in PLANTED_DSN
    assert PASSWORD not in PLANTED_DSN


def test_active_probe_uses_exact_child_dsn_closes_before_runner(
    tmp_path: Path,
) -> None:
    env = base_env(tmp_path)
    neon = default_neon(env)
    events: list[str] = []
    connection = FakeConnection(events=events)
    fake_connect = FakeConnect([connection], events=events)

    def probe(dsn: str) -> None:
        ci_neon.probe_child_database(
            dsn,
            connect=fake_connect,
            clock=lambda: 0.0,
            sleep=lambda _: None,
        )

    runner = FakeRunner(0, events=events)
    code, output = run_helper(env, neon, runner, probe=probe)

    assert code == 0, output
    assert fake_connect.calls == [
        (PLANTED_DSN, ci_neon.PROBE_ATTEMPT_TIMEOUT_SECONDS)
    ]
    assert connection.statements == ["SELECT 1"]
    assert connection.closed is True
    assert events.index("close") < events.index("runner")
    assert len(runner.calls) == 1
    assert runner.calls[0][1]["LONGBOX_TEST_DSN"] == PLANTED_DSN
    assert "answered SELECT 1" in output


def test_connect_child_pins_bounded_statement_timeout_only_on_probe_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sentinel = object()
    recorded: list[tuple[str, dict[str, Any]]] = []

    class FakePsycopg:
        @staticmethod
        def connect(dsn: str, **kwargs: Any) -> object:
            recorded.append((dsn, kwargs))
            return sentinel

    monkeypatch.setitem(sys.modules, "psycopg", FakePsycopg)
    connection = ci_neon._connect_child(
        PLANTED_DSN, ci_neon.PROBE_ATTEMPT_TIMEOUT_SECONDS
    )

    assert connection is sentinel
    assert ci_neon.PROBE_ATTEMPT_TIMEOUT_SECONDS == 10
    assert ci_neon.PROBE_STATEMENT_TIMEOUT_MS == 10000
    assert recorded == [
        (
            PLANTED_DSN,
            {
                "connect_timeout": 10,
                "autocommit": True,
                "options": "-c statement_timeout=10000",
            },
        )
    ]

    # The short statement timeout belongs only to the probe connection; pytest
    # inherits the unchanged child DSN, so legitimate suite queries are not cut off.
    env = base_env(tmp_path)
    runner = FakeRunner(0)
    code, output = run_helper(env, default_neon(env), runner)
    assert code == 0, output
    assert len(runner.calls) == 1
    child_dsn = runner.calls[0][1]["LONGBOX_TEST_DSN"]
    assert child_dsn == PLANTED_DSN
    assert "statement_timeout" not in child_dsn
    assert "options" not in child_dsn


def test_probe_query_timeout_blocks_runner_closes_deletes_and_sanitizes(
    tmp_path: Path,
) -> None:
    env = base_env(tmp_path)
    neon = default_neon(env)
    runner = FakeRunner(0)
    events: list[str] = []
    planted = (
        f"canceling statement due to statement timeout for {PLANTED_DSN}"
        f" {PASSWORD} {ENCODED} key {API_KEY}"
        f" {UNREGISTERED_PASSWORD} {UNREGISTERED_DSN}"
    )
    first = FakeConnection(
        events=events, execute_error=RuntimeError(planted)
    )
    second = FakeConnection(
        events=events, execute_error=RuntimeError(planted)
    )
    fake_connect = FakeConnect([first, second], events=events)
    clock_now = [0.0]
    sleeps: list[float] = []

    def clock() -> float:
        return clock_now[0]

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock_now[0] += seconds

    def probe(dsn: str) -> None:
        ci_neon.probe_child_database(
            dsn,
            connect=fake_connect,
            clock=clock,
            sleep=sleep,
            deadline_seconds=5.0,
            attempt_timeout=2,
            retry_seconds=5.0,
        )

    code, output = run_helper(env, neon, runner, probe=probe)

    assert code == 1
    assert runner.calls == []
    deletes = neon.commands("branches delete")
    assert len(deletes) == 1 and CHILD_ID in deletes[0]
    assert len(neon.commands("branches list")) == 1
    assert fake_connect.calls == [(PLANTED_DSN, 2), (PLANTED_DSN, 2)]
    assert first.statements == ["SELECT 1"]
    assert second.statements == ["SELECT 1"]
    assert first.closed is True and second.closed is True
    assert events.count("close") == 2
    assert sleeps == [5.0]
    readable = "\n".join(human_lines(output))
    assert ci_neon.PROBE_ERROR in readable
    assert "canceling statement" not in readable
    for secret in (
        API_KEY,
        PASSWORD,
        ENCODED,
        PLANTED_DSN,
        UNREGISTERED_PASSWORD,
        UNREGISTERED_DSN,
    ):
        assert secret not in readable, secret
    for secret in (API_KEY, UNREGISTERED_PASSWORD, UNREGISTERED_DSN):
        assert secret not in output, secret


def test_probe_receives_only_the_child_dsn_never_production_or_other(
    tmp_path: Path,
) -> None:
    env = base_env(tmp_path)
    neon = default_neon(env)
    probe = FakeProbe()
    code, output = run_helper(env, neon, FakeRunner(0), probe=probe)

    assert code == 0, output
    assert probe.calls == [PLANTED_DSN]
    assert PROD_HOST not in probe.calls[0]
    assert OTHER_DSN not in probe.calls[0]
    assert CHILD_HOST in probe.calls[0]
    assert DATABASE in probe.calls[0]
    assert PASSWORD not in probe.calls[0]
    assert ENCODED in probe.calls[0]


def test_suspended_or_idle_response_fields_never_replace_the_active_probe(
    tmp_path: Path,
) -> None:
    env = base_env(tmp_path)
    payload = created_payload(BRANCH_NAME)
    payload["branch"]["current_state"] = "idle"
    payload["branch"]["suspended_at"] = "2026-12-19T12:01:00Z"
    payload["endpoints"][1]["current_state"] = "idle"
    payload["endpoints"][1]["suspended_at"] = "2026-12-19T12:05:00Z"

    # Idle/suspended fields are not trusted as a bypass: the active probe still
    # decides, and a probe failure blocks pytest.
    ok_probe = FakeProbe()
    ok_runner = FakeRunner(0)
    neon = default_neon(env, **{"branches create": payload})
    code, output = run_helper(env, neon, ok_runner, probe=ok_probe)
    assert code == 0, output
    assert ok_probe.calls == [PLANTED_DSN]
    assert len(ok_runner.calls) == 1

    failing_probe = FakeProbe(RuntimeError("still suspended"))
    failing_runner = FakeRunner(0)
    failing_neon = default_neon(env, **{"branches create": payload})
    code, output = run_helper(
        env, failing_neon, failing_runner, probe=failing_probe
    )
    assert code == 1
    assert failing_probe.calls == [PLANTED_DSN]
    assert failing_runner.calls == []
    deletes = failing_neon.commands("branches delete")
    assert len(deletes) == 1 and CHILD_ID in deletes[0]
    assert ci_neon.PROBE_ERROR in output


def test_probe_failure_blocks_runner_and_deletes_child_with_sanitized_error(
    tmp_path: Path,
) -> None:
    env = base_env(tmp_path)
    neon = default_neon(env)
    runner = FakeRunner(0)
    planted = (
        f"connect failed for {PLANTED_DSN} {PASSWORD} {ENCODED} key {API_KEY}"
        f" {UNREGISTERED_PASSWORD} {UNREGISTERED_DSN}"
    )
    probe = FakeProbe(RuntimeError(planted))
    code, output = run_helper(env, neon, runner, probe=probe)

    assert code == 1
    assert probe.calls == [PLANTED_DSN]
    assert runner.calls == []
    deletes = neon.commands("branches delete")
    assert len(deletes) == 1 and CHILD_ID in deletes[0]
    readable = "\n".join(human_lines(output))
    assert ci_neon.PROBE_ERROR in readable
    assert "connect failed" not in readable
    for secret in (
        API_KEY,
        PASSWORD,
        ENCODED,
        PLANTED_DSN,
        UNREGISTERED_PASSWORD,
        UNREGISTERED_DSN,
    ):
        assert secret not in readable, secret
    for secret in (API_KEY, UNREGISTERED_PASSWORD, UNREGISTERED_DSN):
        assert secret not in output, secret


def test_probe_timeout_is_bounded_blocks_runner_and_sanitizes(
    tmp_path: Path,
) -> None:
    env = base_env(tmp_path)
    neon = default_neon(env)
    runner = FakeRunner(0)
    clock_now = [0.0]
    sleeps: list[float] = []
    planted = (
        f"timeout for {PLANTED_DSN} {PASSWORD} {ENCODED} key {API_KEY}"
        f" {UNREGISTERED_PASSWORD} {UNREGISTERED_DSN}"
    )
    fake_connect = FakeConnect([RuntimeError(planted)])

    def clock() -> float:
        return clock_now[0]

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock_now[0] += seconds

    def probe(dsn: str) -> None:
        ci_neon.probe_child_database(
            dsn,
            connect=fake_connect,
            clock=clock,
            sleep=sleep,
            deadline_seconds=5.0,
            attempt_timeout=2,
            retry_seconds=2.0,
        )

    code, output = run_helper(env, neon, runner, probe=probe)

    assert code == 1
    assert runner.calls == []
    deletes = neon.commands("branches delete")
    assert len(deletes) == 1 and CHILD_ID in deletes[0]
    assert 2 <= len(fake_connect.calls) <= 4
    assert all(dsn == PLANTED_DSN for dsn, _ in fake_connect.calls)
    assert all(timeout == 2 for _, timeout in fake_connect.calls)
    assert sleeps and all(0 < seconds <= 2.0 for seconds in sleeps)
    assert clock_now[0] >= 5.0
    readable = "\n".join(human_lines(output))
    assert ci_neon.PROBE_ERROR in readable
    for secret in (
        API_KEY,
        PASSWORD,
        ENCODED,
        PLANTED_DSN,
        UNREGISTERED_PASSWORD,
        UNREGISTERED_DSN,
    ):
        assert secret not in readable, secret
    for secret in (API_KEY, UNREGISTERED_PASSWORD, UNREGISTERED_DSN):
        assert secret not in output, secret


def test_probe_retries_until_wakeup_then_closes_successful_connection() -> None:
    events: list[str] = []
    connection = FakeConnection(events=events)
    fake_connect = FakeConnect(
        [RuntimeError(f"waking {PLANTED_DSN} {UNREGISTERED_PASSWORD}"), connection],
        events=events,
    )
    sleeps: list[float] = []

    ci_neon.probe_child_database(
        PLANTED_DSN,
        connect=fake_connect,
        clock=lambda: 0.0,
        sleep=sleeps.append,
        deadline_seconds=5.0,
        attempt_timeout=3,
        retry_seconds=1.5,
    )

    assert fake_connect.calls == [(PLANTED_DSN, 3), (PLANTED_DSN, 3)]
    assert sleeps == [1.5]
    assert connection.statements == ["SELECT 1"]
    assert connection.closed is True


def test_probe_wrong_result_fails_closed_with_fixed_label_and_closes() -> None:
    events: list[str] = []
    connection = FakeConnection(row=(0,), events=events)
    fake_connect = FakeConnect([connection], events=events)
    clock_now = [0.0]

    def clock() -> float:
        return clock_now[0]

    def sleep(seconds: float) -> None:
        clock_now[0] += seconds

    with pytest.raises(ci_neon.NeonError) as excinfo:
        ci_neon.probe_child_database(
            PLANTED_DSN,
            connect=fake_connect,
            clock=clock,
            sleep=sleep,
            deadline_seconds=1.0,
            retry_seconds=1.0,
        )
    assert str(excinfo.value) == ci_neon.PROBE_ERROR
    assert connection.closed is True
    assert len(fake_connect.calls) == 2


def test_probe_raw_connection_error_is_never_propagated() -> None:
    planted = (
        f"connect failed for {PLANTED_DSN} {PASSWORD} {ENCODED} key {API_KEY}"
        f" {UNREGISTERED_PASSWORD} {UNREGISTERED_DSN}"
    )
    fake_connect = FakeConnect([RuntimeError(planted)])
    clock_now = [0.0]

    def clock() -> float:
        return clock_now[0]

    def sleep(seconds: float) -> None:
        clock_now[0] += seconds

    with pytest.raises(ci_neon.NeonError) as excinfo:
        ci_neon.probe_child_database(
            PLANTED_DSN,
            connect=fake_connect,
            clock=clock,
            sleep=sleep,
            deadline_seconds=1.0,
            retry_seconds=1.0,
        )
    assert str(excinfo.value) == ci_neon.PROBE_ERROR
    for secret in (
        API_KEY,
        PASSWORD,
        ENCODED,
        PLANTED_DSN,
        UNREGISTERED_PASSWORD,
        UNREGISTERED_DSN,
    ):
        assert secret not in str(excinfo.value), secret


def test_unique_run_attempt_and_shard_names(tmp_path: Path) -> None:
    names: list[str] = []
    child_dsns: set[str] = set()
    for shard in ("1", "2"):
        for attempt in ("1", "2"):
            env = base_env(
                tmp_path,
                GITHUB_RUN_ATTEMPT=attempt,
                GITHUB_RUN_ID="12345678901",
                LONGBOX_CI_SHARD=shard,
            )
            neon = default_neon(env)
            runner = FakeRunner(0)
            code, output = run_helper(env, neon, runner)
            assert code == 0, output
            names.append(flag(neon.commands("branches create")[0], "--name"))
            assert len(runner.calls) == 1
            child_dsns.add(runner.calls[0][1]["LONGBOX_TEST_DSN"])
    assert names == [
        "ci-3-12345678901-1-1",
        "ci-3-12345678901-2-1",
        "ci-3-12345678901-1-2",
        "ci-3-12345678901-2-2",
    ]
    assert len(set(names)) == 4
    assert child_dsns == {PLANTED_DSN}
    other_run = base_env(
        tmp_path,
        GITHUB_RUN_ID="99999999999",
        GITHUB_RUN_ATTEMPT="1",
        LONGBOX_CI_SHARD="2",
    )
    config = ci_neon.ProvisionConfig.from_env(other_run)
    assert config.branch_name == "ci-3-99999999999-1-2"


def test_deletes_branch_after_test_failure(tmp_path: Path) -> None:
    env = base_env(tmp_path)
    neon = default_neon(env)
    code, output = run_helper(env, neon, FakeRunner(3, ("a failing test",)))
    assert code == 3, output
    deletes = neon.commands("branches delete")
    assert len(deletes) == 1
    assert deletes[0][: len(NPM_PREFIX)] == NPM_PREFIX
    assert flag(deletes[0], "--project-id") == PROJECT
    assert CHILD_ID in deletes[0]
    assert "deleted disposable branch" in output


def test_deletes_branch_after_role_failure_and_scrubs_api_key(
    tmp_path: Path,
) -> None:
    env = base_env(tmp_path)
    neon = default_neon(
        env,
        **{"roles create": ci_neon.Executed(1, "", f"role create refused with key {API_KEY}")},
    )
    runner = FakeRunner(0)
    code, output = run_helper(env, neon, runner)

    assert code == 1
    assert runner.calls == [], "tests never start without the child-only role"
    deletes = neon.commands("branches delete")
    assert len(deletes) == 1 and CHILD_ID in deletes[0]
    assert "neon roles create failed" in output
    assert API_KEY not in output
    assert PASSWORD not in output


def test_deletes_branch_when_create_returns_connection_uris_despite_no_secrets(
    tmp_path: Path,
) -> None:
    env = base_env(tmp_path)
    name = f"ci-3-{RUN_ID}-{RUN_ATTEMPT}-{SHARD}"
    leaky = created_payload(
        name, connection_uris=[{"connection_uri": PLANTED_DSN}]
    )
    neon = default_neon(env, **{"branches create": leaky})
    runner = FakeRunner(0)
    code, output = run_helper(env, neon, runner)

    assert code == 1
    assert runner.calls == []
    assert len(neon.commands("branches delete")) == 1
    assert "despite --no-secrets" in output
    assert PLANTED_DSN not in "\n".join(human_lines(output))
    assert PASSWORD not in output


def test_branch_create_failure_makes_no_delete_call(tmp_path: Path) -> None:
    env = base_env(tmp_path)
    neon = default_neon(
        env,
        **{"branches create": ci_neon.Executed(1, "", f"create failed for {API_KEY}")},
    )
    runner = FakeRunner(0)
    code, output = run_helper(env, neon, runner)

    assert code == 1
    assert runner.calls == []
    assert neon.commands("branches delete") == []
    assert "neon branches create failed" in output
    assert API_KEY not in output


def test_delete_failure_after_passing_tests_fails_the_run(tmp_path: Path) -> None:
    env = base_env(tmp_path)
    neon = default_neon(
        env,
        **{"branches delete": ci_neon.Executed(1, "", f"delete failed {API_KEY} {PASSWORD}")},
    )
    code, output = run_helper(env, neon, FakeRunner(0))

    assert code == 1, "a branch left behind must fail the run even when tests passed"
    assert "could not delete disposable branch" in output
    readable = "\n".join(human_lines(output))
    assert API_KEY not in readable
    assert PASSWORD not in readable


def test_child_endpoint_on_the_production_host_is_refused_before_tests(
    tmp_path: Path,
) -> None:
    env = base_env(tmp_path)
    name = f"ci-3-{RUN_ID}-{RUN_ATTEMPT}-{SHARD}"
    neon = default_neon(env, **{"branches create": created_payload(name, PROD_HOST)})
    runner = FakeRunner(0)
    probe = FakeProbe()
    code, output = run_helper(env, neon, runner, probe=probe)

    assert code == 1
    assert runner.calls == [], "no test may run against the production host"
    assert probe.calls == [], "never probe the production host"
    assert len(neon.commands("branches delete")) == 1
    assert "production host" in output
    assert PASSWORD not in output
    assert PLANTED_DSN not in output


@pytest.mark.parametrize(
    ("label", "payload"),
    BROKEN_PAYLOADS,
    ids=[label for label, _ in BROKEN_PAYLOADS],
)
def test_branch_create_payload_must_prove_every_safety_field(
    tmp_path: Path, label: str, payload: dict[str, Any]
) -> None:
    env = base_env(tmp_path)
    neon = default_neon(env, **{"branches create": payload})
    runner = FakeRunner(0)
    code, output = run_helper(env, neon, runner)

    assert code == 1, (label, output)
    assert runner.calls == [], label
    assert "error:" in output, label
    # The safe listing finds the healthy child under the expected name and deletes it.
    deletes = neon.commands("branches delete")
    assert len(deletes) == 1, label
    assert CHILD_ID in deletes[0], label


def test_parse_created_branch_rejects_the_parent_id_directly() -> None:
    payload = created_payload(BRANCH_NAME)
    payload["branch"]["id"] = PARENT_ID
    with pytest.raises(ci_neon.NeonError, match="parent branch id"):
        ci_neon.parse_created_branch(payload, BRANCH_NAME, PARENT_ID, EXPIRY)


@pytest.mark.parametrize(
    "bad_name",
    [
        f"ci-2-{RUN_ID}-{RUN_ATTEMPT}-{SHARD}",
        f"ci-3-{RUN_ID}-{RUN_ATTEMPT}-2",
        f"ci-3-{RUN_ID}-{RUN_ATTEMPT}-3",
        f"ci-3-99999999999-{RUN_ATTEMPT}-{SHARD}",
        "static-branch",
    ],
    ids=["old-ci2", "sibling-shard", "shard-three", "other-run", "static"],
)
def test_create_refuses_other_shard_run_or_non_ci3_branch_names(
    tmp_path: Path, bad_name: str
) -> None:
    env = base_env(tmp_path)
    payload = created_payload(bad_name)
    neon = default_neon(
        env,
        **{
            "branches create": payload,
            "branches list": [listed_branch(bad_name)],
        },
    )
    runner = FakeRunner(0)
    code, output = run_helper(env, neon, runner)
    assert code == 1, (bad_name, output)
    assert runner.calls == [], "tests never run when create names another branch"
    assert neon.commands("branches delete") == [], "never delete another branch"
    assert "error:" in output
    for secret in (API_KEY, PASSWORD, PLANTED_DSN):
        assert secret not in output


@pytest.mark.parametrize(
    ("label", "payload", "listing"),
    [
        (
            "parent-id",
            {**created_payload(BRANCH_NAME), "branch": {
                **created_payload(BRANCH_NAME)["branch"], "id": PARENT_ID
            }},
            [listed_branch(BRANCH_NAME, branch_id=PARENT_ID)],
        ),
        (
            "default-true",
            {**created_payload(BRANCH_NAME), "branch": {
                **created_payload(BRANCH_NAME)["branch"], "default": True
            }},
            [listed_branch(BRANCH_NAME, default=True)],
        ),
        (
            "wrong-parent-id",
            {**created_payload(BRANCH_NAME), "branch": {
                **created_payload(BRANCH_NAME)["branch"], "parent_id": OTHER_ID
            }},
            [listed_branch(BRANCH_NAME, parent_id=OTHER_ID)],
        ),
    ],
    ids=["parent-id", "default-true", "wrong-parent-id"],
)
def test_driver_reproduced_bad_create_payloads_never_delete_or_run_tests(
    tmp_path: Path,
    label: str,
    payload: dict[str, Any],
    listing: list[dict[str, Any]],
) -> None:
    env = base_env(tmp_path)
    neon = default_neon(
        env,
        **{"branches create": payload, "branches list": listing},
    )
    runner = FakeRunner(0)
    code, output = run_helper(env, neon, runner)

    assert code == 1, (label, output)
    assert runner.calls == [], label
    assert neon.commands("branches delete") == [], label
    assert "deleted disposable branch" not in output, label
    for secret in (API_KEY, PASSWORD, PLANTED_DSN):
        assert secret not in output, label


def test_role_payload_must_be_child_only_admin_role(tmp_path: Path) -> None:
    env = base_env(tmp_path)
    missing_branch = role_payload()
    del missing_branch["branch_id"]
    bad_roles = [
        (role_payload(password=""), "returned no password"),
        (role_payload(name="neondb_owner"), "expected 'longbox_ci'"),
        (role_payload(branch_id=PARENT_ID), "did not prove the role is on the child branch"),
        (role_payload(branch_id=""), "did not prove the role is on the child branch"),
        (role_payload(branch_id=None), "did not prove the role is on the child branch"),
        (missing_branch, "did not prove the role is on the child branch"),
        ({"operations": []}, "expected 'longbox_ci'"),
    ]
    for bad, expected in bad_roles:
        neon = default_neon(env, **{"roles create": bad})
        runner = FakeRunner(0)
        code, output = run_helper(env, neon, runner)
        assert code == 1
        assert runner.calls == []
        assert len(neon.commands("branches delete")) == 1
        assert "neon roles create" in output
        assert expected in output


def test_github_output_carries_only_non_secret_branch_id_and_name(
    tmp_path: Path,
) -> None:
    env = base_env(tmp_path)
    neon = default_neon(env)
    code, output = run_helper(env, neon, FakeRunner(0))
    assert code == 0, output
    written = Path(env["GITHUB_OUTPUT"]).read_text(encoding="utf-8")
    assert written == (
        f"branch_name=ci-3-{RUN_ID}-{RUN_ATTEMPT}-{SHARD}\n"
        f"branch_id={CHILD_ID}\n"
    )
    for secret in (API_KEY, PASSWORD, ENCODED, PLANTED_DSN):
        assert secret not in written


def test_malformed_create_records_outputs_and_always_cleanup_can_delete(
    tmp_path: Path,
) -> None:
    env = base_env(tmp_path)
    malformed = created_payload(BRANCH_NAME)
    malformed["branch"].pop("expires_at")
    healthy = listed_branch(BRANCH_NAME)
    provision_neon = default_neon(
        env,
        **{
            "branches create": malformed,
            "branches list": [healthy],
            "branches delete": ci_neon.Executed(
                1, "", f"delete failed with {UNREGISTERED_PASSWORD} {UNREGISTERED_DSN}"
            ),
        },
    )
    runner = FakeRunner(0)
    code, output = run_helper(env, provision_neon, runner)

    assert code == 1, output
    assert runner.calls == []
    assert len(provision_neon.commands("branches delete")) == 1
    assert "could not delete disposable branch" in output
    readable = "\n".join(human_lines(output))
    assert UNREGISTERED_PASSWORD not in readable
    assert UNREGISTERED_DSN not in readable
    written = Path(env["GITHUB_OUTPUT"]).read_text(encoding="utf-8")
    assert written == f"branch_name={BRANCH_NAME}\nbranch_id={CHILD_ID}\n"

    # The always() cleanup has no step outputs at all, derives the deterministic
    # name from GitHub's default run environment, lists, finds and deletes safely.
    always_env = {
        "NEON_API_KEY": API_KEY,
        "NEON_PROJECT_ID": PROJECT,
        "NEON_PARENT_BRANCH_ID": PARENT_ID,
        "GITHUB_RUN_ID": RUN_ID,
        "GITHUB_RUN_ATTEMPT": RUN_ATTEMPT,
        "LONGBOX_CI_SHARD": SHARD,
    }
    cleanup_neon = FakeNeon(
        {
            "branches list": [healthy],
            "branches delete": {"id": CHILD_ID, "name": BRANCH_NAME},
        }
    )
    cleanup_code, cleanup_output = run_cleanup(always_env, cleanup_neon)
    assert cleanup_code == 0, cleanup_output
    deletes = cleanup_neon.commands("branches delete")
    assert len(deletes) == 1 and CHILD_ID in deletes[0]
    assert "deleted disposable branch" in cleanup_output


def test_neon_stderr_is_never_emitted_even_for_unregistered_secrets(
    tmp_path: Path,
) -> None:
    env = base_env(tmp_path)
    leaked_stderr = f"stderr {UNREGISTERED_PASSWORD} {UNREGISTERED_DSN}"
    scenarios: list[tuple[str, dict[str, Any], int]] = [
        (
            "create",
            {
                "branches create": ci_neon.Executed(1, "", leaked_stderr),
            },
            1,
        ),
        (
            "role",
            {
                "roles create": ci_neon.Executed(1, "", leaked_stderr),
            },
            1,
        ),
        (
            "finally-list",
            {
                "roles create": ci_neon.Executed(1, "", "role failed"),
                "branches list": ci_neon.Executed(1, "", leaked_stderr),
            },
            1,
        ),
        (
            "finally-delete",
            {
                "roles create": ci_neon.Executed(1, "", "role failed"),
                "branches delete": ci_neon.Executed(1, "", leaked_stderr),
            },
            1,
        ),
    ]
    for label, overrides, expected_code in scenarios:
        neon = default_neon(env, **overrides)
        code, output = run_helper(env, neon, FakeRunner(0))
        assert code == expected_code, (label, output)
        assert UNREGISTERED_PASSWORD not in output, label
        assert UNREGISTERED_DSN not in output, label

    for action, response in (
        ("list", ci_neon.Executed(1, "", leaked_stderr)),
        (
            "delete",
            {
                "branches list": [listed_branch(BRANCH_NAME)],
                "branches delete": ci_neon.Executed(1, "", leaked_stderr),
            },
        ),
    ):
        if action == "list":
            neon = FakeNeon({"branches list": response})
        else:
            neon = FakeNeon(response)
        code, output = run_cleanup(cleanup_env(tmp_path), neon)
        assert code == 1, (action, output)
        assert UNREGISTERED_PASSWORD not in output, action
        assert UNREGISTERED_DSN not in output, action


def test_helper_finally_and_cleanup_share_the_one_safeguarded_deletion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, str | None]] = []
    original = ci_neon.safely_delete_branch

    def spy(*args: Any, **kwargs: Any) -> str | None:
        calls.append((args[2], args[3]))
        return original(*args, **kwargs)

    monkeypatch.setattr(ci_neon, "safely_delete_branch", spy)
    env = base_env(tmp_path)
    code, output = run_helper(env, default_neon(env), FakeRunner(0))
    assert code == 0, output
    cleanup_neon = FakeNeon(
        {
            "branches list": [listed_branch(BRANCH_NAME)],
            "branches delete": {"id": CHILD_ID, "name": BRANCH_NAME},
        }
    )
    cleanup_code, cleanup_output = run_cleanup(cleanup_env(tmp_path), cleanup_neon)
    assert cleanup_code == 0, cleanup_output
    assert calls == [(BRANCH_NAME, CHILD_ID), (BRANCH_NAME, CHILD_ID)]


def test_missing_or_invalid_settings_fail_closed(tmp_path: Path) -> None:
    required = [
        "NEON_API_KEY",
        "NEON_PROJECT_ID",
        "NEON_PARENT_BRANCH",
        "NEON_PARENT_BRANCH_ID",
        "NEON_DATABASE",
        "NEON_PRODUCTION_HOST",
        "GITHUB_RUN_ID",
        "GITHUB_RUN_ATTEMPT",
        "LONGBOX_CI_SHARD",
    ]
    for name in required:
        env = base_env(tmp_path)
        del env[name]
        neon = default_neon(base_env(tmp_path))
        runner = FakeRunner(0)
        code, output = run_helper(env, neon, runner)
        assert code == 2, name
        assert name in output
        assert neon.calls == [], f"{name} missing must not reach Neon"
        assert runner.calls == []
    for name, value in (
        ("GITHUB_RUN_ID", "abc"),
        ("LONGBOX_UNUSED", ""),
        ("NEON_PRODUCTION_PORT", "not-a-port"),
        ("NEON_PARENT_BRANCH_ID", "production"),
        ("LONGBOX_CI_SHARD", "0"),
        ("LONGBOX_CI_SHARD", "3"),
        ("LONGBOX_CI_SHARD", "01"),
        ("LONGBOX_CI_SHARD", "abc"),
        ("LONGBOX_CI_SHARD", "1.0"),
    ):
        env = base_env(tmp_path, **{name: value})
        neon = default_neon(base_env(tmp_path))
        code, output = run_helper(env, neon, FakeRunner(0))
        if name == "LONGBOX_UNUSED":
            assert code == 0
        else:
            assert code == 2, (name, value)
            assert neon.calls == []


def test_run_without_a_command_fails_before_neon(tmp_path: Path) -> None:
    env = base_env(tmp_path)
    neon = default_neon(env)
    out = io.StringIO()
    for argv in (["run"], ["run", "--"]):
        code = ci_neon.main(argv, execute=neon, runner=FakeRunner(0), out=out, env=env)
        assert code == 2
    assert neon.calls == []


def cleanup_env(tmp_path: Path, **overrides: str) -> dict[str, str]:
    env = {
        "NEON_API_KEY": API_KEY,
        "NEON_PROJECT_ID": PROJECT,
        "NEON_PARENT_BRANCH_ID": PARENT_ID,
        "LONGBOX_CI_BRANCH_ID": CHILD_ID,
        "LONGBOX_CI_BRANCH_NAME": BRANCH_NAME,
        "LONGBOX_CI_SHARD": SHARD,
    }
    env.update(overrides)
    return env


def run_cleanup(env: dict[str, str], neon: FakeNeon) -> tuple[int, str]:
    out = io.StringIO()
    code = ci_neon.main(["cleanup"], execute=neon, runner=FakeRunner(0), out=out, env=env)
    return code, out.getvalue()


def test_cleanup_deletes_the_recorded_ci3_branch_and_is_idempotent(
    tmp_path: Path,
) -> None:
    name = BRANCH_NAME
    parent = {"id": PARENT_ID, "name": "production", "default": True, "protected": False}
    listing = [parent, listed_branch(name)]
    neon = FakeNeon(
        {
            "branches list": listing,
            "branches delete": {"id": CHILD_ID, "name": name},
        }
    )
    code, output = run_cleanup(cleanup_env(tmp_path), neon)
    assert code == 0, output
    deletes = neon.commands("branches delete")
    assert len(deletes) == 1
    assert deletes[0][: len(NPM_PREFIX)] == NPM_PREFIX
    assert "delete" in deletes[0] and CHILD_ID in deletes[0]
    assert flag(deletes[0], "--project-id") == PROJECT
    assert "deleted disposable branch" in output
    assert API_KEY not in output

    # Second cleanup: the branch is gone from the listing, so this is a no-op.
    gone = FakeNeon({"branches list": [parent]})
    code, output = run_cleanup(cleanup_env(tmp_path), gone)
    assert code == 0
    assert gone.commands("branches delete") == []
    assert "already gone" in output


def test_cleanup_without_recorded_branch_does_nothing(tmp_path: Path) -> None:
    env = cleanup_env(tmp_path, LONGBOX_CI_BRANCH_ID="", LONGBOX_CI_BRANCH_NAME="")
    neon = FakeNeon({})
    code, output = run_cleanup(env, neon)
    assert code == 0
    assert neon.calls == []
    assert "nothing to delete" in output


def test_cleanup_derives_the_branch_name_from_github_run_env(
    tmp_path: Path,
) -> None:
    name = f"ci-3-{RUN_ID}-{RUN_ATTEMPT}-2"
    sibling = listed_branch(f"ci-3-{RUN_ID}-{RUN_ATTEMPT}-1", branch_id=OTHER_ID)
    env = cleanup_env(
        tmp_path,
        LONGBOX_CI_BRANCH_ID="",
        LONGBOX_CI_BRANCH_NAME="",
        GITHUB_RUN_ID=RUN_ID,
        GITHUB_RUN_ATTEMPT=RUN_ATTEMPT,
        LONGBOX_CI_SHARD="2",
    )
    neon = FakeNeon(
        {
            "branches list": [sibling, listed_branch(name)],
            "branches delete": {"id": CHILD_ID, "name": name},
        }
    )
    code, output = run_cleanup(env, neon)
    assert code == 0, output
    deletes = neon.commands("branches delete")
    assert len(deletes) == 1
    assert CHILD_ID in deletes[0]
    assert OTHER_ID not in deletes[0], "never delete the sibling shard's branch"
    assert "deleted disposable branch" in output


def test_cleanup_requires_valid_shard_identity(tmp_path: Path) -> None:
    missing = cleanup_env(tmp_path)
    del missing["LONGBOX_CI_SHARD"]
    for env in [
        missing,
        cleanup_env(tmp_path, LONGBOX_CI_SHARD=""),
        cleanup_env(tmp_path, LONGBOX_CI_SHARD="0"),
        cleanup_env(tmp_path, LONGBOX_CI_SHARD="3"),
        cleanup_env(tmp_path, LONGBOX_CI_SHARD="01"),
        cleanup_env(tmp_path, LONGBOX_CI_SHARD="abc"),
    ]:
        neon = FakeNeon({})
        code, output = run_cleanup(env, neon)
        assert code == 2, output
        assert "LONGBOX_CI_SHARD" in output
        assert neon.calls == []


def test_cleanup_refuses_recorded_suffix_mismatch_without_run_env(
    tmp_path: Path,
) -> None:
    mismatched = f"ci-3-{RUN_ID}-{RUN_ATTEMPT}-2"
    env = cleanup_env(
        tmp_path,
        LONGBOX_CI_BRANCH_NAME=mismatched,
        LONGBOX_CI_SHARD="1",
    )
    with pytest.raises(ci_neon.NeonError, match="shard does not match"):
        ci_neon.CleanupConfig.from_env(env)
    neon = FakeNeon({})
    code, output = run_cleanup(env, neon)
    assert code == 2
    assert "shard does not match" in output
    assert neon.calls == []


def test_cleanup_refuses_mismatched_output_name_against_run_env(
    tmp_path: Path,
) -> None:
    env = cleanup_env(
        tmp_path,
        LONGBOX_CI_BRANCH_NAME=f"ci-3-{RUN_ID}-{RUN_ATTEMPT}-2",
        GITHUB_RUN_ID=RUN_ID,
        GITHUB_RUN_ATTEMPT=RUN_ATTEMPT,
        LONGBOX_CI_SHARD="1",
    )
    neon = FakeNeon({})
    code, output = run_cleanup(env, neon)
    assert code == 2
    assert "does not match this run's branch" in output
    assert neon.calls == []


def test_cleanup_refuses_the_parent_and_any_non_ci3_branch(tmp_path: Path) -> None:
    # Recorded branch id is the parent: refused before any Neon call.
    neon = FakeNeon({})
    code, output = run_cleanup(
        cleanup_env(tmp_path, LONGBOX_CI_BRANCH_ID=PARENT_ID, LONGBOX_CI_BRANCH_NAME=""),
        neon,
    )
    assert code == 2
    assert "refusing to delete the parent branch" in output
    assert neon.calls == []

    # A branch id that resolves to a non-ci-3 name is refused after listing.
    name = BRANCH_NAME
    neon = FakeNeon(
        {
            "branches list": [
                {"id": PARENT_ID, "name": "production", "default": True},
                {
                    "id": OTHER_ID,
                    "name": "some-feature-branch",
                    "parent_id": PARENT_ID,
                    "default": False,
                    "protected": False,
                },
            ],
            "branches delete": {"id": OTHER_ID, "name": "some-feature-branch"},
        }
    )
    code, output = run_cleanup(
        cleanup_env(
            tmp_path,
            LONGBOX_CI_BRANCH_ID=OTHER_ID,
            LONGBOX_CI_BRANCH_NAME=name,
        ),
        neon,
    )
    assert code == 1
    assert neon.commands("branches delete") == []
    assert "not a ci-3 disposable branch" in output

    # Old ci-2 names and malformed ci-3 shard suffixes are refused too.
    for bad in (
        f"ci-2-{RUN_ID}-{RUN_ATTEMPT}-1",
        f"ci-3-{RUN_ID}-{RUN_ATTEMPT}-3",
    ):
        neon = FakeNeon(
            {
                "branches list": [listed_branch(bad, branch_id=OTHER_ID)],
            }
        )
        code, output = run_cleanup(
            cleanup_env(
                tmp_path,
                LONGBOX_CI_BRANCH_ID=OTHER_ID,
                LONGBOX_CI_BRANCH_NAME=bad,
            ),
            neon,
        )
        assert code in (1, 2), (bad, output)
        assert neon.commands("branches delete") == []

    # A listed entry with the parent id is refused even if its name looks disposable.
    neon = FakeNeon(
        {
            "branches list": [listed_branch(name, branch_id=PARENT_ID)],
        }
    )
    code, output = run_cleanup(
        cleanup_env(
            tmp_path, LONGBOX_CI_BRANCH_ID="", LONGBOX_CI_BRANCH_NAME=name
        ),
        neon,
    )
    assert code == 1
    assert neon.commands("branches delete") == []
    assert "refusing to delete the parent branch" in output

    # A recorded parent id is also refused at config validation before listing.
    neon = FakeNeon({})
    code, output = run_cleanup(
        cleanup_env(tmp_path, LONGBOX_CI_BRANCH_ID=PARENT_ID),
        neon,
    )
    assert code == 2
    assert "refusing to delete the parent branch" in output
    assert neon.calls == []

    # A listed ci-3 branch under another name (the sibling shard) is refused.
    neon = FakeNeon(
        {
            "branches list": [listed_branch(f"ci-3-{RUN_ID}-{RUN_ATTEMPT}-2")],
        }
    )
    code, output = run_cleanup(
        cleanup_env(
            tmp_path,
            LONGBOX_CI_BRANCH_ID=CHILD_ID,
            LONGBOX_CI_BRANCH_NAME=name,
        ),
        neon,
    )
    assert code == 1
    assert neon.commands("branches delete") == []
    assert "recorded name" in output


def test_cleanup_never_deletes_sibling_or_other_run_branches_when_unrecorded(
    tmp_path: Path,
) -> None:
    name = BRANCH_NAME
    listing = [
        {"id": PARENT_ID, "name": "production", "default": True},
        listed_branch(f"ci-3-{RUN_ID}-{RUN_ATTEMPT}-2", branch_id=OTHER_ID),
        listed_branch(f"ci-3-99999999999-{RUN_ATTEMPT}-{SHARD}"),
    ]
    neon = FakeNeon({"branches list": listing})
    code, output = run_cleanup(
        cleanup_env(
            tmp_path,
            LONGBOX_CI_BRANCH_ID="",
            LONGBOX_CI_BRANCH_NAME="",
            GITHUB_RUN_ID=RUN_ID,
            GITHUB_RUN_ATTEMPT=RUN_ATTEMPT,
            LONGBOX_CI_SHARD=SHARD,
        ),
        neon,
    )
    assert code == 0, output
    assert neon.commands("branches delete") == []
    assert "already gone" in output
    assert name not in output


@pytest.mark.parametrize(
    "entry",
    [
        listed_branch(BRANCH_NAME, default=True),
        listed_branch(BRANCH_NAME, protected=True),
        listed_branch(BRANCH_NAME, parent_id=OTHER_ID),
        {k: v for k, v in listed_branch(BRANCH_NAME).items() if k != "default"},
        {k: v for k, v in listed_branch(BRANCH_NAME).items() if k != "protected"},
        {k: v for k, v in listed_branch(BRANCH_NAME).items() if k != "parent_id"},
    ],
    ids=[
        "default-true",
        "protected-true",
        "wrong-parent",
        "default-missing",
        "protected-missing",
        "parent-missing",
    ],
)
def test_cleanup_refuses_to_delete_when_identity_is_not_proven(
    tmp_path: Path, entry: dict[str, Any]
) -> None:
    neon = FakeNeon({"branches list": [entry]})
    code, output = run_cleanup(cleanup_env(tmp_path), neon)
    assert code == 1, output
    assert neon.commands("branches delete") == []
    assert "error:" in output


def test_cleanup_refuses_when_recorded_id_resolves_to_another_name(
    tmp_path: Path,
) -> None:
    neon = FakeNeon({"branches list": [listed_branch(BRANCH_NAME, branch_id=OTHER_ID)]})
    code, output = run_cleanup(cleanup_env(tmp_path), neon)
    assert code == 1
    assert neon.commands("branches delete") == []
    assert "another id" in output


def test_cleanup_failure_reports_a_sanitized_error(tmp_path: Path) -> None:
    neon = FakeNeon(
        {
            "branches list": ci_neon.Executed(1, "", f"list refused for key {API_KEY}"),
        }
    )
    code, output = run_cleanup(cleanup_env(tmp_path), neon)
    assert code == 1
    assert "neon branches list failed" in output
    assert API_KEY not in output


def test_cleanup_without_branch_id_uses_the_recorded_name(tmp_path: Path) -> None:
    name = BRANCH_NAME
    neon = FakeNeon(
        {
            "branches list": [listed_branch(name)],
            "branches delete": {"id": CHILD_ID, "name": name},
        }
    )
    code, output = run_cleanup(
        cleanup_env(tmp_path, LONGBOX_CI_BRANCH_ID="", LONGBOX_CI_BRANCH_NAME=name),
        neon,
    )
    assert code == 0, output
    deletes = neon.commands("branches delete")
    assert len(deletes) == 1 and CHILD_ID in deletes[0]
