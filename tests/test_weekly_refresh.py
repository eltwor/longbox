"""D232: the Wednesday runner's clock, its order, and the one message it sends.

Every test here holds the script's two side effects in its hands — the transport is
a fake, the clock is a fake — so the pins are about the script's own decisions and
not about the webhook host's or Discord's availability. Nothing in this file opens a socket: an
autouse fixture replaces `weekly_refresh.open_url` with a function that raises, and
the one test that wants the real transport class replaces it with one that raises
too. A test that reaches the wire therefore fails on the attempt, not on a timeout.
"""

from __future__ import annotations

import ast
import io
import json
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Self
from zoneinfo import ZoneInfo

import pytest
from support import ROOT

sys.path.insert(0, str(ROOT / "scripts"))

import weekly_refresh

WARSAW = ZoneInfo("Europe/Warsaw")

#: A secret and a webhook that are obviously not the owner's. The values never
#: leave this file: the pin that matters is that they are never printed.
SECRET = "not-the-owners-secret"
TOKEN = "v1.1767700000.deadbeef"
WEBHOOK = "https://discord.example/api/webhooks/1/not-a-real-token"

#: What D233 will hand the script: the three variables, nothing else.
ENV = {
    weekly_refresh.SECRET_ENV: SECRET,
    weekly_refresh.WEBHOOK_ENV: WEBHOOK,
    weekly_refresh.API_ORIGIN_ENV: "https://api.example.invalid",
}

#: Wed 2026-01-07 12:00 CET — inside the window, and the day the block names.
IN_WINDOW = datetime(2026, 1, 7, 11, 0, tzinfo=UTC)

#: Wed 2026-01-07 11:00 CET — the same Wednesday, an hour early.
BEFORE_WINDOW = datetime(2026, 1, 7, 10, 0, tzinfo=UTC)

REFRESH_QUEUED = {
    "scope": "current",
    "planned_calls": 1,
    "volumes": 12,
    "queued": True,
    "queued_volumes": 2,
    "queue": [
        {"cv_volume_id": 91098, "name": "Batman", "reasons": ["count 4->228"]},
        {"cv_volume_id": 166619, "name": "Nightwing", "reasons": ["count 12->34"]},
    ],
    "reason": None,
}

DRAIN_QUEUED = {"volumes": 2, "planned_calls": 3, "queued": True, "reason": None}

RUNNING = {
    "current": {
        "scope": "queue",
        "label": "the queued issue lists",
        "state": "running",
        "total": 2,
        "done": 1,
        "fetched": 6,
        "failed": 0,
        "started_at": "2026-01-07T11:00:05Z",
    },
    "last": None,
}

FINISHED = {
    "current": None,
    "last": {
        "scope": "queue",
        "label": "the queued issue lists",
        "state": "done",
        "total": 2,
        "done": 2,
        "fetched": 17,
        "failed": 2,
        "started_at": "2026-01-07T11:00:05Z",
        "finished_at": "2026-01-07T11:00:41Z",
    },
}

HEALTHY = {"status": "ok", "gate": "on"}

#: D237: one page per queued volume, in the shape `PageIssue` has. The numbers are
#: deliberately not the last row's: `newest_number` has to *pick*, not take the tail.
PAGES = {
    91098: {"issues": [{"number": "104"}, {"number": "105"}, {"number": "9"}]},
    166619: {"issues": [{"number": "87"}, {"number": "86"}]},
    796: {"issues": [{"number": "6"}]},
}


@pytest.fixture(autouse=True)
def no_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    """The script has exactly one socket; a test that opens it fails right here."""

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("this test opened a socket")

    monkeypatch.setattr(weekly_refresh, "open_url", refuse)


class Sent:
    """One recorded call: the shape a pin reads instead of the wire."""

    def __init__(
        self,
        method: str,
        path: str,
        *,
        body: object = None,
        token: str | None = None,
        timeout: float = 0.0,
    ) -> None:
        self.method = method
        self.path = path
        self.body = body
        self.token = token
        self.timeout = timeout

    @property
    def route(self) -> str:
        return self.path.split("?")[0]


class FakeCurl:
    """`curl` as the transport's runner: record the post, answer from a dict (D235).

    The transport does not build a request itself any more — it hands the URL and
    the JSON body to a runner — so a fake transport fakes the runner, not urllib.
    """

    def __init__(self, status: int = 204, body: str = "") -> None:
        self.status = status
        self.body = body
        #: (url, JSON body, timeout) per post: what would have reached the binary.
        self.posts: list[tuple[str, str, float]] = []

    def __call__(
        self, url: str, body: str, *, timeout: float = weekly_refresh.WEBHOOK_TIMEOUT
    ) -> weekly_refresh.Reply:
        self.posts.append((url, body, timeout))
        return weekly_refresh.Reply(self.status, self.body)


class FakeTransport:
    """The API, answering from dicts, and recording everything it was asked."""

    def __init__(
        self,
        *,
        refresh: dict | None = None,
        drain: dict | None = None,
        statuses: list[dict] | None = None,
        session: dict | None = None,
        pages: dict[int, dict] | None = None,
        fail_on: str | None = None,
        webhook_status: int = 204,
        webhook_body: str = "",
        curl: Callable[..., weekly_refresh.Reply] | None = None,
    ) -> None:
        self.refresh = REFRESH_QUEUED if refresh is None else refresh
        self.drain = DRAIN_QUEUED if drain is None else drain
        self.statuses = [RUNNING, FINISHED] if statuses is None else statuses
        self.pages = PAGES if pages is None else pages
        self.session = session if session is not None else {
            "in_session": True,
            "expires_at": "2026-02-06T11:00:00Z",
            "token": TOKEN,
        }
        self.fail_on = fail_on
        #: What Discord (or whatever holds the URL) answers with, on which runner.
        self.curl = curl if curl is not None else FakeCurl(webhook_status, webhook_body)
        self.calls: list[Sent] = []
        #: (url, payload) per webhook POST: the message as it left the script.
        self.messages: list[tuple[str, dict]] = []

    def api(
        self,
        method: str,
        path: str,
        *,
        body: object = None,
        token: str | None = None,
        timeout: float = 0.0,
    ) -> weekly_refresh.Reply:
        self.calls.append(
            Sent(method, path, body=body, token=token, timeout=timeout)
        )
        route = path.split("?")[0]
        if self.fail_on is not None and route == self.fail_on:
            raise weekly_refresh.TransportError(f"{method} {path}: connection reset")
        if route == "/health":
            return weekly_refresh.Reply(200, json.dumps(HEALTHY))
        if route == "/session":
            return weekly_refresh.Reply(200, json.dumps(self.session))
        if route == "/volumes/refresh":
            return weekly_refresh.Reply(202, json.dumps(self.refresh))
        if route == "/volumes/queue/fetch":
            return weekly_refresh.Reply(202, json.dumps(self.drain))
        if route == "/fetches/status":
            state = (
                self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
            )
            return weekly_refresh.Reply(200, json.dumps(state))
        if weekly_refresh.is_page(route):
            volume_id = weekly_refresh.page_volume_id(route)
            return weekly_refresh.Reply(
                200, json.dumps(self.pages.get(volume_id, {"issues": []}))
            )
        raise AssertionError(f"the fake has no answer for {path}")

    def post_json(
        self,
        url: str,
        payload: dict,
        *,
        timeout: float = weekly_refresh.WEBHOOK_TIMEOUT,
    ) -> weekly_refresh.Reply:
        # D235: the post leaves through the curl runner, exactly as the real
        # transport's does, so the exit-code pins ride the shape the script uses.
        self.messages.append((url, payload))
        return self.curl(url, json.dumps(payload), timeout=timeout)

    @property
    def routes(self) -> list[str]:
        return [call.route for call in self.calls]


class FakeClock:
    """A monotonic clock that moves only when the script sleeps."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def run_once(
    argv: list[str] | None = None,
    *,
    transport: FakeTransport | None = None,
    now: datetime = IN_WINDOW,
    env: dict | None = None,
    clock: FakeClock | None = None,
) -> tuple[int, str, str, FakeTransport]:
    """Drive `main` end to end with every side effect faked."""
    wire = transport if transport is not None else FakeTransport()
    ticker = clock if clock is not None else FakeClock()
    out, err = io.StringIO(), io.StringIO()
    code = weekly_refresh.main(
        [] if argv is None else argv,
        env=ENV if env is None else env,
        transport=wire,
        now=now,
        sleep=ticker.sleep,
        clock=ticker,
        out=out,
        err=err,
    )
    return code, out.getvalue(), err.getvalue(), wire


# ---------------------------------------------------------------------------
# The window
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("instant", "inside"),
    [
        # CET, winter: noon local is 11:00 UTC.
        ("2026-01-07T11:00", True),
        ("2026-01-07T10:59", False),
        ("2026-01-07T11:29", True),
        ("2026-01-07T11:30", False),
        # CEST, summer: noon local is 10:00 UTC, and the same zone says so.
        ("2026-07-01T10:00", True),
        ("2026-07-01T09:59", False),
        ("2026-07-01T10:29", True),
        ("2026-07-01T10:30", False),
        # The day, not the hour: a Thursday noon is not the window.
        ("2026-01-08T11:00", False),
        ("2026-07-02T10:00", False),
    ],
)
def test_the_window_is_wednesday_noon_in_warsaw(instant: str, inside: bool) -> None:
    moment = datetime.fromisoformat(instant).replace(tzinfo=UTC)
    assert weekly_refresh.window_open(moment) is inside


def test_the_window_follows_the_zone_rather_than_a_written_down_offset() -> None:
    winter = IN_WINDOW.astimezone(WARSAW)
    summer = datetime(2026, 7, 1, 10, 0, tzinfo=UTC).astimezone(WARSAW)
    assert winter.utcoffset().total_seconds() == 3600
    assert summer.utcoffset().total_seconds() == 7200
    # Both are 12:00 on the owner's clock, which is the whole point of the guard.
    assert (winter.hour, summer.hour) == (12, 12)


def test_outside_the_window_the_run_sends_nothing_and_exits_zero() -> None:
    code, out, _err, wire = run_once(now=BEFORE_WINDOW)
    assert code == 0
    assert wire.calls == []
    assert wire.messages == []
    assert "outside the window" in out


def test_force_runs_the_whole_errand_outside_the_window() -> None:
    """D238: the manual `full` dispatch is a real run whenever the owner asks."""
    transport = FakeTransport()
    code, out, err, wire = run_once(["--force"], transport=transport, now=BEFORE_WINDOW)
    assert code == 0
    assert "outside the window" not in out
    assert wire.routes == [
        "/session",
        "/volumes/refresh",
        "/volumes/queue/fetch",
        "/fetches/status",
        "/fetches/status",
        "/volumes/91098/page",
        "/volumes/166619/page",
    ]
    assert len(wire.messages) == 1
    assert "posted to webhook: HTTP 204" in out
    assert err == ""


def test_force_bypasses_the_window_and_nothing_else() -> None:
    """Forced before the window is the same run, an hour earlier on its date line."""
    _code, _out, _err, forced = run_once(["--force"], now=BEFORE_WINDOW)
    _code2, _out2, _err2, plain = run_once()
    assert [call.path for call in forced.calls] == [call.path for call in plain.calls]
    assert len(forced.messages) == len(plain.messages) == 1
    assert forced.messages[0][1]["allowed_mentions"] == {"parse": ["everyone"]}
    forced_lines = forced.messages[0][1]["content"].splitlines()
    plain_lines = plain.messages[0][1]["content"].splitlines()
    assert [a for a, b in zip(forced_lines, plain_lines) if a != b] == [
        "## Wed 07 Jan 2026 11:00 CET"
    ]


# ---------------------------------------------------------------------------
# The order, the header, the timeout
# ---------------------------------------------------------------------------


def test_the_full_run_walks_session_refresh_queue_status_then_the_webhook() -> None:
    code, _out, _err, wire = run_once()
    assert code == 0
    assert wire.routes == [
        "/session",
        "/volumes/refresh",
        "/volumes/queue/fetch",
        "/fetches/status",
        "/fetches/status",
        # D237: one page read per queued volume, after the drain has stopped.
        "/volumes/91098/page",
        "/volumes/166619/page",
    ]
    assert wire.calls[1].path == "/volumes/refresh?only=current"
    assert (
        wire.calls[2].path == "/volumes/queue/fetch?only=current&notify=true"
    )
    assert wire.calls[0].method == "POST"
    assert wire.calls[0].body == {"secret": SECRET}


def test_every_call_after_the_session_carries_the_token_and_the_session_none() -> None:
    _code, _out, _err, wire = run_once()
    assert [call.token for call in wire.calls] == [
        None,
        TOKEN,
        TOKEN,
        TOKEN,
        TOKEN,
        TOKEN,
        TOKEN,
    ]


def test_the_first_request_waits_out_a_cold_start() -> None:
    """A sleeping host stops when idle: 3-4 s to wake, so the first wait is long."""
    _code, _out, _err, wire = run_once()
    assert wire.calls[0].timeout >= 60.0
    assert all(call.timeout > 0 for call in wire.calls)


def test_the_poll_gives_up_at_the_deadline_and_says_so() -> None:
    transport = FakeTransport(statuses=[RUNNING])
    code, out, _err, wire = run_once(transport=transport, argv=["--poll-timeout", "60"])
    assert code == 0
    assert wire.routes.count("/fetches/status") > 1
    assert "still running" in out


# ---------------------------------------------------------------------------
# The message
# ---------------------------------------------------------------------------


def test_the_summary_is_the_new_comic_day_shape_line_by_line() -> None:
    """D237: the headline, the run's date, one bullet per volume, the footer."""
    _code, _out, _err, wire = run_once()
    assert len(wire.messages) == 1
    url, payload = wire.messages[0]
    assert url == WEBHOOK
    assert payload["content"].splitlines() == [
        "# New Comic Day! Longbox weekly refresh @here",
        "## Wed 07 Jan 2026 12:00 CET",
        "",
        "- Batman #105",
        "- Nightwing #87",
        "",
        "Refreshed 12 ongoing volumes, used 4 API calls.",
    ]


def test_each_bullet_is_the_volumes_name_and_its_newest_issue_number() -> None:
    """`#105` beats `#9` and `#104`: newest is a numeric question (D237)."""
    _code, _out, _err, wire = run_once()
    content = wire.messages[0][1]["content"]
    assert "- Batman #105" in content
    assert "- Batman #9" not in content
    assert "- Nightwing #87" in content
    assert "- Nightwing #86" not in content


def test_the_footer_counts_the_volumes_walked_and_every_planned_call() -> None:
    """Refresh planned 1, drain planned 3: four calls, and 12 volumes walked."""
    _code, _out, _err, wire = run_once()
    content = wire.messages[0][1]["content"]
    assert content.rstrip().endswith("Refreshed 12 ongoing volumes, used 4 API calls.")


def test_the_footer_says_one_call_and_one_volume_in_the_singular() -> None:
    transport = FakeTransport(
        refresh={
            "scope": "current",
            "planned_calls": 1,
            "volumes": 1,
            "queued": True,
            "queued_volumes": 1,
            "queue": [{"cv_volume_id": 796, "name": "Superman", "reasons": []}],
            "reason": None,
        },
        drain={"volumes": 1, "planned_calls": 0, "queued": True, "reason": None},
    )
    _code, _out, _err, wire = run_once(transport=transport)
    content = wire.messages[0][1]["content"]
    assert content.rstrip().endswith("Refreshed 1 ongoing volume, used 1 API call.")


def test_the_message_is_the_discord_shape_and_nothing_else() -> None:
    """D236: two keys now — the content, and the permission that fires its ping."""
    _code, _out, _err, wire = run_once()
    _url, payload = wire.messages[0]
    assert set(payload) == {"content", "allowed_mentions"}
    assert isinstance(payload["content"], str)
    assert payload["content"].strip()


def test_a_refusal_is_quoted_verbatim_rather_than_paraphrased() -> None:
    refusal = "rolling hour is full (198/200)"
    transport = FakeTransport(
        refresh={
            "scope": "current",
            "planned_calls": 4,
            "volumes": 198,
            "queued": False,
            "queued_volumes": 0,
            "queue": [],
            "reason": refusal,
        }
    )
    _code, _out, _err, wire = run_once(transport=transport)
    content = wire.messages[0][1]["content"]
    assert refusal in content
    # D237: the reason stands where the bullets would, and a refusal never pings.
    assert "Nothing new this week." not in content
    assert "@here" not in content
    assert not any(line.startswith("- ") for line in content.splitlines())


def test_a_refusal_costs_no_page_read() -> None:
    """Nothing was queued, so there is nothing to name: zero page GETs (D237)."""
    transport = FakeTransport(
        refresh={
            "scope": "current",
            "planned_calls": 4,
            "volumes": 198,
            "queued": False,
            "queued_volumes": 0,
            "queue": [],
            "reason": "rolling hour is full (198/200)",
        }
    )
    _code, _out, _err, wire = run_once(transport=transport)
    assert [route for route in wire.routes if weekly_refresh.is_page(route)] == []


def test_a_dead_queue_says_so_in_the_apis_words() -> None:
    transport = FakeTransport(drain={"volumes": 0, "planned_calls": 0, "queued": False,
                                     "reason": "nothing is queued"})
    _code, _out, _err, wire = run_once(transport=transport)
    content = wire.messages[0][1]["content"]
    assert "nothing is queued" in content


def test_an_empty_queue_reads_as_nothing_new() -> None:
    transport = FakeTransport(
        refresh={
            "scope": "current",
            "planned_calls": 1,
            "volumes": 12,
            "queued": True,
            "queued_volumes": 0,
            "queue": [],
            "reason": None,
        },
        drain={"volumes": 0, "planned_calls": 0, "queued": False, "reason": None},
    )
    _code, _out, _err, wire = run_once(transport=transport)
    assert wire.messages[0][1]["content"].splitlines() == [
        "# Longbox weekly refresh",
        "## Wed 07 Jan 2026 12:00 CET",
        "",
        "Nothing new this week.",
        "",
        "Refreshed 12 ongoing volumes, used 1 API call.",
    ]


def test_the_quiet_variant_carries_no_mention_anywhere() -> None:
    """D237's quiet shape, and D236's rule: no news, no ping."""
    transport = FakeTransport(refresh=REFRESH_IDLE, drain=DRAIN_IDLE)
    _code, _out, _err, wire = run_once(transport=transport)
    assert "@here" not in wire.messages[0][1]["content"]


def test_a_page_that_cannot_be_read_falls_back_to_the_bare_volume_name() -> None:
    transport = FakeTransport(fail_on="/volumes/91098/page")
    _code, _out, _err, wire = run_once(transport=transport)
    content = wire.messages[0][1]["content"]
    assert "- Batman\n" in content
    assert "- Nightwing #87" in content


def test_one_page_get_per_queued_volume_with_the_token() -> None:
    """The page is a local read behind the same token: no ComicVine call (D237)."""
    transport = FakeTransport()
    _code, _out, _err, wire = run_once(transport=transport)
    pages = [call for call in wire.calls if weekly_refresh.is_page(call.route)]
    assert [call.route for call in pages] == [
        "/volumes/91098/page",
        "/volumes/166619/page",
    ]
    assert all(call.method == "GET" for call in pages)
    assert all(call.token == TOKEN for call in pages)


def test_a_page_with_no_numbered_issue_leaves_the_bullet_bare() -> None:
    transport = FakeTransport(pages={91098: {"issues": []}, 166619: {"issues": []}})
    _code, _out, _err, wire = run_once(transport=transport)
    content = wire.messages[0][1]["content"]
    assert "- Batman\n" in content
    assert "- Nightwing\n" in content


def test_a_long_queue_stays_under_discords_ceiling() -> None:
    names = [f"An Extremely Long Ongoing Volume Name Number {n}" for n in range(60)]
    transport = FakeTransport(
        refresh={
            "scope": "current",
            "planned_calls": 1,
            "volumes": 60,
            "queued": True,
            "queued_volumes": 60,
            "queue": [
                {"cv_volume_id": n, "name": name, "reasons": []}
                for n, name in enumerate(names)
            ],
            "reason": None,
        }
    )
    _code, _out, _err, wire = run_once(transport=transport)
    content = wire.messages[0][1]["content"]
    assert len(content) <= 1900
    assert content.startswith("# New Comic Day! Longbox weekly refresh @here")
    bullets = [line for line in content.splitlines() if line.startswith("- ")]
    assert len(bullets) > 1
    assert bullets[0].startswith("- An Extremely Long Ongoing Volume Name Number 0")


# ---------------------------------------------------------------------------
# The ping: @here in the text, the permission in the body (D236)
# ---------------------------------------------------------------------------

#: A Wednesday that queued nothing: the refresh planned, and found no news.
REFRESH_IDLE = {
    "scope": "current",
    "planned_calls": 1,
    "volumes": 12,
    "queued": True,
    "queued_volumes": 0,
    "queue": [],
    "reason": None,
}

#: The drain with nothing to pull, and no refusal: the quiet week's second half.
DRAIN_IDLE = {"volumes": 0, "planned_calls": 0, "queued": False, "reason": None}


def test_the_body_allows_the_mention_discord_would_otherwise_ignore() -> None:
    """`everyone` is the permission that also covers `here`: both, or nothing fires."""
    _code, _out, _err, wire = run_once()
    _url, payload = wire.messages[0]
    assert payload["allowed_mentions"] == {"parse": ["everyone"]}


def test_the_ping_only_message_carries_the_same_permission() -> None:
    """The owner's manual run is the check that the ping fires at all (D236)."""
    transport = FakeTransport(statuses=[FINISHED])
    _code, _out, _err, wire = run_once(["--ping-only"], transport=transport)
    _url, payload = wire.messages[0]
    assert payload["allowed_mentions"] == {"parse": ["everyone"]}


def test_a_run_that_queued_a_volume_opens_with_the_ping() -> None:
    """D237 moves the mention into the headline, where it still leads the message."""
    _code, _out, _err, wire = run_once()
    first = wire.messages[0][1]["content"].splitlines()[0]
    assert first == "# New Comic Day! Longbox weekly refresh @here"


def test_ping_only_opens_with_the_ping_even_with_nothing_to_report() -> None:
    transport = FakeTransport(statuses=[FINISHED])
    _code, _out, _err, wire = run_once(["--ping-only"], transport=transport)
    assert wire.messages[0][1]["content"].startswith("@here ")


def test_a_drain_only_run_stays_quiet() -> None:
    """D241: a queued drain with no refresh bullet is not news and never pings."""
    transport = FakeTransport(refresh=REFRESH_IDLE, drain=DRAIN_QUEUED)
    _code, _out, _err, wire = run_once(transport=transport)
    content = wire.messages[0][1]["content"]
    assert content.splitlines() == [
        "# Longbox weekly refresh",
        "## Wed 07 Jan 2026 12:00 CET",
        "",
        "Nothing new this week.",
        "",
        "Refreshed 12 ongoing volumes, used 4 API calls.",
    ]
    assert "@here" not in content


def test_a_drain_only_quiet_run_still_posts_exactly_one_message() -> None:
    """D241: quiet does not mean silent — the one message is still posted."""
    transport = FakeTransport(refresh=REFRESH_IDLE, drain=DRAIN_QUEUED)
    code, out, err, wire = run_once(transport=transport)
    assert code == 0
    assert err == ""
    assert len(wire.messages) == 1
    assert out.count("posted to webhook: HTTP 204") == 1
    content = wire.messages[0][1]["content"]
    assert content.startswith("# Longbox weekly refresh\n")
    assert "Nothing new this week." in content
    assert "@here" not in content


def test_a_raw_queue_without_valid_bullets_stays_quiet() -> None:
    """D241: a truthy raw queue is not news unless it yields a volume bullet."""
    transport = FakeTransport(
        refresh={
            "scope": "current",
            "planned_calls": 1,
            "volumes": 12,
            "queued": True,
            "queued_volumes": 2,
            "queue": ["Batman", None, 7],
            "reason": None,
        },
        drain=DRAIN_IDLE,
    )
    code, _out, _err, wire = run_once(transport=transport)
    assert code == 0
    assert len(wire.messages) == 1
    content = wire.messages[0][1]["content"]
    assert content.splitlines() == [
        "# Longbox weekly refresh",
        "## Wed 07 Jan 2026 12:00 CET",
        "",
        "Nothing new this week.",
        "",
        "Refreshed 12 ongoing volumes, used 1 API call.",
    ]
    assert "@here" not in content
    assert [route for route in wire.routes if weekly_refresh.is_page(route)] == []


def test_a_queue_of_malformed_mappings_stays_quiet_and_reads_no_pages() -> None:
    """D243: every queue entry must be API-shaped before it reads a page or pings."""
    malformed = [
        {},
        {"name": "Missing id"},
        {"cv_volume_id": 91098},
        {"cv_volume_id": 166619, "name": "   "},
        {"cv_volume_id": "796", "name": "String id"},
        {"cv_volume_id": True, "name": "Bool id"},
    ]
    transport = FakeTransport(
        refresh={
            "scope": "current",
            "planned_calls": 1,
            "volumes": 12,
            "queued": True,
            "queued_volumes": len(malformed),
            "queue": malformed,
            "reason": None,
        },
        drain=DRAIN_IDLE,
    )
    code, _out, _err, wire = run_once(transport=transport)
    assert code == 0
    assert len(wire.messages) == 1
    content = wire.messages[0][1]["content"]
    assert content.splitlines() == [
        "# Longbox weekly refresh",
        "## Wed 07 Jan 2026 12:00 CET",
        "",
        "Nothing new this week.",
        "",
        "Refreshed 12 ongoing volumes, used 1 API call.",
    ]
    assert not any(line.startswith("- ") for line in content.splitlines())
    assert "@here" not in content
    assert [route for route in wire.routes if weekly_refresh.is_page(route)] == []


def test_malformed_entries_mixed_with_a_valid_volume_keep_only_the_valid_bullet() -> None:
    """D243: a mixed queue reads and renders only the valid entry, and still pings."""
    valid = {"cv_volume_id": 91098, "name": "Batman", "reasons": []}
    malformed = [
        {},
        {"name": "Missing id"},
        {"cv_volume_id": 166619},
        {"cv_volume_id": 166619, "name": " \t "},
        {"cv_volume_id": "796", "name": "String id"},
        {"cv_volume_id": True, "name": "Bool id"},
    ]
    transport = FakeTransport(
        refresh={
            "scope": "current",
            "planned_calls": 1,
            "volumes": 12,
            "queued": True,
            "queued_volumes": 7,
            "queue": [malformed[0], valid, *malformed[1:]],
            "reason": None,
        },
        drain=DRAIN_IDLE,
    )
    code, _out, _err, wire = run_once(transport=transport)
    assert code == 0
    assert len(wire.messages) == 1
    content = wire.messages[0][1]["content"]
    assert content.splitlines() == [
        "# New Comic Day! Longbox weekly refresh @here",
        "## Wed 07 Jan 2026 12:00 CET",
        "",
        "- Batman #105",
        "",
        "Refreshed 12 ongoing volumes, used 1 API call.",
    ]
    pages = [route for route in wire.routes if weekly_refresh.is_page(route)]
    assert pages == ["/volumes/91098/page"]


def test_a_bare_name_bullet_still_pings() -> None:
    """D241: a failed page read keeps the bullet, and a bullet still pings."""
    transport = FakeTransport(fail_on="/volumes/91098/page")
    _code, _out, _err, wire = run_once(transport=transport)
    content = wire.messages[0][1]["content"]
    assert content.splitlines()[0] == "# New Comic Day! Longbox weekly refresh @here"
    assert "- Batman\n" in content
    assert "- Nightwing #87" in content


def test_ping_only_still_mentions_when_no_job_was_ever_recorded() -> None:
    """D241: ping-only always mentions, even with an empty fetch history."""
    transport = FakeTransport(statuses=[{"current": None, "last": None}])
    code, _out, _err, wire = run_once(["--ping-only"], transport=transport)
    assert code == 0
    assert len(wire.messages) == 1
    assert wire.messages[0][1]["content"].startswith("@here ")


def test_a_refusal_never_mentions_even_with_a_queued_volume() -> None:
    """D241: a refusal keeps the quiet title and quotes its reason, never pings."""
    refusal = "rolling hour is full (198/200)"
    transport = FakeTransport(
        refresh={
            "scope": "current",
            "planned_calls": 4,
            "volumes": 198,
            "queued": True,
            "queued_volumes": 1,
            "queue": [{"cv_volume_id": 91098, "name": "Batman", "reasons": []}],
            "reason": refusal,
        }
    )
    _code, _out, _err, wire = run_once(transport=transport)
    assert len(wire.messages) == 1
    content = wire.messages[0][1]["content"]
    assert refusal in content
    assert "@here" not in content
    assert content.startswith("# Longbox weekly refresh\n")
    assert not any(line.startswith("- ") for line in content.splitlines())


def test_a_nothing_queued_wednesday_stays_silent() -> None:
    """No news, no ping: a mention on a message that says nothing is noise (D236)."""
    transport = FakeTransport(refresh=REFRESH_IDLE, drain=DRAIN_IDLE)
    _code, _out, _err, wire = run_once(transport=transport)
    content = wire.messages[0][1]["content"]
    assert "@here" not in content
    assert content.startswith("# Longbox weekly refresh")
    assert "Nothing new this week." in content


def test_the_dry_run_prints_the_shape_it_would_have_posted() -> None:
    """The preview has to show the headline: it is the half the owner cannot hear."""
    out = io.StringIO()
    code = weekly_refresh.main(
        ["--dry-run"], env={}, now=IN_WINDOW, out=out, err=io.StringIO()
    )
    lines = out.getvalue().splitlines()
    assert code == 0
    assert "# New Comic Day! Longbox weekly refresh @here" in lines
    assert "## Wed 07 Jan 2026 12:00 CET" in lines
    assert "- Batman #105" in lines
    assert "- Nightwing #87" in lines
    assert weekly_refresh.webhook_payload("x") == {
        "content": "x",
        "allowed_mentions": {"parse": ["everyone"]},
    }


# ---------------------------------------------------------------------------
# The webhook's own answer (D234)
# ---------------------------------------------------------------------------

#: Discord's answer to a stale webhook token, in its own words and shape.
UNKNOWN_WEBHOOK = '{"message": "Unknown Webhook", "code": 10015}'


@pytest.mark.parametrize("status", [200, 204])
def test_a_posted_message_reports_the_http_status_it_got(status: int) -> None:
    transport = FakeTransport(webhook_status=status)
    code, out, err, wire = run_once(transport=transport)
    assert code == 0
    assert len(wire.messages) == 1
    assert f"posted to webhook: HTTP {status}" in out
    assert err == ""


@pytest.mark.parametrize("status", [400, 404])
def test_a_rejected_post_exits_one_with_the_status_and_the_bodys_words(
    status: int,
) -> None:
    """A green run must not mean "the TCP connection succeeded".

    `_send` turns an HTTP error into a `Reply` rather than raising, so dropping
    the reply made a 404 from a stale webhook token exit 0 in silence.
    """
    transport = FakeTransport(webhook_status=status, webhook_body=UNKNOWN_WEBHOOK)
    code, out, err, wire = run_once(transport=transport)
    assert code == 1
    assert len(wire.messages) == 1
    assert f"the message could not be posted: HTTP {status}" in err
    assert "Unknown Webhook" in err
    assert "posted to webhook" not in out
    # The URL carries the token: status and body only, never the address.
    assert WEBHOOK not in out + err


def test_the_reported_body_is_trimmed_to_one_line() -> None:
    transport = FakeTransport(
        webhook_status=404,
        webhook_body=f"\n\n   {UNKNOWN_WEBHOOK}   \n  \n",
    )
    _code, _out, err, _wire = run_once(transport=transport)
    assert err.count("\n") == 1, "one line, not the body's own whitespace"
    assert err.strip() == (
        f"the message could not be posted: HTTP 404 {UNKNOWN_WEBHOOK}"
    )


def test_a_rejection_with_an_empty_body_still_names_the_status() -> None:
    transport = FakeTransport(webhook_status=404, webhook_body="")
    _code, _out, err, _wire = run_once(transport=transport)
    assert err.strip() == "the message could not be posted: HTTP 404"


# ---------------------------------------------------------------------------
# The post is the system curl (D235)
# ---------------------------------------------------------------------------

#: What Cloudflare's edge answered the owner's urllib post with, and the status.
CLOUDFLARE_1010 = "error code: 1010"


class FakeRun:
    """The one process call `curl_post` makes, recorded instead of spawned.

    It stands in for `run_curl`, which stands in for `subprocess.run`: no test here
    needs a curl binary installed, and no test can reach Discord.
    """

    def __init__(self, stdout: str = "\n204", returncode: int = 0) -> None:
        self.stdout = stdout
        self.returncode = returncode
        #: (argv, stdin bytes, timeout) per spawned process.
        self.runs: list[tuple[list[str], bytes, float]] = []

    def __call__(
        self, argv: list[str], *, body: bytes, timeout: float
    ) -> subprocess.CompletedProcess:
        self.runs.append((argv, body, timeout))
        return subprocess.CompletedProcess(
            argv, self.returncode, self.stdout.encode("utf-8"), b""
        )


def install_curl(
    monkeypatch: pytest.MonkeyPatch, *, stdout: str = "\n204", returncode: int = 0
) -> FakeRun:
    """Hold the file's one process call: nothing is ever spawned by these pins."""
    runner = FakeRun(stdout=stdout, returncode=returncode)
    monkeypatch.setattr(weekly_refresh, "run_curl", runner)
    return runner


def test_the_post_is_one_system_curl_and_the_body_rides_on_stdin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The whole route: `run` -> transport.post_json -> curl_post -> argv + stdin."""
    runs = install_curl(monkeypatch, stdout="\n204")
    transport = FakeTransport(curl=weekly_refresh.curl_post)
    code, out, err, wire = run_once(transport=transport)
    assert code == 0
    assert len(runs.runs) == 1
    argv, stdin, timeout = runs.runs[0]
    assert argv == [
        "curl",
        "-sS",
        "-X",
        "POST",
        "-H",
        "Content-Type: application/json",
        "--data",
        "@-",
        "-w",
        "\n%{http_code}",
        WEBHOOK,
    ]
    # The body is on stdin, so `ps` never shows the message; the URL is argv,
    # which is exactly why no message ever prints it.
    assert stdin.decode("utf-8") not in argv
    # The body is the two-key payload D236 defines: the text, and the permission
    # that makes its `@here` a real mention.
    assert json.loads(stdin) == {
        "content": wire.messages[0][1]["content"],
        "allowed_mentions": {"parse": ["everyone"]},
    }
    assert timeout > 0
    assert "posted to webhook: HTTP 204" in out
    assert err == ""
    assert WEBHOOK not in out + err


def test_curl_post_splits_the_body_from_the_status_it_printed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_curl(monkeypatch, stdout=f"{UNKNOWN_WEBHOOK}\n404")
    reply = weekly_refresh.curl_post(WEBHOOK, '{"content": "hi"}')
    assert reply == weekly_refresh.Reply(404, UNKNOWN_WEBHOOK)


def test_a_multiline_body_keeps_its_newlines_under_the_printed_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = "<html>\n<body>nope</body>\n</html>"
    install_curl(monkeypatch, stdout=f"{page}\n502")
    reply = weekly_refresh.curl_post(WEBHOOK, "{}")
    assert reply.status == 502
    assert reply.body == page


def test_a_403_from_cloudflares_edge_exits_one_with_the_status_and_the_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The owner's failing run, pinned: 403, Cloudflare's words, run red."""
    install_curl(monkeypatch, stdout=f"{CLOUDFLARE_1010}\n403")
    transport = FakeTransport(curl=weekly_refresh.curl_post)
    code, out, err, _wire = run_once(transport=transport)
    assert code == 1
    assert err.strip() == (
        f"the message could not be posted: HTTP 403 {CLOUDFLARE_1010}"
    )
    assert "posted to webhook" not in out


def test_a_missing_curl_is_a_transport_error_the_run_reports(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing(argv: list[str], *, body: bytes, timeout: float) -> None:
        raise FileNotFoundError(2, "No such file or directory", argv[0])

    monkeypatch.setattr(weekly_refresh, "run_curl", missing)
    transport = FakeTransport(curl=weekly_refresh.curl_post)
    code, out, err, _wire = run_once(transport=transport)
    assert code == 1
    assert "the message could not be posted:" in err
    assert "curl was not found" in err
    assert WEBHOOK not in out + err


def test_a_curl_that_hangs_is_a_transport_error_without_the_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`TimeoutExpired`'s own text lists the argv, so it cannot be echoed."""

    def hang(argv: list[str], *, body: bytes, timeout: float) -> None:
        raise subprocess.TimeoutExpired(argv, timeout)

    monkeypatch.setattr(weekly_refresh, "run_curl", hang)
    transport = FakeTransport(curl=weekly_refresh.curl_post)
    code, out, err, _wire = run_once(transport=transport)
    assert code == 1
    assert "timed out" in err
    assert WEBHOOK not in out + err


@pytest.mark.parametrize(("stdout", "returncode"), [("", 6), ("\n000", 7)])
def test_a_curl_that_reports_no_http_status_is_a_transport_error(
    monkeypatch: pytest.MonkeyPatch, stdout: str, returncode: int
) -> None:
    install_curl(monkeypatch, stdout=stdout, returncode=returncode)
    transport = FakeTransport(curl=weekly_refresh.curl_post)
    code, out, err, _wire = run_once(transport=transport)
    assert code == 1
    assert f"(curl exit {returncode})" in err
    assert WEBHOOK not in out + err


@pytest.mark.parametrize(
    "stdout",
    [
        "\n204",
        f"{UNKNOWN_WEBHOOK}\n404",
        f"{CLOUDFLARE_1010}\n403",
        "<html>\ntoo many requests\n</html>\n429",
    ],
)
def test_no_stream_ever_carries_the_webhook_url(
    monkeypatch: pytest.MonkeyPatch, stdout: str
) -> None:
    """The URL holds the token: status and body are reported, the address never."""
    install_curl(monkeypatch, stdout=stdout)
    transport = FakeTransport(curl=weekly_refresh.curl_post)
    _code, out, err, _wire = run_once(transport=transport)
    seen = out + err
    assert WEBHOOK not in seen
    assert "not-a-real-token" not in seen


def test_the_webhook_post_is_curl_on_the_real_transport_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No urllib on the real class: `open_url` refuses, and the post still lands."""
    runs = install_curl(monkeypatch, stdout="\n204")
    transport = weekly_refresh.UrllibTransport("https://api.example.invalid")
    reply = transport.post_json(WEBHOOK, {"content": "hi"})
    assert reply == weekly_refresh.Reply(204, "")
    argv, stdin, _timeout = runs.runs[0]
    assert argv == weekly_refresh.curl_argv(WEBHOOK)
    assert json.loads(stdin) == {"content": "hi"}


def test_our_own_api_calls_still_go_through_urllib(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """curl is for the webhook only: the webhook edge rejects urllib (D235)."""
    asked: list[str] = []

    class Answer:
        status = 200

        def read(self) -> bytes:
            return b"{}"

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_exc: object) -> bool:
            return False

    def capture(request: object, _timeout: float) -> Answer:
        asked.append(request.get_full_url())
        return Answer()

    monkeypatch.setattr(weekly_refresh, "open_url", capture)
    runs = install_curl(monkeypatch)
    transport = weekly_refresh.UrllibTransport("https://api.example.invalid")
    reply = transport.api("GET", "/health", timeout=30.0)
    assert reply.status == 200
    assert asked == ["https://api.example.invalid/health"]
    assert runs.runs == []


def test_the_curl_call_is_pythons_own_subprocess_module() -> None:
    """A GitHub runner has no curl *package*: the binary is the system's."""
    assert weekly_refresh.subprocess is subprocess
    assert "subprocess" in sys.stdlib_module_names


# ---------------------------------------------------------------------------
# The modes
# ---------------------------------------------------------------------------


def test_ping_only_refreshes_nothing_and_queues_nothing() -> None:
    # One status read and no running job: the ping is a look, not a wait.
    transport = FakeTransport(statuses=[FINISHED])
    code, out, _err, wire = run_once(["--ping-only"], transport=transport)
    assert code == 0
    assert wire.routes == ["/health", "/session", "/fetches/status"]
    assert "/volumes/refresh" not in wire.routes
    assert "/volumes/queue/fetch" not in wire.routes
    assert "weekly ping" in wire.messages[0][1]["content"]
    assert "gate on" in out


def test_ping_only_may_run_outside_the_window() -> None:
    """It spends no ComicVine calls, so it is the safe manual check on any day."""
    transport = FakeTransport(statuses=[FINISHED])
    code, _out, _err, wire = run_once(
        ["--ping-only"], transport=transport, now=BEFORE_WINDOW
    )
    assert code == 0
    assert wire.routes == ["/health", "/session", "/fetches/status"]


def test_force_never_turns_the_ping_into_a_refresh() -> None:
    """The flag belongs to the window guard, not to the modes (D238)."""
    transport = FakeTransport(statuses=[FINISHED])
    code, _out, _err, wire = run_once(
        ["--ping-only", "--force"], transport=transport, now=BEFORE_WINDOW
    )
    assert code == 0
    assert wire.routes == ["/health", "/session", "/fetches/status"]


def test_force_comes_from_argv_and_never_from_the_environment() -> None:
    """Nothing in the runner's environment can force a run on a Tuesday."""
    parser = weekly_refresh.build_parser()
    forced = parser.parse_args(["--force"])
    plain = parser.parse_args([])
    assert weekly_refresh.resolve(forced, ENV, now=IN_WINDOW).force is True
    assert weekly_refresh.resolve(plain, ENV, now=IN_WINDOW).force is False


def test_dry_run_never_builds_a_transport_that_could_open_a_socket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Refused:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("the dry run built a real transport")

    monkeypatch.setattr(weekly_refresh, "UrllibTransport", Refused)
    out = io.StringIO()
    code = weekly_refresh.main(
        ["--dry-run"], env={}, now=IN_WINDOW, out=out, err=io.StringIO()
    )
    assert code == 0
    assert "dry run" in out.getvalue()
    assert "Batman" in out.getvalue()


def test_dry_run_prints_the_message_instead_of_posting_it() -> None:
    posted: list[tuple[str, dict]] = []

    class Watched(weekly_refresh.RecordedTransport):
        def post_json(self, url: str, payload: dict, **_kwargs: object):  # type: ignore[override]
            posted.append((url, payload))
            return weekly_refresh.Reply(204, "")

    out = io.StringIO()
    code = weekly_refresh.main(
        ["--dry-run"],
        env=ENV,
        transport=Watched(),
        now=IN_WINDOW,
        out=out,
        err=io.StringIO(),
    )
    assert code == 0
    assert posted == []
    assert "Refreshed 12 ongoing volumes, used 5 API calls." in out.getvalue()


def test_dry_run_still_prints_outside_the_window() -> None:
    """A dry run sends nothing, so there is no window for it to be inside.

    The pin exists because the exemption is a decision: the owner previewing the
    message at three in the afternoon must see it, and the message cannot spend a
    call from a socket that is never opened.
    """
    out = io.StringIO()
    code = weekly_refresh.main(
        ["--dry-run"], env={}, now=BEFORE_WINDOW, out=out, err=io.StringIO()
    )
    assert code == 0
    assert "Batman" in out.getvalue()


def test_the_real_transport_builds_the_request_the_api_expects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The fake transport answers too easily: the wire itself needs one pin.

    `open_url` is still replaced — with a recorder — so this stays a test of what
    urllib was *asked* to send: the absolute URL, the method, the JSON body, the
    header the gate reads, and the timeout that has to survive a cold start.
    """
    seen: dict[str, object] = {}

    class Answer:
        status = 200

        def read(self) -> bytes:
            return b'{"in_session": true, "token": "abc"}'

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_exc: object) -> bool:
            return False

    def capture(request: object, timeout: float) -> Answer:
        seen["request"] = request
        seen["timeout"] = timeout
        return Answer()

    monkeypatch.setattr(weekly_refresh, "open_url", capture)

    transport = weekly_refresh.UrllibTransport("https://api.example.invalid/")
    reply = transport.api(
        "POST", "/session", body={"secret": "s"}, token="t", timeout=75.0
    )

    request = seen["request"]
    assert reply.status == 200
    assert reply.payload()["token"] == "abc"
    assert seen["timeout"] == 75.0
    assert request.get_full_url() == "https://api.example.invalid/session"
    assert request.get_method() == "POST"
    assert request.data == b'{"secret": "s"}'
    # urllib capitalises a header key on the way in; HTTP reads it back case-blind.
    assert request.get_header("X-longbox-token") == "t"
    assert request.get_header("Content-type") == "application/json"


# ---------------------------------------------------------------------------
# The exit codes
# ---------------------------------------------------------------------------


def test_a_transport_failure_exits_non_zero_and_posts_nothing() -> None:
    transport = FakeTransport(fail_on="/volumes/refresh")
    code, _out, err, wire = run_once(transport=transport)
    assert code == 1
    assert "failed" in err
    assert wire.messages == []


def test_a_webhook_that_cannot_be_reached_exits_non_zero() -> None:
    class Mute(FakeTransport):
        def post_json(self, url: str, payload: dict, **_kwargs: object):  # type: ignore[override]
            raise weekly_refresh.TransportError(f"POST {url}: connection refused")

    code, _out, err, _wire = run_once(transport=Mute())
    assert code == 1
    assert "could not be posted" in err


def test_a_missing_secret_is_a_configuration_answer_not_a_request() -> None:
    code, _out, err, wire = run_once(env={weekly_refresh.WEBHOOK_ENV: WEBHOOK})
    assert code == 2
    assert weekly_refresh.SECRET_ENV in err
    assert wire.calls == []


def test_an_unset_webhook_still_prints_and_still_exits_zero() -> None:
    code, out, err, wire = run_once(env={weekly_refresh.SECRET_ENV: SECRET})
    assert code == 0
    assert wire.messages == []
    assert "Refreshed 12 ongoing volumes, used 4 API calls." in out
    assert weekly_refresh.WEBHOOK_ENV in err


# ---------------------------------------------------------------------------
# The secrets, and the imports
# ---------------------------------------------------------------------------


def test_the_secret_and_the_token_are_never_printed() -> None:
    _code, out, err, wire = run_once()
    seen = out + err + json.dumps([payload for _url, payload in wire.messages])
    assert SECRET not in seen
    assert TOKEN not in seen


def test_the_script_imports_only_the_standard_library() -> None:
    """A GitHub runner has no `pip install`: every import must ship with Python."""
    source = (ROOT / "scripts" / "weekly_refresh.py").read_text(encoding="utf-8")
    roots = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    assert roots - {"__future__"} <= set(sys.stdlib_module_names)
    # The five the block names by hand, because they are the whole dependency story.
    assert {"urllib", "json", "argparse", "zoneinfo", "datetime"} <= roots
