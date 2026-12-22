from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from longbox.comicvine.client import (
    BudgetExceeded,
    ComicVineClient,
    RecordedTransport,
    RecordingBudget,
    RequestBudget,
    budget_wait_seconds,
    fetch_volume_issues,
    parse_issue,
)

FIXTURE = (
    Path(__file__).resolve().parent.parent
    / "fixtures"
    / "comicvine"
    / "volume-sample.json"
)


def client(transport, budget=None, sleep=lambda seconds: None) -> ComicVineClient:
    return ComicVineClient(
        "test-key",
        transport=transport,
        budget=budget,
        sleep=sleep,
        max_attempts=3,
    )


def response(payload: dict, status: int = 200) -> tuple[int, dict[str, str], bytes]:
    return status, {}, json.dumps(payload).encode("utf-8")


def test_pagination_reads_every_page_and_logs_offsets() -> None:
    budget = RecordingBudget()
    transport = RecordedTransport.from_file(FIXTURE)
    issues = fetch_volume_issues(client(transport, budget), 990001, page_size=2)
    assert [issue.cv_issue_id for issue in issues] == [900001, 900002, 900003]
    assert [issue.issue_number for issue in issues] == ["1", "2", "3"]
    endpoints = [endpoint for endpoint, _ in budget.requests]
    assert any("offset=0" in endpoint for endpoint in endpoints)
    assert any("offset=2" in endpoint for endpoint in endpoints)
    assert any("image" in endpoint for endpoint in endpoints)
    assert all("api_key" not in endpoint for endpoint in endpoints)


def test_cover_url_and_broken_sentinel() -> None:
    real = parse_issue(
        {"id": 1, "image": {"super_url": "https://example.test/a.jpg"}}, 9
    )
    assert real.cover_url == "https://example.test/a.jpg"
    assert real.cover_sentinel is False

    broken = parse_issue(
        {"id": 2, "image": {"super_url": "https://example.test/img_broken.png"}}, 9
    )
    assert broken.cover_url is None
    assert broken.cover_sentinel is True

    missing = parse_issue({"id": 3, "image": None}, 9)
    assert missing.cover_url is None
    assert missing.cover_sentinel is False


def test_user_agent_is_sent_on_every_request() -> None:
    seen: list[str] = []

    def transport(url: str, headers: dict[str, str]):
        seen.append(headers.get("User-Agent", ""))
        return response(
            {
                "status_code": 1,
                "error": "OK",
                "results": [],
                "number_of_total_results": 0,
            }
        )

    fetch_volume_issues(client(transport), 990001)
    assert seen and all("Longbox" in agent for agent in seen)


def test_rate_limit_waits_for_retry_after_then_retries() -> None:
    slept: list[float] = []
    budget = RecordingBudget()
    attempts = {"count": 0}

    def transport(url: str, headers: dict[str, str]):
        attempts["count"] += 1
        if attempts["count"] == 1:
            return 429, {"Retry-After": "2"}, b""
        return response(
            {
                "status_code": 1,
                "error": "OK",
                "results": [],
                "number_of_total_results": 0,
            }
        )

    fetch_volume_issues(client(transport, budget, sleep=slept.append), 990001)
    assert slept == [2.0]
    assert [status for _, status in budget.requests] == [429, 200]


def test_420_without_retry_after_uses_the_default_wait() -> None:
    slept: list[float] = []
    attempts = {"count": 0}

    def transport(url: str, headers: dict[str, str]):
        attempts["count"] += 1
        if attempts["count"] == 1:
            return 420, {}, b""
        return response(
            {
                "status_code": 1,
                "error": "OK",
                "results": [],
                "number_of_total_results": 0,
            }
        )

    fetch_volume_issues(client(transport, sleep=slept.append), 990001)
    assert slept == [60.0]


def test_budget_wait_seconds_uses_a_rolling_hour() -> None:
    now = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
    recent = [now - timedelta(minutes=10)] * 199
    assert budget_wait_seconds(recent, now, limit=200) == 0.0

    full = [now - timedelta(minutes=45)] * 200
    wait = budget_wait_seconds(full, now, limit=200)
    assert wait == (timedelta(minutes=15).total_seconds() + 1)

    old = [now - timedelta(hours=2)] * 200
    assert budget_wait_seconds(old, now, limit=200) == 0.0


def test_api_error_does_not_leak_the_key() -> None:
    def transport(url: str, headers: dict[str, str]):
        return response({"status_code": 100, "error": "Invalid API Key", "results": []})

    try:
        fetch_volume_issues(client(transport), 990001)
    except Exception as exc:  # noqa: BLE001
        message = str(exc)
        assert "test-key" not in message
        assert "api_key" not in message
    else:
        raise AssertionError("expected an error")


class _FakeCursor:
    def __init__(self, times: list[datetime]) -> None:
        self.times = times

    def __enter__(self):
        return self

    def __exit__(self, *args) -> bool:
        return False

    def execute(self, query, params=None) -> None:
        return None

    def fetchall(self) -> list[tuple[datetime]]:
        return [(moment,) for moment in self.times]

    def fetchone(self):
        return (len(self.times),)


class _FakeConn:
    def __init__(self, times: list[datetime]) -> None:
        self.times = times

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self.times)


def test_budget_stops_instead_of_waiting_when_full() -> None:
    now = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
    full = [now - timedelta(minutes=10)] * 200
    budget = RequestBudget(
        _FakeConn(full), limit=200, clock=lambda: now, wait_on_limit=False
    )
    with pytest.raises(BudgetExceeded):
        budget.before_request()


def test_budget_stops_at_the_planned_call_cap() -> None:
    budget = RequestBudget(_FakeConn([]), max_calls=0)
    with pytest.raises(BudgetExceeded):
        budget.before_request()
