"""P9: one bounded process-local snapshot of the Library gallery.

The problem: Neon suspends when idle, and the first gallery read after a suspend
pays the wake-up — measured 1689 ms cold against 181 ms warm (reports/P9-baseline.md).
The claim: after a successful gallery read, an authorized return to Library can
receive the gallery before Neon wakes, with no idle database traffic and no change
to the payload or the session gate.

The shape, per spec/MILESTONES.md P9:

- ONE snapshot, held in this process. The deployment is a single owner on a
  single uvicorn worker, so one entry is the whole cache; memory is bounded by
  one gallery payload (about 84 kB of JSON, measured).
- The route consults it after the access gate has run (app.py's middleware runs
  before routing) and before any database connection is opened: the gallery route
  declares no `Connection` dependency, so a hit opens none.
- Fresh for about a minute: served with no refresh. Aging (up to a hard 24-hour
  bound): served immediately, and one coalesced background refresh runs on its
  own short-lived connection — on demand only, never periodically, one at a time.
- Beyond the hard bound, or across a server-day change (the release estimates are
  date-dependent), or under a different DATABASE_URL: a miss, loaded exactly as
  the uncached route always loaded, errors included.
- Writes invalidate post-commit (deps.get_conn's teardown, after the connection
  context exits) and so does every fetch job outcome (fetch_jobs.finish),
  including failure after partial commits. A generation counter stops an
  in-flight refresh that read before a write from repopulating stale data.
- Each load captures its start day and the exact connection URL/day. Foreground
  and refresh fills are stored only while those identities and the generation
  still match; a mismatch leaves an older entry available only to its own identity.

Limitations, documented per the milestone: an out-of-band database edit (psql, a
script) is invisible until the fresh period passes and a refresh runs, or the
hard bound forces a reload; a process restart starts empty (the first read is a
miss, as today); multiple workers would each hold their own snapshot and a write
invalidates only the worker that served it — the deployment is single-worker.

The snapshot is OFF by default in a test process: the suite writes behind the
app's back (direct SQL on its own connection) and reads the gallery straight
after, which a process-local snapshot cannot see. The harness marks every test
process with LONGBOX_TEST_DSN and names every suite database with the _test
suffix; either signal keeps the snapshot off, so the existing modules keep their
immediate visibility unchanged. LONGBOX_GALLERY_CACHE is the testing lever (like
LONGBOX_COOKIE_SECURE), not a deployment one: production needs no configuration
change, and a test that means to exercise the snapshot sets it to 1.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from dataclasses import dataclass
from datetime import date
from urllib.parse import urlsplit

import psycopg
from fastapi import HTTPException

from longbox.api.library import LibraryGallery, load_gallery

log = logging.getLogger("longbox.gallery")

#: The testing lever. "0"/"false"/"no" forces the snapshot off, "1"/"true"/"yes"
#: forces it on; unset means the default rule in _enabled() applies.
CACHE_ENV = "LONGBOX_GALLERY_CACHE"

#: About a minute: a hit younger than this is served with no refresh at all.
FRESH_SECONDS = 60.0

#: The hard age bound. Older than this, the snapshot is a miss and the read loads
#: in the foreground, exactly as the uncached route always did.
HARD_EXPIRY_SECONDS = 24 * 60 * 60.0

#: The harness's suffix for suite databases (tests/harness.py SUFFIX). A database
#: named with it is a disposable copy, and the suite reads straight after writing
#: behind the app's back — so the snapshot stays off there by default.
TEST_DB_SUFFIX = "_test"


def _now() -> float:
    """The monotonic clock. A module-level seam so tests can age a snapshot."""
    return time.monotonic()


def _today() -> date:
    """The server day. A seam so tests can roll the day over."""
    return date.today()


@dataclass(frozen=True)
class _Identity:
    """The database and server day a load belongs to."""

    digest: str
    day: date


_load_state = threading.local()


def _digest(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()


def _dsn_digest() -> str:
    """Which database the snapshot belongs to. A hash: the DSN is never logged."""
    return _digest(os.environ.get("DATABASE_URL") or "")


def _current_identity() -> _Identity:
    return _Identity(digest=_dsn_digest(), day=_today())


def _start_load() -> _Identity:
    """Capture the request identity and clear any earlier connection identity."""
    _load_state.actual = None
    return _current_identity()


def _connect() -> psycopg.Connection:
    """A short-lived connection of the snapshot's own, never the request's."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        # The same refusal deps.get_conn has always raised, so a miss behaves
        # exactly like the uncached route, errors included.
        raise HTTPException(status_code=500, detail="DATABASE_URL is not set")
    day = _today()
    conn = psycopg.connect(url)
    # Bind the load to the exact URL and day used to open this connection, not
    # to whatever the environment or clock says when the load eventually ends.
    _load_state.actual = _Identity(digest=_digest(url), day=day)
    return conn


def _enabled() -> bool:
    """Whether this process serves the snapshot at all (see the module docstring)."""
    override = (os.environ.get(CACHE_ENV) or "").strip().lower()
    if override in {"0", "false", "no"}:
        return False
    if override in {"1", "true", "yes"}:
        return True
    if os.environ.get("LONGBOX_TEST_DSN"):
        return False
    name = urlsplit(os.environ.get("DATABASE_URL") or "").path.lstrip("/")
    return not name.endswith(TEST_DB_SUFFIX)


@dataclass
class _Entry:
    """One snapshot: the payload and what must still hold for it to be served."""

    payload: LibraryGallery
    stored: float  # _now() at store time
    day: date  # the server day its release estimates were computed on
    digest: str  # the database it was loaded from
    generation: int  # the invalidation generation it was loaded under


_lock = threading.Lock()
#: Serializes foreground loads so concurrent misses coalesce into one.
_load_lock = threading.Lock()
_entry: _Entry | None = None
_generation = 0
_refreshing = False


def serve() -> LibraryGallery:
    """Answer one gallery read: snapshot hit, or a foreground load on a miss.

    Called from the route, after the access gate has authorized the request.
    A hit opens no database connection; an aging hit also starts at most one
    background refresh and returns without waiting for it.
    """
    global _refreshing
    if not _enabled():
        return _load()
    now = _now()
    today = _today()
    digest = _dsn_digest()
    payload: LibraryGallery | None = None
    refresh = False
    with _lock:
        entry = _entry
        if entry is not None and entry.digest == digest and entry.day == today:
            age = now - entry.stored
            if age < FRESH_SECONDS:
                return entry.payload
            if age < HARD_EXPIRY_SECONDS:
                payload = entry.payload
                if not _refreshing:
                    _refreshing = True
                    refresh = True
    if payload is not None:
        if refresh:
            threading.Thread(
                target=_refresh, name="longbox-gallery-refresh", daemon=True
            ).start()
        return payload
    return _load_foreground()


def _load() -> LibraryGallery:
    """One gallery load on a short-lived connection of this module's own."""
    with _connect() as conn:
        return load_gallery(conn)


def _store_if_safe(
    payload: LibraryGallery,
    started: _Identity,
    generation: int,
    *,
    previous: _Entry | None = None,
    refresh: bool = False,
) -> None:
    """Store a fill only if its connection, day and generation still agree.

    A direct loader fake has no connection metadata, so its start identity is
    the conservative fallback. Real loads record the exact connection identity
    in _connect. A refresh must also still own the entry it started from; this
    prevents an older refresh from overwriting a newer fill.
    """
    global _entry
    actual = getattr(_load_state, "actual", None) or started
    with _lock:
        completed = _current_identity()
        if _generation != generation or actual != started or completed != started:
            return
        if refresh and (
            previous is None
            or _entry is not previous
            or previous.digest != started.digest
            or previous.day != started.day
            or previous.generation != generation
        ):
            return
        _entry = _Entry(
            payload=payload,
            stored=_now(),
            day=started.day,
            digest=actual.digest,
            generation=generation,
        )


def _load_foreground() -> LibraryGallery:
    """A miss: load, and store only if its identity and generation still hold.

    Concurrent misses coalesce on _load_lock: the waiters re-check the snapshot
    once they hold it and serve what the first loader stored. A load that crosses
    a database/day boundary still answers its own caller, but is not cached for
    a different identity; the next request retries under its own identity.
    """
    with _load_lock:
        now = _now()
        started = _start_load()
        with _lock:
            entry = _entry
            if (
                entry is not None
                and entry.digest == started.digest
                and entry.day == started.day
                and now - entry.stored < HARD_EXPIRY_SECONDS
            ):
                return entry.payload
            generation = _generation
        payload = _load()
        _store_if_safe(payload, started, generation)
        return payload


def _refresh() -> None:
    """The aging hit's background refresh: one connection, one load, one store.

    Runs on its own daemon thread. A failure keeps the previous snapshot and is
    retried by the next aging hit; the store is skipped when a write invalidated
    while the load was in flight, or when its database/day identity changed, so
    pre-write or misidentified data can never be put back.
    """
    global _refreshing
    try:
        started = _start_load()
        with _lock:
            generation = _generation
            previous = _entry
        payload = _load()
        _store_if_safe(
            payload,
            started,
            generation,
            previous=previous,
            refresh=True,
        )
    except Exception as exc:  # noqa: BLE001 - a background refresh must always end
        # The type name only: an exception message can carry connection details.
        log.warning(
            "gallery refresh failed (%s); keeping the previous snapshot",
            type(exc).__name__,
        )
    finally:
        with _lock:
            _refreshing = False


def invalidate() -> None:
    """Drop the snapshot. Called post-commit by writers and by job completion.

    Bumping the generation is what stops an in-flight refresh or foreground load
    that read before the write from storing its obsolete payload afterwards.
    """
    global _entry, _generation
    with _lock:
        _generation += 1
        _entry = None


def reset() -> None:
    """Drop the snapshot and any refresh state. Tests; a restart starts empty."""
    global _entry, _generation, _refreshing
    with _lock:
        _entry = None
        _generation += 1
        _refreshing = False
