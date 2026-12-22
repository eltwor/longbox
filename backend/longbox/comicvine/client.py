"""Minimal ComicVine client: budgeted, logged, secret-free.

Every request carries a descriptive User-Agent. The API key stays in the URL
we send and never in the endpoint we log or in an error message. A 420/429
response is honoured by sleeping for Retry-After (or a minute) and retrying,
and every attempt is written to `cv.request_log` so the hourly spend is visible.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

DEFAULT_BASE_URL = "https://comicvine.gamespot.com/api"
USER_AGENT = "Longbox/0.1 (personal comic catalogue; contact: local user)"
ISSUE_FIELDS = "id,issue_number,cover_date,store_date,name,image"
HOURLY_LIMIT = 200
PAGE_SIZE = 100
RETRY_AFTER_DEFAULT = 60.0

Transport = Callable[[str, dict[str, str]], tuple[int, dict[str, str], bytes]]


class ComicVineError(RuntimeError):
    """A request failed, without ever carrying the API key or full URL."""


class BudgetExceeded(ComicVineError):
    """The planned call budget would be exceeded; stop instead of waiting."""


@dataclass(frozen=True, slots=True)
class ComicVineIssue:
    cv_issue_id: int
    cv_volume_id: int
    issue_number: str
    cover_date: str | None
    store_date: str | None
    issue_name: str | None
    cover_url: str | None
    cover_sentinel: bool = False


class Budget(Protocol):
    def before_request(self) -> None: ...

    def log(self, endpoint: str, status: int | None) -> None: ...


@dataclass
class RecordingBudget:
    """In-memory budget for recorded runs and tests; no database needed."""

    requests: list[tuple[str, int | None]] = field(default_factory=list)
    waits: int = 0

    def before_request(self) -> None:
        self.waits += 1

    def log(self, endpoint: str, status: int | None) -> None:
        self.requests.append((endpoint, status))


def budget_wait_seconds(
    request_times: Sequence[datetime],
    now: datetime,
    limit: int = HOURLY_LIMIT,
) -> float:
    """Seconds to wait before a request fits in the rolling hour, or 0."""
    window_start = now - timedelta(hours=1)
    recent = sorted(moment for moment in request_times if moment > window_start)
    if len(recent) < limit:
        return 0.0
    freeing = recent[len(recent) - limit]
    return max(0.0, (freeing + timedelta(hours=1) - now).total_seconds() + 1.0)


class RequestBudget:
    """Persistent rolling-hour budget backed by cv.request_log."""

    def __init__(
        self,
        conn,
        limit: int = HOURLY_LIMIT,
        clock: Callable[[], datetime] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        wait_on_limit: bool = True,
        max_calls: int | None = None,
    ) -> None:
        self.conn = conn
        self.limit = limit
        self.clock = clock or (lambda: datetime.now(UTC))
        self.sleep = sleep
        self.wait_on_limit = wait_on_limit
        self.max_calls = max_calls
        self.logged = 0

    def _recent(self) -> list[datetime]:
        with self.conn.cursor() as cur:
            cur.execute(
                "select requested_at from cv.request_log "
                "where requested_at > %s order by requested_at",
                (self.clock() - timedelta(hours=1),),
            )
            return [row[0] for row in cur.fetchall()]

    def before_request(self) -> None:
        if self.max_calls is not None and self.logged >= self.max_calls:
            raise BudgetExceeded(f"planned call cap reached ({self.max_calls})")
        while True:
            wait = budget_wait_seconds(self._recent(), self.clock(), self.limit)
            if wait <= 0:
                return
            if not self.wait_on_limit:
                raise BudgetExceeded("hourly budget would be exceeded")
            self.sleep(wait)

    def log(self, endpoint: str, status: int | None) -> None:
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.execute(
                "insert into cv.request_log (endpoint, status) values (%s, %s)",
                (endpoint, status),
            )
        self.logged += 1

    def hourly_count(self) -> int:
        with self.conn.cursor() as cur:
            cur.execute(
                "select count(*) from cv.request_log where requested_at > %s",
                (self.clock() - timedelta(hours=1),),
            )
            return cur.fetchone()[0]


def urllib_transport(
    url: str, headers: dict[str, str]
) -> tuple[int, dict[str, str], bytes]:
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), exc.read()
    except urllib.error.URLError as exc:
        raise ComicVineError(f"network error: {exc.reason}") from None


def retry_after_seconds(
    headers: dict[str, str], default: float = RETRY_AFTER_DEFAULT
) -> float:
    for name, value in headers.items():
        if name.casefold() == "retry-after":
            try:
                return max(0.0, float(value))
            except (TypeError, ValueError):
                return default
    return default


def parse_issue(raw: dict, volume_id: int) -> ComicVineIssue:
    number = raw.get("issue_number")
    image = raw.get("image")
    image_url = image.get("super_url") if isinstance(image, dict) else None
    sentinel = bool(image_url and "img_broken.png" in image_url)
    return ComicVineIssue(
        cv_issue_id=int(raw["id"]),
        cv_volume_id=int(volume_id),
        issue_number="" if number is None else str(number),
        cover_date=raw.get("cover_date") or None,
        store_date=raw.get("store_date") or None,
        issue_name=raw.get("name") or None,
        cover_url=image_url if image_url and not sentinel else None,
        cover_sentinel=sentinel,
    )


class ComicVineClient:
    def __init__(
        self,
        api_key: str,
        *,
        transport: Transport | None = None,
        budget: Budget | None = None,
        base_url: str = DEFAULT_BASE_URL,
        user_agent: str = USER_AGENT,
        sleep: Callable[[float], None] = time.sleep,
        max_attempts: int = 6,
    ) -> None:
        if not api_key:
            raise ComicVineError("COMICVINE_API_KEY is not set")
        self._api_key = api_key
        self.transport = transport or urllib_transport
        self.budget = budget
        self.base_url = base_url.rstrip("/")
        self.user_agent = user_agent
        self.sleep = sleep
        self.max_attempts = max_attempts

    def _url(self, path: str, params: dict[str, object]) -> str:
        query = dict(params)
        query["api_key"] = self._api_key
        query["format"] = "json"
        return f"{self.base_url}/{path.lstrip('/')}?{urllib.parse.urlencode(query)}"

    def _endpoint(self, path: str, params: dict[str, object]) -> str:
        public = {key: value for key, value in params.items() if key != "api_key"}
        return f"{path.lstrip('/')}?{urllib.parse.urlencode(sorted(public.items()))}"

    def get(self, path: str, params: dict[str, object]) -> dict:
        endpoint = self._endpoint(path, params)
        url = self._url(path, params)
        for attempt in range(self.max_attempts):
            if self.budget is not None:
                self.budget.before_request()
            try:
                status, headers, body = self.transport(
                    url, {"User-Agent": self.user_agent}
                )
            except ComicVineError:
                if self.budget is not None:
                    self.budget.log(endpoint, None)
                raise
            if self.budget is not None:
                self.budget.log(endpoint, status)
            if status in (420, 429):
                if attempt + 1 >= self.max_attempts:
                    raise ComicVineError(
                        f"{endpoint} still rate-limited after {self.max_attempts} attempts"
                    )
                self.sleep(retry_after_seconds(headers))
                continue
            if status != 200:
                raise ComicVineError(f"{endpoint} returned HTTP {status}")
            try:
                payload = json.loads(body.decode("utf-8")) if body else {}
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ComicVineError(f"{endpoint} returned invalid JSON") from exc
            if payload.get("status_code") != 1 or payload.get("error") not in (
                None,
                "OK",
            ):
                raise ComicVineError(
                    f"{endpoint} returned API error {payload.get('error')!r}"
                )
            return payload
        raise ComicVineError(f"{endpoint} could not be fetched")


def fetch_volume_issues(
    client: ComicVineClient,
    volume_id: int,
    page_size: int = PAGE_SIZE,
) -> list[ComicVineIssue]:
    issues: list[ComicVineIssue] = []
    seen: set[int] = set()
    offset = 0
    while True:
        payload = client.get(
            "issues/",
            {
                "filter": f"volume:{volume_id}",
                "field_list": ISSUE_FIELDS,
                "limit": page_size,
                "offset": offset,
            },
        )
        results = payload.get("results") or []
        for raw in results:
            issue = parse_issue(raw, volume_id)
            if issue.cv_issue_id not in seen:
                seen.add(issue.cv_issue_id)
                issues.append(issue)
        offset += len(results)
        total = int(payload.get("number_of_total_results") or 0)
        if not results or offset >= total:
            return issues


def fetch_issue(client: ComicVineClient, cv_issue_id: int) -> ComicVineIssue:
    """One issue's own page, in the fields a list row carries (D24).

    A `cv.issue` row is what makes a read mark nameable: its number, its dates, its
    cover and — through `cv_volume_id` — the series that holds it. A read imported
    from a library file can name an issue that no volume fetch has ever listed, so
    there is nothing to join to; this asks the issue's page for exactly the list
    fields and no more. `volume` is the one field the list response does not need
    and this one cannot do without: it is how the issue finds its volume.
    """
    payload = client.get(
        f"issue/4000-{cv_issue_id}/",
        {"field_list": f"{ISSUE_FIELDS},volume"},
    )
    results = payload.get("results")
    raw = results if isinstance(results, dict) else {}
    volume = raw.get("volume")
    volume_id = volume.get("id") if isinstance(volume, dict) else None
    if not raw or volume_id is None:
        raise ComicVineError(f"issue {cv_issue_id} came back without a volume")
    return parse_issue(raw, int(volume_id))


class RecordedTransport:
    """Serve recorded API pages in order; never touches the network."""

    def __init__(self, pages: Sequence[dict]) -> None:
        self.pages = list(pages)
        self.index = 0

    @classmethod
    def from_file(cls, path: Path) -> RecordedTransport:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return cls(payload["pages"])

    def __call__(
        self, url: str, headers: dict[str, str]
    ) -> tuple[int, dict[str, str], bytes]:
        page = (
            self.pages[self.index]
            if self.index < len(self.pages)
            else {
                "status_code": 1,
                "error": "OK",
                "results": [],
                "number_of_total_results": 0,
            }
        )
        self.index += 1
        return 200, {}, json.dumps(page).encode("utf-8")


class RecordedKeyedTransport:
    """Serve recorded API pages keyed by resource path, not by call order.

    `/volume/4050-X/` and `/issue/4000-Y/` are single-resource pages fetched by id,
    so a recorded run should not depend on the order the queue happens to use.
    Keys look like `volume/4050-166619` and `issue/4000-1234`; an unknown resource
    answers with an empty page, so a missing fixture fails a test instead of
    silently serving another resource's data.
    """

    def __init__(self, pages: dict[str, dict]) -> None:
        self.pages = dict(pages)
        self.requested: list[str] = []

    @classmethod
    def from_file(cls, path: Path) -> RecordedKeyedTransport:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return cls(payload.get("pages") or {})

    @staticmethod
    def key_for(url: str) -> str:
        parsed = urllib.parse.urlparse(url)
        marker = parsed.path.split("/api/", 1)[-1]
        return marker.strip("/")

    def __call__(
        self, url: str, headers: dict[str, str]
    ) -> tuple[int, dict[str, str], bytes]:
        key = self.key_for(url)
        self.requested.append(key)
        page = self.pages.get(key) or {
            "status_code": 1,
            "error": "OK",
            "results": {},
        }
        return 200, {}, json.dumps(page).encode("utf-8")


class RecordedListTransport:
    """Serve batched list calls keyed by their whole endpoint, path and query.

    A chunk's identity is its query, not its position: `characters/?filter=id:1|2…`
    and `characters/?filter=id:3|4…` are different pages, and a recorded run must
    answer exactly the chunk it asked for — D40's 30-call plan is only checkable if
    the fixture can say which call it was. Keys are the endpoint with the api key
    stripped and the parameters sorted, which is what `ComicVineClient._endpoint`
    builds; `endpoint_of` is here so a caller can predict one without a client.

    An unknown endpoint answers with an empty page, so a missing fixture fails a test
    instead of silently serving another chunk's portraits.
    """

    def __init__(self, pages: dict[str, dict]) -> None:
        self.pages = dict(pages)
        self.requested: list[str] = []

    @classmethod
    def from_file(cls, path: Path) -> RecordedListTransport:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return cls(payload.get("pages") or {})

    @staticmethod
    def endpoint_of(url: str) -> str:
        """The resource and query a call asked for, without the client's own knobs.

        `api_key` and `format` are how the client talks, not what it is asking for,
        and the trailing slash of a detail path is punctuation. Two calls that
        differ in nothing else are the same key.
        """
        parsed = urllib.parse.urlparse(url)
        path = parsed.path.split("/api/", 1)[-1].strip("/")
        params = {
            key: value
            for key, value in urllib.parse.parse_qsl(parsed.query)
            if key not in ("api_key", "format")
        }
        query = urllib.parse.urlencode(sorted(params.items()))
        return f"{path}?{query}" if query else path

    def __call__(
        self, url: str, headers: dict[str, str]
    ) -> tuple[int, dict[str, str], bytes]:
        endpoint = self.endpoint_of(url)
        self.requested.append(endpoint)
        page = self.pages.get(endpoint) or {
            "status_code": 1,
            "error": "OK",
            "results": [],
            "number_of_total_results": 0,
        }
        return 200, {}, json.dumps(page).encode("utf-8")


class RecordedDiscoveryTransport:
    """Serve the discovery pages a recorded run needs: one publisher page, then
    the volume batches in order.

    The two call kinds are keyed by their resource path rather than by call
    order, so `--load` and `--enrich` can share one fixture without depending on
    which one ran first. `requested` keeps the endpoint of every call, with the
    api key stripped, so a test can assert on the query the module actually
    sent.
    """

    def __init__(self, publisher: dict, volumes: Sequence[dict]) -> None:
        self.publisher = publisher
        self.volumes = list(volumes)
        self.index = 0
        self.requested: list[str] = []

    @classmethod
    def from_file(cls, path: Path) -> RecordedDiscoveryTransport:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return cls(payload.get("publisher") or {}, payload.get("volumes") or [])

    @staticmethod
    def endpoint(url: str) -> str:
        parsed = urllib.parse.urlparse(url)
        path = parsed.path.split("/api/", 1)[-1]
        params = {
            key: value
            for key, value in urllib.parse.parse_qsl(parsed.query)
            if key != "api_key"
        }
        return f"{path}?{urllib.parse.urlencode(sorted(params.items()))}"

    def __call__(
        self, url: str, headers: dict[str, str]
    ) -> tuple[int, dict[str, str], bytes]:
        endpoint = self.endpoint(url)
        self.requested.append(endpoint)
        if endpoint.startswith("publisher/"):
            page = self.publisher
        else:
            page = (
                self.volumes[self.index]
                if self.index < len(self.volumes)
                else {
                    "status_code": 1,
                    "error": "OK",
                    "results": [],
                    "number_of_total_results": 0,
                }
            )
            self.index += 1
        return 200, {}, json.dumps(page).encode("utf-8")
