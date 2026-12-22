"""CI-2: DB-free unit tests for the harness's preprovisioned mode.

Every host, credential and DSN here is synthetic and points at `.invalid` names.
No database, `.env`, Neon CLI or network is touched; the only connections the
code could try are replaced with a call-counting bomb that asserts it is never
reached.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

import harness  # noqa: E402

PROD_HOST = "ep-production.example.invalid"
CHILD_HOST = "ep-ci2-child-000001.example.invalid"
PASSWORD = "planted%40secret"
SCHEME = "postgres" + "ql://"
CHILD_DSN = (
    f"{SCHEME}longbox_ci:{PASSWORD}@{CHILD_HOST}:5432/longbox?sslmode=require"
)
OTHER_DB_ON_PROD = (
    f"{SCHEME}longbox:planted@{PROD_HOST}:5432/some_other_database"
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test with no suite database variables from the ambient env."""
    for name in (
        harness.PREPROVISIONED_ENV,
        harness.TEST_ENV,
        harness.LIVE_OVERRIDE_ENV,
        harness.LIVE_ENV,
        harness.LIVE_HOST_ENV,
        harness.LIVE_PORT_ENV,
        harness.REFRESH_ENV,
        harness.DROP_ENV,
    ):
        monkeypatch.delenv(name, raising=False)


def enable(
    monkeypatch: pytest.MonkeyPatch,
    *,
    test_dsn: str | None = CHILD_DSN,
    live_host: str | None = PROD_HOST,
    live_port: str = "5432",
) -> None:
    monkeypatch.setenv(harness.PREPROVISIONED_ENV, "1")
    if test_dsn is not None:
        monkeypatch.setenv(harness.TEST_ENV, test_dsn)
    if live_host is not None:
        monkeypatch.setenv(harness.LIVE_HOST_ENV, live_host)
    monkeypatch.setenv(harness.LIVE_PORT_ENV, live_port)


def bomb(*args: object, **kwargs: object) -> None:
    raise AssertionError(f"no database connection may be attempted: {args} {kwargs}")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, False),
        ("", False),
        ("0", False),
        ("1", True),
    ],
)
def test_mode_switch_accepts_only_unset_0_or_1(
    monkeypatch: pytest.MonkeyPatch, raw: str | None, expected: bool
) -> None:
    if raw is None:
        monkeypatch.delenv(harness.PREPROVISIONED_ENV, raising=False)
    else:
        monkeypatch.setenv(harness.PREPROVISIONED_ENV, raw)
    assert harness.preprovisioned() is expected


@pytest.mark.parametrize("raw", ["yes", "true", "2", " 1", "on"])
def test_ambiguous_mode_switch_values_fail_closed(
    monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    monkeypatch.setenv(harness.PREPROVISIONED_ENV, raw)
    with pytest.raises(harness.HarnessError, match=harness.PREPROVISIONED_ENV):
        harness.preprovisioned()


def test_preprovisioned_requires_an_explicit_child_dsn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enable(monkeypatch, test_dsn=None)
    with pytest.raises(harness.HarnessError, match=harness.TEST_ENV):
        harness.test_dsn()
    with pytest.raises(harness.HarnessError, match=harness.TEST_ENV):
        harness.dsn()
    with pytest.raises(harness.HarnessError, match=harness.TEST_ENV):
        harness.ensure()


def test_preprovisioned_requires_the_production_host_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enable(monkeypatch, live_host=None)
    with pytest.raises(harness.HarnessError, match=harness.LIVE_HOST_ENV):
        harness.live_identity()
    with pytest.raises(harness.HarnessError, match=harness.LIVE_HOST_ENV):
        harness.assert_not_live(CHILD_DSN)
    with pytest.raises(harness.HarnessError, match=harness.LIVE_HOST_ENV):
        harness.dsn()


@pytest.mark.parametrize(
    ("port", "expected"),
    [(None, 5432), ("", 5432), ("5432", 5432), ("6543", 6543), ("1", 1), ("65535", 65535)],
)
def test_live_port_accepts_omitted_or_valid_ports(
    monkeypatch: pytest.MonkeyPatch, port: str | None, expected: int
) -> None:
    enable(monkeypatch, live_port="5432")
    if port is None:
        monkeypatch.delenv(harness.LIVE_PORT_ENV, raising=False)
    else:
        monkeypatch.setenv(harness.LIVE_PORT_ENV, port)
    assert harness.live_identity() == (PROD_HOST, expected)


@pytest.mark.parametrize("port", ["abc", "-1", "0", "65536", "5432.0", "+5432"])
def test_live_port_rejects_garbage(monkeypatch: pytest.MonkeyPatch, port: str) -> None:
    enable(monkeypatch, live_port=port)
    with pytest.raises(harness.HarnessError, match=harness.LIVE_PORT_ENV):
        harness.live_identity()


def test_host_and_endpoint_identity_are_normalized() -> None:
    assert harness.normalized_host("Example.COM.") == "example.com"
    assert harness.normalized_host("  [::1]  ") == "::1"
    for bad in ("", "a b", "a/b", "user@host", "host?x", "host#y"):
        with pytest.raises(harness.HarnessError):
            harness.normalized_host(bad)
    assert harness.endpoint_identity(
        f"{SCHEME}u:p@Example.invalid:6543/db"
    ) == ("example.invalid", 6543)
    assert harness.endpoint_identity(f"{SCHEME}u:p@example.invalid/db") == (
        "example.invalid",
        5432,
    )
    assert harness.endpoint_identity(f"{SCHEME}u:p@[::1]:6543/db") == ("::1", 6543)
    with pytest.raises(harness.HarnessError):
        harness.endpoint_identity(f"{SCHEME}/longbox")
    with pytest.raises(harness.HarnessError):
        harness.endpoint_identity(f"{SCHEME}u:p@example.invalid:notaport/db")


def test_live_identity_normalizes_the_configured_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enable(monkeypatch, live_host="  Example.COM. ", live_port="6543")
    assert harness.live_identity() == ("example.com", 6543)


@pytest.mark.parametrize(
    "url",
    [
        f"{SCHEME}u:p@{PROD_HOST}:5432/longbox",
        OTHER_DB_ON_PROD,
        f"{SCHEME}u:p@{PROD_HOST}:5432/longbox_test",
        f"{SCHEME}u:p@{PROD_HOST}/longbox",
        f"{SCHEME}u:p@{PROD_HOST.upper()}.:5432/longbox_test",
        f"{SCHEME}u:p@{PROD_HOST}:6543/longbox",
        f"{SCHEME}u:p@{PROD_HOST}:6543/some_other_database",
    ],
)
def test_production_endpoint_is_refused_by_host_identity_whatever_the_database(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    enable(monkeypatch, live_port="5432")
    with pytest.raises(harness.LiveDatabaseRefused) as refused:
        harness.assert_not_live(url)
    message = str(refused.value)
    assert PROD_HOST in message
    assert "planted" not in message
    monkeypatch.setenv(harness.TEST_ENV, url)
    with pytest.raises(harness.LiveDatabaseRefused):
        harness.dsn()


def test_child_on_another_endpoint_may_use_the_live_database_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enable(monkeypatch, test_dsn=CHILD_DSN, live_host=PROD_HOST, live_port="5432")
    assert harness.assert_not_live(CHILD_DSN) == CHILD_DSN
    assert harness.dsn() == CHILD_DSN
    # Same hostname on any port is still the production host: refused.
    monkeypatch.setenv(harness.LIVE_PORT_ENV, "6543")
    for port in ("5432", "6543", "1"):
        with pytest.raises(harness.LiveDatabaseRefused):
            harness.assert_not_live(f"{SCHEME}u:p@{PROD_HOST}:{port}/longbox")
    # The production port is still validated even though the host alone decides.
    monkeypatch.setenv(harness.LIVE_PORT_ENV, "not-a-port")
    with pytest.raises(harness.HarnessError, match=harness.LIVE_PORT_ENV):
        harness.assert_not_live(CHILD_DSN)


def test_production_dsn_and_live_counts_are_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enable(monkeypatch)
    monkeypatch.setenv(harness.LIVE_OVERRIDE_ENV, OTHER_DB_ON_PROD)
    monkeypatch.setenv(harness.LIVE_ENV, OTHER_DB_ON_PROD)
    with pytest.raises(harness.HarnessError, match=harness.PREPROVISIONED_ENV):
        harness.production_dsn()
    with pytest.raises(harness.HarnessError, match=harness.PREPROVISIONED_ENV):
        harness.live_counts()
    # Even with LONGBOX_TEST_DSN unset, the production DSN stays unreachable.
    monkeypatch.delenv(harness.TEST_ENV)
    with pytest.raises(harness.HarnessError, match=harness.PREPROVISIONED_ENV):
        harness.production_dsn()


def test_local_clone_operations_refuse_without_connecting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enable(monkeypatch)
    monkeypatch.setattr(harness.psycopg, "connect", bomb)
    calls = [
        ("exists", lambda: harness.exists("longbox_test")),
        ("build", harness.build),
        ("refresh", harness.refresh),
        ("drop", harness.drop),
        ("tune", lambda: harness.tune(CHILD_DSN)),
        ("snapshot", harness.snapshot),
        ("restore", harness.restore),
    ]
    for action, call in calls:
        with pytest.raises(harness.HarnessError) as refused:
            call()
        message = str(refused.value)
        assert action in message, action
        assert "scripts/ci_neon.py" in message, action


def test_ensure_only_validates_the_child_in_preprovisioned_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enable(monkeypatch)
    for name in ("production_dsn", "live_counts", "exists", "build"):
        monkeypatch.setattr(harness, name, bomb)
    seen: list[str] = []
    monkeypatch.setattr(
        harness,
        "_preprovisioned_line",
        lambda url: seen.append(url) or "preprovisioned child validated",
    )
    harness.NOTES.append("stale note from an earlier local session")
    assert harness.ensure() == "preprovisioned child validated"
    assert seen == [CHILD_DSN]
    assert harness.NOTES == []


class FakeCursor:
    def __init__(self, rows: list[tuple[object, ...]]) -> None:
        self.rows = iter(rows)
        self.statements: list[str] = []

    def __enter__(self) -> FakeCursor:
        return self

    def __exit__(self, *args: object) -> bool:
        return False

    def execute(self, statement: str) -> None:
        self.statements.append(statement)

    def fetchone(self) -> tuple[object, ...]:
        return next(self.rows)


class FakeConnection:
    def __init__(self, cursor: FakeCursor) -> None:
        self._cursor = cursor

    def __enter__(self) -> FakeConnection:
        return self

    def __exit__(self, *args: object) -> bool:
        return False

    def cursor(self) -> FakeCursor:
        return self._cursor


def fake_child_connect(
    monkeypatch: pytest.MonkeyPatch, counts: tuple[int, int, int]
) -> tuple[list[str], FakeCursor]:
    seen: list[str] = []
    cursor = FakeCursor(
        [
            ("longbox", "longbox_ci"),
            (197,),
            counts,
        ]
    )

    def connect(url: str, **kwargs: object) -> FakeConnection:
        seen.append(url)
        return FakeConnection(cursor)

    monkeypatch.setattr(harness.psycopg, "connect", connect)
    return seen, cursor


def test_preprovisioned_line_accepts_a_live_shaped_child(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enable(monkeypatch)
    for name in ("production_dsn", "live_counts", "exists", "build"):
        monkeypatch.setattr(harness, name, bomb)
    seen, cursor = fake_child_connect(monkeypatch, (5470, 854, 10709))
    line = harness.ensure()
    assert seen == [CHILD_DSN]
    assert "preprovisioned longbox as longbox_ci" in line
    assert "5470 canonical issues" in line
    assert "854 read marks" in line
    assert "10709 catalogue volumes" in line
    assert "workflow helper owns its deletion" in line
    assert any("canonical_issue" in sql for sql in cursor.statements)


@pytest.mark.parametrize(
    "counts",
    [
        (harness.MIN_CANONICAL_ISSUES, 854, 10709),
        (5470, harness.MIN_READ_MARKS, 10709),
        (5470, 854, harness.MIN_CATALOGUE_VOLUMES),
        (0, 0, 0),
    ],
)
def test_preprovisioned_line_refuses_a_schema_only_or_empty_child(
    monkeypatch: pytest.MonkeyPatch, counts: tuple[int, int, int]
) -> None:
    enable(monkeypatch)
    for name in ("production_dsn", "live_counts", "exists", "build"):
        monkeypatch.setattr(harness, name, bomb)
    seen, _cursor = fake_child_connect(monkeypatch, counts)
    with pytest.raises(harness.HarnessError, match="not live-shaped"):
        harness.ensure()
    assert seen == [CHILD_DSN]
