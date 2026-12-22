#!/usr/bin/env python3
"""CI-3: run one shard of the full pytest suite on a disposable Neon branch.

    python scripts/ci_neon.py run -- python scripts/ci_shard.py run --shard 1 -- python -m pytest -q --durations=0
    python scripts/ci_neon.py cleanup

`run` creates one child branch of the production parent through the pinned nested
npm form (`npm@11.20.0` -> `neon@9.10.0`, nothing installed globally):

- the branch is named `ci-3-<run_id>-<attempt>-<shard>` from `GITHUB_RUN_ID`,
  `GITHUB_RUN_ATTEMPT` and `LONGBOX_CI_SHARD`, where the shard is exactly `1` or
  `2`, so every run, rerun and shard gets its own name;
- `branches create --no-secrets --type read_write --compute --expires-at ...`
  clones the full parent (never `--schema-only`) with a direct read/write compute
  and a two-hour expiration as the cancellation backstop. The create response
  must prove the expected unique name, the exact parent id, explicit
  non-default/non-protected flags, the expected expiry, `init_source ==
  "parent-data"` and one direct read/write compute belonging to the child before
  any test runs;
- `roles create --name longbox_ci --access admin --branch <child>` makes a role
  that exists only on the child; the response must name the child's `branch_id`
  explicitly. The suite runs DDL, so `read_only`/`read_write` is not enough, and
  no production role or password is ever used;
- the child-only role's password is captured in memory only, the direct DSN is
  built from the child endpoint host plus that password, and masks for the raw
  password, its URL-encoded form and the DSN are registered before any test
  output. Nothing prints a connection string or password outside `::add-mask::`
  directives (and everything else is scrubbed of them); raw CLI stderr is never
  emitted;
- before any test runs, the exact child database must answer a direct `SELECT 1`
  through that child-only DSN. Each readiness connection attempt carries two 10s
  per-attempt controls on that readiness connection only: a libpq
  `connect_timeout` for connection establishment and a server `statement_timeout`
  (never added to the pytest child DSN). After connection establishment, socket
  waits during `execute`, `fetchone` and `close` have no explicit client timeout.
  Unsuccessful attempts are retried after a nominal 2s sleep capped at the
  remaining time before the 90s monotonic deadline. The deadline is checked only
  after the attempt and any connection close (none on connect failure); a
  successful attempt closes and returns before the check, so a late success is
  accepted. This retry/deadline pair is not a hard end-to-end client wall-clock
  cap: a pathological stuck socket or close can delay failure and cleanup, and
  the branch expiry remains the backstop.
  Pytest starts only after the successful probe and close; probe failure or
  timeout fails closed with a fixed sanitized label and no raw exception text,
  so a suspended or unproven compute never runs tests;
- the pytest child environment is scrubbed of `NEON_API_KEY`, `DATABASE_URL`,
  every live/test DSN variable, the admin DSN and the local refresh/drop flags,
  then given only `LONGBOX_TEST_PREPROVISIONED=1`, the child `LONGBOX_TEST_DSN`,
  `LONGBOX_LIVE_HOST` and `LONGBOX_LIVE_PORT` so the harness refuses production
  by host identity;
- the branch is deleted in `finally` through the one safeguarded deletion path:
  list the project's branches, prove the exact `ci-3-...` name/id, expected
  parent id, non-default and non-protected flags, then delete. The workflow's
  `if: always()` `cleanup` step uses the same path as the second, idempotent
  attempt. Anything that cannot be proven is refused rather than deleted, and
  an already-deleted branch is success.

The branch name/id outputs are written to `GITHUB_OUTPUT` as early as safely
possible (the deterministic name before validation, a plausible child id as soon
as the create JSON is parsed). `cleanup` reads `LONGBOX_CI_BRANCH_ID` /
`LONGBOX_CI_BRANCH_NAME` when present and otherwise derives the deterministic
`ci-3-<GITHUB_RUN_ID>-<GITHUB_RUN_ATTEMPT>-<LONGBOX_CI_SHARD>` name from GitHub's
default environment, plus `NEON_API_KEY`, `NEON_PROJECT_ID` and
`NEON_PARENT_BRANCH_ID`.

The Neon CLI is invoked as `npm exec --yes --package=npm@11.20.0 -- npm exec --yes
--package=neon@9.10.0 -- neon ...`; executable resolution happens at spawn time
(`npm` is `npm.CMD` on Windows and a plain binary on Ubuntu, and the inner `neon`
is resolved by npm from the pinned package).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent

#: The verified nested npm form (D240/CI-2), with no global install.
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

#: Quiet, machine-readable flags appended to every Neon CLI call.
NEON_GLOBAL_FLAGS = ["--output", "json", "--analytics", "false", "--color", "false"]

#: The child-only role the suite logs in as; admin because the suite runs DDL.
ROLE_NAME = "longbox_ci"

#: Roughly two hours: the backstop if the runner is cancelled before cleanup.
BRANCH_TTL = timedelta(hours=2)

BRANCH_NAME_PATTERN = re.compile(r"ci-3-[0-9]+-[0-9]+-[12]\Z")
BRANCH_ID_PATTERN = re.compile(r"br-[a-z0-9]+-[a-z0-9]+-[a-z0-9]+\Z")
IDENTIFIER_PATTERN = re.compile(r"[A-Za-z0-9_-]+\Z")
DATABASE_PATTERN = re.compile(r"[A-Za-z0-9_]+\Z")
HOST_PATTERN = re.compile(r"[a-z0-9.-]+\Z")
DIGITS_PATTERN = re.compile(r"[0-9]+\Z")

API_KEY_ENV = "NEON_API_KEY"
PROJECT_ID_ENV = "NEON_PROJECT_ID"
PARENT_BRANCH_ENV = "NEON_PARENT_BRANCH"
PARENT_BRANCH_ID_ENV = "NEON_PARENT_BRANCH_ID"
DATABASE_ENV = "NEON_DATABASE"
PRODUCTION_HOST_ENV = "NEON_PRODUCTION_HOST"
PRODUCTION_PORT_ENV = "NEON_PRODUCTION_PORT"
RUN_ID_ENV = "GITHUB_RUN_ID"
RUN_ATTEMPT_ENV = "GITHUB_RUN_ATTEMPT"
SHARD_ENV = "LONGBOX_CI_SHARD"
VALID_SHARDS = ("1", "2")
OUTPUT_FILE_ENV = "GITHUB_OUTPUT"
BRANCH_ID_OUTPUT = "LONGBOX_CI_BRANCH_ID"
BRANCH_NAME_OUTPUT = "LONGBOX_CI_BRANCH_NAME"
DEFAULT_PORT = 5432

#: Readiness probe controls. The first two are per-attempt controls on the
#: readiness connection only: libpq connect establishment and a server
#: statement_timeout (never added to the pytest child DSN). The nominal retry
#: delay is capped at the remaining time before the monotonic deadline; both
#: govern retries between unsuccessful attempts, not a hard end-to-end client
#: wall-clock cap. The deadline is checked only after the attempt and any
#: connection close (none on connect failure), while a successful attempt
#: returns before that check. After connection establishment, socket waits during
#: `execute`/`fetchone`/`close` have no explicit client timeout, so a
#: pathological stuck wait can delay failure and cleanup (normal init /
#: scale-to-zero wakeup can finish; branch expiry is the backstop).
PROBE_ATTEMPT_TIMEOUT_SECONDS = 10
PROBE_STATEMENT_TIMEOUT_MS = 10000
PROBE_OPTIONS = f"-c statement_timeout={PROBE_STATEMENT_TIMEOUT_MS}"
PROBE_RETRY_SECONDS = 2.0
PROBE_DEADLINE_SECONDS = 90.0

#: Fixed sanitized label: raw driver errors can contain the DSN or password.
PROBE_ERROR = "child database readiness probe failed; refusing to run tests"

#: Removed from the pytest child before the preprovisioned values are set.
SCRUBBED = (
    "NEON_API_KEY",
    "DATABASE_URL",
    "LONGBOX_TEST_DSN",
    "LONGBOX_LIVE_DSN",
    "LONGBOX_TEST_ADMIN_DSN",
    "LONGBOX_TEST_REFRESH",
    "LONGBOX_TEST_DROP",
    "LONGBOX_TEST_PREPROVISIONED",
)


class NeonError(RuntimeError):
    """The disposable branch cannot be trusted or managed, so the run stops."""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def normalize_host(host: str) -> str:
    """A plain lower-case hostname, or NeonError. Hosts are not secrets."""
    value = host.strip().lower().rstrip(".")
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    if not value or not HOST_PATTERN.fullmatch(value):
        raise NeonError(f"{host!r} is not a plain hostname")
    return value


def _required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "").strip()
    if not value:
        raise NeonError(f"{name} is required")
    return value


def _port(env: Mapping[str, str], name: str, default: int = DEFAULT_PORT) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    if not DIGITS_PATTERN.fullmatch(raw):
        raise NeonError(f"{name} must be a port number")
    port = int(raw)
    if not 1 <= port <= 65535:
        raise NeonError(f"{name} must be a port number")
    return port


def _shard(env: Mapping[str, str]) -> str:
    value = _required(env, SHARD_ENV)
    if value not in VALID_SHARDS:
        raise NeonError(f"{SHARD_ENV} must be 1 or 2, not {value!r}")
    return value


@dataclass(frozen=True)
class ProvisionConfig:
    """What the workflow hands the helper to create one disposable child."""

    api_key: str = field(repr=False)
    project_id: str
    parent_branch: str
    parent_branch_id: str
    database: str
    production_host: str
    production_port: int
    run_id: str
    run_attempt: str
    shard: str

    @property
    def branch_name(self) -> str:
        return f"ci-3-{self.run_id}-{self.run_attempt}-{self.shard}"

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> ProvisionConfig:
        api_key = _required(env, API_KEY_ENV)
        project_id = _required(env, PROJECT_ID_ENV)
        if not IDENTIFIER_PATTERN.fullmatch(project_id):
            raise NeonError(f"{PROJECT_ID_ENV} is not a project id")
        parent_branch = _required(env, PARENT_BRANCH_ENV)
        if not IDENTIFIER_PATTERN.fullmatch(parent_branch):
            raise NeonError(f"{PARENT_BRANCH_ENV} is not a branch name")
        parent_branch_id = _required(env, PARENT_BRANCH_ID_ENV)
        if not BRANCH_ID_PATTERN.fullmatch(parent_branch_id):
            raise NeonError(f"{PARENT_BRANCH_ID_ENV} is not a branch id")
        database = _required(env, DATABASE_ENV)
        if not DATABASE_PATTERN.fullmatch(database):
            raise NeonError(f"{DATABASE_ENV} is not a database name")
        production_host = normalize_host(_required(env, PRODUCTION_HOST_ENV))
        production_port = _port(env, PRODUCTION_PORT_ENV)
        run_id = _required(env, RUN_ID_ENV)
        run_attempt = _required(env, RUN_ATTEMPT_ENV)
        if not DIGITS_PATTERN.fullmatch(run_id) or not DIGITS_PATTERN.fullmatch(run_attempt):
            raise NeonError(f"{RUN_ID_ENV} and {RUN_ATTEMPT_ENV} must be numeric")
        shard = _shard(env)
        return cls(
            api_key=api_key,
            project_id=project_id,
            parent_branch=parent_branch,
            parent_branch_id=parent_branch_id,
            database=database,
            production_host=production_host,
            production_port=production_port,
            run_id=run_id,
            run_attempt=run_attempt,
            shard=shard,
        )


@dataclass(frozen=True)
class CleanupConfig:
    """What the idempotent `if: always()` cleanup step hands the helper."""

    api_key: str = field(repr=False)
    project_id: str
    parent_branch_id: str
    branch_id: str
    branch_name: str
    shard: str

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> CleanupConfig:
        api_key = _required(env, API_KEY_ENV)
        project_id = _required(env, PROJECT_ID_ENV)
        if not IDENTIFIER_PATTERN.fullmatch(project_id):
            raise NeonError(f"{PROJECT_ID_ENV} is not a project id")
        parent_branch_id = _required(env, PARENT_BRANCH_ID_ENV)
        if not BRANCH_ID_PATTERN.fullmatch(parent_branch_id):
            raise NeonError(f"{PARENT_BRANCH_ID_ENV} is not a branch id")
        shard = _shard(env)
        branch_id = env.get(BRANCH_ID_OUTPUT, "").strip()
        branch_name = env.get(BRANCH_NAME_OUTPUT, "").strip()
        run_id = env.get(RUN_ID_ENV, "").strip()
        run_attempt = env.get(RUN_ATTEMPT_ENV, "").strip()
        if run_id or run_attempt:
            if not DIGITS_PATTERN.fullmatch(run_id) or not DIGITS_PATTERN.fullmatch(run_attempt):
                raise NeonError(f"{RUN_ID_ENV} and {RUN_ATTEMPT_ENV} must be numeric")
            derived_name = f"ci-3-{run_id}-{run_attempt}-{shard}"
            if branch_name and branch_name != derived_name:
                raise NeonError(
                    f"{BRANCH_NAME_OUTPUT} does not match this run's branch {derived_name!r}"
                )
            branch_name = derived_name
        if branch_id and not BRANCH_ID_PATTERN.fullmatch(branch_id):
            raise NeonError(f"{BRANCH_ID_OUTPUT} is not a branch id")
        if branch_name and not BRANCH_NAME_PATTERN.fullmatch(branch_name):
            raise NeonError(f"{BRANCH_NAME_OUTPUT} is not a ci-3 disposable branch name")
        if branch_name and branch_name.rsplit("-", 1)[-1] != shard:
            raise NeonError(
                f"{BRANCH_NAME_OUTPUT} shard does not match {SHARD_ENV}={shard!r}"
            )
        if branch_id and branch_id == parent_branch_id:
            raise NeonError("refusing to delete the parent branch")
        if branch_id and not branch_name:
            raise NeonError(
                f"cleanup has {BRANCH_ID_OUTPUT} but no expected ci-3 branch name;"
                f" set {BRANCH_NAME_OUTPUT} or the GitHub run/shard variables"
            )
        return cls(
            api_key=api_key,
            project_id=project_id,
            parent_branch_id=parent_branch_id,
            branch_id=branch_id,
            branch_name=branch_name,
            shard=shard,
        )


@dataclass(frozen=True)
class Executed:
    """One captured Neon CLI call."""

    returncode: int
    stdout: str
    stderr: str


@dataclass(frozen=True)
class CreatedBranch:
    branch_id: str
    name: str
    host: str


#: Runs a Neon CLI command and captures its stdout/stderr.
ExecuteProcess = Callable[[Sequence[str], Mapping[str, str]], Executed]
#: Runs the suite command, passing every line through `emit` for sanitizing.
StreamRunner = Callable[[Sequence[str], Mapping[str, str], Callable[[str], None]], int]
#: Opens one connection to the supplied DSN with the per-attempt connect timeout.
ConnectDatabase = Callable[[str, int], Any]
#: Proves the supplied child DSN can answer a direct query, or raises.
ProbeDatabase = Callable[[str], None]


def resolve_command(name: str) -> str:
    """Resolve an executable without assuming its filename (`.CMD` on Windows)."""
    found = shutil.which(name)
    if not found:
        raise NeonError(f"{name} is not on PATH")
    return found


def neon_argv(*args: str) -> list[str]:
    """The pinned nested npm invocation of Neon CLI with quiet JSON output."""
    return [*NPM_PREFIX, *args, *NEON_GLOBAL_FLAGS]


def neon_env(env: Mapping[str, str], api_key: str) -> dict[str, str]:
    child = {key: value for key, value in env.items() if key != API_KEY_ENV}
    child[API_KEY_ENV] = api_key
    return child


def expires_at(now: datetime) -> str:
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return (now.astimezone(timezone.utc) + BRANCH_TTL).strftime("%Y-%m-%dT%H:%M:%SZ")


class Sanitizer:
    """Masks and scrubs every registered secret before human-readable output."""

    def __init__(self, out: TextIO) -> None:
        self._out = out
        self._secrets: set[str] = set()

    def mask(self, secret: str) -> None:
        """Register a secret with a GitHub `::add-mask::` directive, once."""
        if not secret:
            return
        if "\n" in secret or "\r" in secret:
            raise NeonError("a secret registered for masking spans lines")
        if secret in self._secrets:
            return
        self._secrets.add(secret)
        self._out.write(f"::add-mask::{secret}\n")
        self._out.flush()

    def scrub(self, secret: str) -> None:
        """Scrub a secret from output without emitting a mask directive."""
        if secret and "\n" not in secret and "\r" not in secret:
            self._secrets.add(secret)

    def clean(self, text: str) -> str:
        for secret in sorted(self._secrets, key=len, reverse=True):
            text = text.replace(secret, "***")
        return text


def _parse_json(stdout: str, what: str) -> Any:
    try:
        return json.loads(stdout)
    except json.JSONDecodeError as error:
        raise NeonError(f"neon {what} did not print JSON: {error.msg}") from None


def _brief(result: Executed) -> str:
    """The fixed command result only: raw CLI stderr can carry unregistered secrets."""
    return f"exit {result.returncode}"


def _parse_instant(value: Any, what: str) -> datetime:
    """Parse an RFC 3339 timestamp with an explicit timezone, or fail closed."""
    if not isinstance(value, str) or not value.strip():
        raise NeonError(f"{what} is missing")
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        instant = datetime.fromisoformat(text)
    except ValueError:
        raise NeonError(f"{what} is not an RFC 3339 timestamp") from None
    if instant.tzinfo is None:
        raise NeonError(f"{what} has no timezone")
    return instant.astimezone(timezone.utc)


def parse_created_branch(
    payload: Any,
    expected_name: str,
    expected_parent_id: str,
    expected_expiry: str,
) -> CreatedBranch:
    """Validate the `branches create --output json` response and take the direct host.

    Every safety field documented by neon 9.10.0 is required explicitly: a missing
    field fails closed rather than being guessed from a default.
    """
    if not isinstance(payload, dict):
        raise NeonError("neon branches create did not return a JSON object")
    branch = payload.get("branch")
    if not isinstance(branch, dict):
        raise NeonError("neon branches create returned no branch")
    branch_id = branch.get("id")
    if not isinstance(branch_id, str) or not BRANCH_ID_PATTERN.fullmatch(branch_id):
        raise NeonError("neon branches create returned no valid branch id")
    if branch_id == expected_parent_id:
        raise NeonError("neon branches create returned the parent branch id")
    name = branch.get("name")
    if not isinstance(name, str) or not BRANCH_NAME_PATTERN.fullmatch(name):
        raise NeonError("neon branches create returned no valid ci-3 branch name")
    if name != expected_name:
        raise NeonError(
            f"neon branches create named the branch {name!r}, expected {expected_name!r}"
        )
    parent_id = branch.get("parent_id")
    if not isinstance(parent_id, str) or parent_id != expected_parent_id:
        raise NeonError(
            f"neon branches create parent_id {parent_id!r} is not {expected_parent_id!r}"
        )
    if branch.get("default") is not False:
        raise NeonError("the disposable branch is not explicitly non-default")
    if branch.get("protected") is not False:
        raise NeonError("the disposable branch is not explicitly non-protected")
    init_source = branch.get("init_source")
    if init_source != "parent-data":
        raise NeonError(
            f"the disposable branch init_source is {init_source!r}, expected 'parent-data'"
        )
    expiry_raw = branch.get("expires_at")
    expiry = _parse_instant(expiry_raw, "the disposable branch expires_at")
    if expiry != _parse_instant(expected_expiry, "the expected expiry"):
        raise NeonError(
            f"the disposable branch expires_at {expiry_raw!r} does not match {expected_expiry!r}"
        )
    endpoints = payload.get("endpoints")
    if not isinstance(endpoints, list):
        raise NeonError("neon branches create returned no compute list")
    direct = [
        endpoint
        for endpoint in endpoints
        if isinstance(endpoint, dict)
        and endpoint.get("type") == "read_write"
        and endpoint.get("branch_id") == branch_id
        and endpoint.get("pooler_enabled") is False
        and endpoint.get("disabled") is False
        and isinstance(endpoint.get("host"), str)
    ]
    if len(direct) != 1:
        raise NeonError(
            f"expected one direct read_write compute on the child, found {len(direct)}"
        )
    host = normalize_host(str(direct[0]["host"]))
    return CreatedBranch(branch_id, name, host)


def parse_created_role(payload: Any, branch_id: str) -> str:
    """Capture the child-only role's password in memory; never print it."""
    role = payload
    if isinstance(payload, dict) and isinstance(payload.get("role"), dict):
        role = payload["role"]
    if not isinstance(role, dict):
        raise NeonError("neon roles create returned no role")
    name = role.get("name")
    if not isinstance(name, str) or name.lower() != ROLE_NAME:
        raise NeonError(f"neon roles create made {name!r}, expected {ROLE_NAME!r}")
    seen_branch = role.get("branch_id")
    if not isinstance(seen_branch, str) or seen_branch != branch_id:
        raise NeonError(
            "neon roles create did not prove the role is on the child branch"
        )
    password = role.get("password")
    if not isinstance(password, str) or not password:
        raise NeonError("neon roles create returned no password")
    return password


def direct_dsn(host: str, database: str, password: str) -> str:
    """The child-only direct connection string, built in memory from its parts."""
    encoded = quote(password, safe="")
    return f"postgresql://{ROLE_NAME}:{encoded}@{host}:{DEFAULT_PORT}/{database}?sslmode=require"


def _connect_child(dsn: str, connect_timeout: int) -> Any:
    """Open a direct psycopg connection to the child-only DSN.

    Two per-attempt controls apply to this readiness connection only: libpq's
    `connect_timeout` limits connection establishment, and the server
    `statement_timeout` passed through `options` limits the readiness query.
    The statement timeout is never added to the child DSN inherited by pytest.
    Later socket, `execute`/`fetchone` and `close` waits have no explicit client
    timeout.
    """
    import psycopg

    return psycopg.connect(
        dsn,
        connect_timeout=connect_timeout,
        autocommit=True,
        options=PROBE_OPTIONS,
    )


def probe_child_database(
    dsn: str,
    *,
    connect: ConnectDatabase | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    deadline_seconds: float = PROBE_DEADLINE_SECONDS,
    attempt_timeout: int = PROBE_ATTEMPT_TIMEOUT_SECONDS,
    retry_seconds: float = PROBE_RETRY_SECONDS,
) -> None:
    """Actively prove the exact child database answers a direct `SELECT 1`.

    Uses only the supplied child DSN. Each attempt's connection carries the
    per-attempt connect and server statement-timeout controls; the nominal retry
    delay is capped at the remaining time before the monotonic deadline, and
    both govern retries only between unsuccessful attempts, not a hard end-to-end
    client wall-clock cap. The deadline is checked only after the attempt and any
    connection close (none on connect failure). A successful attempt closes and
    returns before that check, so a late success is accepted. After connection
    establishment, socket waits during `execute`, `fetchone` and `close` have no
    explicit client timeout, so a pathological stuck wait can delay failure and
    cleanup; branch expiry is the backstop. Failure fails closed with a fixed
    sanitized label that carries no raw connection or driver exception text.
    """
    opener = _connect_child if connect is None else connect
    deadline = clock() + deadline_seconds
    while True:
        connection: Any = None
        ok = False
        try:
            connection = opener(dsn, attempt_timeout)
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                row = cursor.fetchone()
            ok = bool(row) and row[0] == 1
        except Exception:
            ok = False
        finally:
            if connection is not None:
                try:
                    connection.close()
                except Exception:
                    ok = False
        if ok:
            return
        now_value = clock()
        if now_value >= deadline:
            raise NeonError(PROBE_ERROR)
        sleep(min(retry_seconds, deadline - now_value))


def child_environment(
    env: Mapping[str, str], config: ProvisionConfig, dsn: str
) -> dict[str, str]:
    """The pytest environment: scrubbed of every live/Neon credential, then preprovisioned."""
    child = {key: value for key, value in env.items() if key not in SCRUBBED}
    child["LONGBOX_TEST_PREPROVISIONED"] = "1"
    child["LONGBOX_TEST_DSN"] = dsn
    child["LONGBOX_LIVE_HOST"] = config.production_host
    child["LONGBOX_LIVE_PORT"] = str(config.production_port)
    return child


def write_github_output(path: str | None, values: Mapping[str, str]) -> None:
    """Append non-secret step outputs (branch id/name) for the cleanup step."""
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        for key, value in values.items():
            if "\n" in value or "\r" in value:
                raise NeonError(f"refusing to write a multi-line {key} output")
            handle.write(f"{key}={value}\n")


def execute_process(argv: Sequence[str], env: Mapping[str, str]) -> Executed:
    """Run a Neon CLI command through the resolved npm, capturing output."""
    command = [resolve_command(argv[0]), *argv[1:]]
    result = subprocess.run(
        command, env=dict(env), capture_output=True, text=True, check=False
    )
    return Executed(result.returncode, result.stdout, result.stderr)


def run_streaming(
    argv: Sequence[str], env: Mapping[str, str], emit: Callable[[str], None]
) -> int:
    """Run the suite command, handing every output line to the sanitizing emitter."""
    command = [resolve_command(argv[0]), *argv[1:]]
    process = subprocess.Popen(
        command,
        env=dict(env),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    if process.stdout is None:  # pragma: no cover - stdout is piped
        raise NeonError("the suite command has no stdout pipe")
    for line in process.stdout:
        emit(line)
    return process.wait()


def _verify_listed_branch(
    entry: Mapping[str, Any],
    *,
    parent_branch_id: str,
    expected_name: str,
    expected_id: str | None,
) -> str:
    """Prove one listed entry is the exact disposable child, or refuse to delete it."""
    branch_id = entry.get("id")
    if not isinstance(branch_id, str) or not BRANCH_ID_PATTERN.fullmatch(branch_id):
        raise NeonError("the listed branch has no valid id")
    if branch_id == parent_branch_id:
        raise NeonError("refusing to delete the parent branch")
    if expected_id is not None and branch_id != expected_id:
        raise NeonError("refusing to delete a branch other than the recorded one")
    name = entry.get("name")
    if not isinstance(name, str) or not BRANCH_NAME_PATTERN.fullmatch(name):
        raise NeonError(
            f"refusing to delete branch named {name!r}: not a ci-3 disposable branch"
        )
    if name != expected_name:
        raise NeonError(
            f"refusing to delete branch {name!r}: recorded name was {expected_name!r}"
        )
    parent_id = entry.get("parent_id")
    if not isinstance(parent_id, str) or parent_id != parent_branch_id:
        raise NeonError(
            f"refusing to delete branch {branch_id}: parent_id {parent_id!r}"
            f" is not {parent_branch_id!r}"
        )
    if entry.get("default") is not False:
        raise NeonError(
            f"refusing to delete branch {branch_id}: not explicitly non-default"
        )
    if entry.get("protected") is not False:
        raise NeonError(
            f"refusing to delete branch {branch_id}: not explicitly non-protected"
        )
    return branch_id


def _select_listed_branch(
    branches: Any,
    *,
    parent_branch_id: str,
    expected_name: str,
    expected_id: str | None,
) -> str | None:
    """The verified branch id to delete, or None when it is already gone."""
    if not isinstance(branches, list):
        raise NeonError("neon branches list did not return a list")
    if any(not isinstance(entry, dict) for entry in branches):
        raise NeonError("neon branches list returned a non-object entry")
    by_name = [entry for entry in branches if entry.get("name") == expected_name]
    if expected_id is not None:
        by_id = [entry for entry in branches if entry.get("id") == expected_id]
        if len(by_id) > 1:
            raise NeonError("neon branches list returned the recorded branch id twice")
        if not by_id:
            if by_name:
                raise NeonError(
                    "the recorded branch name exists under another id; refusing to delete"
                )
            return None
        if len(by_name) > 1:
            raise NeonError(
                "multiple branches share the expected ci-3 name; refusing to delete"
            )
        if any(entry is not by_id[0] for entry in by_name):
            raise NeonError(
                "the recorded branch name exists under another id; refusing to delete"
            )
        match = by_id[0]
    else:
        if len(by_name) > 1:
            raise NeonError(
                "multiple branches share the expected ci-3 name; refusing to delete"
            )
        if not by_name:
            return None
        match = by_name[0]
    return _verify_listed_branch(
        match,
        parent_branch_id=parent_branch_id,
        expected_name=expected_name,
        expected_id=expected_id,
    )


def safely_delete_branch(
    project_id: str,
    parent_branch_id: str,
    expected_name: str,
    expected_id: str | None,
    api_key: str,
    *,
    env: Mapping[str, str],
    execute: ExecuteProcess,
) -> str | None:
    """List, prove identity, then delete the one ci-3 child; None when already gone.

    This is the only deletion path: both the helper's `finally` and the workflow's
    `if: always()` cleanup call it. Anything that cannot be proven is refused.
    """
    if not BRANCH_NAME_PATTERN.fullmatch(expected_name):
        raise NeonError("refusing deletion: expected branch name is not a ci-3 name")
    if not BRANCH_ID_PATTERN.fullmatch(parent_branch_id):
        raise NeonError("refusing deletion: parent branch id is invalid")
    if expected_id is not None:
        if not BRANCH_ID_PATTERN.fullmatch(expected_id):
            raise NeonError("refusing deletion: recorded branch id is invalid")
        if expected_id == parent_branch_id:
            raise NeonError("refusing to delete the parent branch")
    listing = execute(
        neon_argv("branches", "list", "--project-id", project_id),
        neon_env(env, api_key),
    )
    if listing.returncode != 0:
        raise NeonError("neon branches list failed: " + _brief(listing))
    branches = _parse_json(listing.stdout, "branches list")
    target = _select_listed_branch(
        branches,
        parent_branch_id=parent_branch_id,
        expected_name=expected_name,
        expected_id=expected_id,
    )
    if target is None:
        return None
    result = execute(
        neon_argv("branches", "delete", target, "--project-id", project_id),
        neon_env(env, api_key),
    )
    if result.returncode != 0:
        raise NeonError("neon branches delete failed: " + _brief(result))
    return target


def provision_and_run(
    config: ProvisionConfig,
    command: Sequence[str],
    *,
    env: Mapping[str, str],
    execute: ExecuteProcess,
    runner: StreamRunner,
    out: TextIO,
    now: Callable[[], datetime] = utcnow,
    probe: ProbeDatabase | None = None,
) -> int:
    """Create the child, prove it answers, run the command, and always delete it."""
    sanitizer = Sanitizer(out)
    sanitizer.scrub(config.api_key)
    active_probe = probe_child_database if probe is None else probe

    def emit(text: str) -> None:
        out.write(sanitizer.clean(text))
        out.flush()

    def note(text: str) -> None:
        emit(text + "\n")

    output_path = env.get(OUTPUT_FILE_ENV)
    recorded: set[str] = set()

    def record(values: Mapping[str, str]) -> None:
        fresh = {key: value for key, value in values.items() if key not in recorded}
        if not fresh:
            return
        write_github_output(output_path, fresh)
        recorded.update(fresh)

    branch_id: str | None = None
    create_succeeded = False
    code = 1
    try:
        try:
            expiry = expires_at(now())
            # The deterministic name is non-secret and known before the create call.
            record({"branch_name": config.branch_name})
            created = execute(
                neon_argv(
                    "branches",
                    "create",
                    "--project-id",
                    config.project_id,
                    "--parent",
                    config.parent_branch_id,
                    "--name",
                    config.branch_name,
                    "--type",
                    "read_write",
                    "--compute",
                    "--no-secrets",
                    "--expires-at",
                    expiry,
                ),
                neon_env(env, config.api_key),
            )
            if created.returncode != 0:
                raise NeonError("neon branches create failed: " + _brief(created))
            create_succeeded = True
            payload = _parse_json(created.stdout, "branches create")
            raw_branch = payload.get("branch") if isinstance(payload, dict) else None
            raw_id = raw_branch.get("id") if isinstance(raw_branch, dict) else None
            if (
                isinstance(raw_id, str)
                and BRANCH_ID_PATTERN.fullmatch(raw_id)
                and raw_id != config.parent_branch_id
            ):
                # Record a plausible new branch id before full validation, so a
                # malformed create response still reaches the always() cleanup;
                # the parent id is never recorded or deleted.
                branch_id = raw_id
                record({"branch_id": branch_id})
            branch = parse_created_branch(
                payload, config.branch_name, config.parent_branch_id, expiry
            )
            branch_id = branch.branch_id
            note(
                f"created disposable branch {branch.name} ({branch.branch_id})"
                f" from {config.parent_branch}; expires_at {expiry}"
            )
            if payload.get("connection_uris"):
                raise NeonError(
                    "neon branches create returned connection URIs despite --no-secrets"
                )
            if branch.host == config.production_host:
                raise NeonError(
                    f"the child endpoint names the production host {branch.host};"
                    f" refusing to run tests"
                )

            role = execute(
                neon_argv(
                    "roles",
                    "create",
                    "--project-id",
                    config.project_id,
                    "--branch",
                    branch.branch_id,
                    "--name",
                    ROLE_NAME,
                    "--access",
                    "admin",
                ),
                neon_env(env, config.api_key),
            )
            if role.returncode != 0:
                raise NeonError("neon roles create failed: " + _brief(role))
            password = parse_created_role(
                _parse_json(role.stdout, "roles create"), branch.branch_id
            )
            encoded = quote(password, safe="")
            sanitizer.mask(password)
            if encoded != password:
                sanitizer.mask(encoded)
            dsn = direct_dsn(branch.host, config.database, password)
            sanitizer.mask(dsn)
            note(
                f"created child-only role {ROLE_NAME} (admin) on {branch.branch_id};"
                f" direct connection to {branch.host} kept in memory only"
            )
            child = child_environment(env, config, dsn)
            try:
                active_probe(dsn)
            except Exception:
                raise NeonError(PROBE_ERROR) from None
            note(f"child database answered SELECT 1 on {branch.host}")
            emit("$ " + " ".join(command) + "\n")
            code = runner(command, child, emit)
        except NeonError as error:
            note(f"error: {error}")
            code = 1
    finally:
        if create_succeeded:
            try:
                target = safely_delete_branch(
                    config.project_id,
                    config.parent_branch_id,
                    config.branch_name,
                    branch_id,
                    config.api_key,
                    env=env,
                    execute=execute,
                )
                if target is None:
                    note("no disposable branch was found to delete")
                else:
                    note(f"deleted disposable branch {target}")
            except Exception as error:  # noqa: BLE001 - cleanup must report, never leak
                label = branch_id or config.branch_name
                note(
                    sanitizer.clean(
                        f"could not delete disposable branch {label}: {error}"
                    )
                )
                code = 1 if code == 0 else code
    return code


def cleanup(
    config: CleanupConfig,
    *,
    env: Mapping[str, str],
    execute: ExecuteProcess,
    out: TextIO,
) -> int:
    """Idempotently delete the recorded ci-3 child branch."""
    sanitizer = Sanitizer(out)
    sanitizer.scrub(config.api_key)

    def note(text: str) -> None:
        out.write(sanitizer.clean(text + "\n"))
        out.flush()

    if not config.branch_id and not config.branch_name:
        note("no disposable branch was recorded; nothing to delete")
        return 0
    try:
        target = safely_delete_branch(
            config.project_id,
            config.parent_branch_id,
            config.branch_name,
            config.branch_id or None,
            config.api_key,
            env=env,
            execute=execute,
        )
    except NeonError as error:
        note(f"error: {error}")
        return 1
    if target is None:
        note("the disposable branch is already gone; nothing to delete")
        return 0
    note(f"deleted disposable branch {target}")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ci_neon.py", description=__doc__.splitlines()[0])
    actions = parser.add_subparsers(dest="action", required=True)
    run = actions.add_parser(
        "run", help="create a disposable Neon branch, run a command on it, delete it"
    )
    run.add_argument("command", nargs=argparse.REMAINDER, help="the suite command after `--`")
    actions.add_parser(
        "cleanup", help="idempotently delete the branch recorded by the run step"
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    execute: ExecuteProcess = execute_process,
    runner: StreamRunner = run_streaming,
    out: TextIO | None = None,
    env: Mapping[str, str] | None = None,
    now: Callable[[], datetime] = utcnow,
    probe: ProbeDatabase | None = None,
) -> int:
    args = _parser().parse_args(argv)
    stream = out if out is not None else sys.stdout
    environment = env if env is not None else os.environ
    if args.action == "run":
        command = list(args.command)
        if command and command[0] == "--":
            command = command[1:]
        if not command:
            stream.write("error: run needs a command after `--`\n")
            return 2
        try:
            config = ProvisionConfig.from_env(environment)
        except NeonError as error:
            stream.write(f"error: {error}\n")
            return 2
        return provision_and_run(
            config,
            command,
            env=environment,
            execute=execute,
            runner=runner,
            out=stream,
            now=now,
            probe=probe,
        )
    if args.action == "cleanup":
        try:
            cleanup_config = CleanupConfig.from_env(environment)
        except NeonError as error:
            stream.write(f"error: {error}\n")
            return 2
        return cleanup(cleanup_config, env=environment, execute=execute, out=stream)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
