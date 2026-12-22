"""Shared FastAPI dependencies: the database connection, the recorded
transports, the row helpers and the models more than one router answers with.

`app.py` builds the app; everything here is what two or more modules of
`longbox.api.routers` import instead of each declaring its own copy.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Annotated

import psycopg
from fastapi import (
    Depends,
    HTTPException,
    Request,
)
from pydantic import BaseModel

from longbox.api import fetch_jobs, gallery_cache
from longbox.api.editions import load_edition_contents
from longbox.api.volumes import ReadsFetchPlan
from longbox.comicvine.client import (
    RecordedKeyedTransport,
    RecordedTransport,
    RequestBudget,
    Transport,
)


#: Methods that never write. Anything else drops the P9 gallery snapshot.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class _InvalidatingConnection(psycopg.Connection):
    """A request connection that drops the P9 gallery snapshot when it commits.

    The hook runs after the real commit, so the snapshot is only ever invalidated
    post-commit. For routes that commit explicitly it fires inside the handler —
    before the response is sent, so the client's next read cannot race it. For
    routes that leave the commit to the context exit it fires there instead, and
    get_conn's finally backstops both. Read-only requests get a plain connection:
    their context exit commits a read-only transaction and must not invalidate.
    """

    def commit(self) -> None:
        super().commit()
        gallery_cache.invalidate()


def get_conn(request: Request) -> Iterator[psycopg.Connection]:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise HTTPException(status_code=500, detail="DATABASE_URL is not set")
    connection_class = (
        psycopg.Connection
        if request.method in SAFE_METHODS
        else _InvalidatingConnection
    )
    try:
        with connection_class.connect(url) as conn:
            yield conn
    finally:
        # P9 backstop: a mutating request invalidates even when its transaction
        # rolled back (a failed write wrote nothing, but a conservative extra
        # reload is cheaper than a stale card). The commit hook above is the
        # primary path; this covers everything else.
        if request.method not in SAFE_METHODS:
            gallery_cache.invalidate()


Connection = Annotated[psycopg.Connection, Depends(get_conn)]


class ReadState(BaseModel):
    canonical_issue_id: int
    read: bool
    read_at: date | None
    # C2: the edition the owner says they read it in, if they said. Null means
    # "work it out from the month".
    read_via_edition_id: int | None = None
    read_via_kind: str | None = None


class ReadWrite(BaseModel):
    read_at: date | None = None


class OwnedWrite(BaseModel):
    """The body of a custom-edition ownership change; default true is not implied."""

    owned: bool


def get_fetch_transport() -> Transport | None:
    """`None` is the live transport; a recorded file makes a run offline.

    Recorded pages are the same mode `fetch.py --recorded` has, so an offline
    run is a configuration, not a backdoor: the endpoint cannot tell the
    difference and the recorded run spends no real budget.
    """
    path = os.environ.get("LONGBOX_CV_RECORDED")
    return RecordedTransport.from_file(Path(path)) if path else None


TransportDep = Annotated[Transport | None, Depends(get_fetch_transport)]


def get_issue_detail_transport() -> RecordedKeyedTransport | None:
    """D14's recorded issue-detail pages, keyed by resource path.

    A deep fetch asks for `issue/4000-<id>/` by id, one per issue, so its fixture
    is keyed rather than ordered: the volume-list recording above answers in call
    order and would serve the wrong issue's page here.
    """
    path = os.environ.get("LONGBOX_CV_RECORDED_ISSUES")
    return RecordedKeyedTransport.from_file(Path(path)) if path else None


IssueTransportDep = Annotated[
    RecordedKeyedTransport | None, Depends(get_issue_detail_transport)
]


def get_character_detail_transport() -> RecordedKeyedTransport | None:
    """D41's recorded character pages, keyed by resource path.

    A character fetch asks for `character/4005-<id>/` by id, so its fixture is keyed
    rather than ordered, exactly like the issue-detail one above.
    """
    path = os.environ.get("LONGBOX_CV_RECORDED_CHARACTERS")
    return RecordedKeyedTransport.from_file(Path(path)) if path else None


CharacterTransportDep = Annotated[
    RecordedKeyedTransport | None, Depends(get_character_detail_transport)
]


#: D43: the one slot is taken. The same sentence from every deep-fetch route, so a
#: page can print the reason without knowing which button asked.
RUNNING_REASON = "a fetch is already running"


#: How many issue pages one "Deep fetch" click may ask for. A request cannot hold a
#: connection for the 18 s a paced run waits between calls, so the endpoint spends a
#: bounded slice and leaves the rest queued: the queue is the set of issues with no
#: `cv.credit_fetch` row, so the next click plans exactly the remainder.
DEEP_BATCH = 25


def _require_issue(conn: psycopg.Connection, issue_id: int) -> None:
    with conn.cursor() as cur:
        cur.execute("select 1 from canonical_issue where id = %s", (issue_id,))
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="canonical issue not found")


def _require_series(conn: psycopg.Connection, series_id: int) -> None:
    with conn.cursor() as cur:
        cur.execute("select 1 from canonical_series where id = %s", (series_id,))
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="canonical series not found")


def _require_edition(conn: psycopg.Connection, edition_id: int) -> None:
    with conn.cursor() as cur:
        cur.execute("select 1 from canonical_edition where id = %s", (edition_id,))
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="canonical edition not found")


def _require_creator(conn: psycopg.Connection, creator_id: int) -> None:
    with conn.cursor() as cur:
        cur.execute("select 1 from canonical_creator where id = %s", (creator_id,))
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="canonical creator not found")


def _read_state(conn: psycopg.Connection, issue_id: int) -> ReadState:
    with conn.cursor() as cur:
        cur.execute(
            "select read_at, read_via_edition_id, read_via_kind "
            "from user_issue_read where canonical_issue_id = %s",
            (issue_id,),
        )
        row = cur.fetchone()
    read_at = row[0] if row else None
    return ReadState(
        canonical_issue_id=issue_id,
        read=read_at is not None,
        read_at=read_at,
        read_via_edition_id=row[1] if row else None,
        read_via_kind=row[2] if row else None,
    )


def _flag(conn: psycopg.Connection, table: str, column: str, key: int) -> bool:
    with conn.cursor() as cur:
        cur.execute(f"select 1 from {table} where {column} = %s", (key,))
        return cur.fetchone() is not None


def _tags(conn: psycopg.Connection, series_id: int) -> list[str]:
    with conn.cursor() as cur:
        cur.execute(
            "select tag from user_series_tag where canonical_series_id = %s "
            "order by tag",
            (series_id,),
        )
        return [row[0] for row in cur.fetchall()]


def _fetch_missing_cv_plan(
    conn: Connection, edition_id: int, custom: bool, transport: RecordedKeyedTransport | None
) -> ReadsFetchPlan:
    """D206: enqueue one book's unfetched CV pages into the same one-slot queue.

    The plan is the contents' own `needs_fetch` rows, in the order the pane lists
    them — `load_edition_contents` computes both sides of the same query, so the
    count the pane printed and the ids this pass plans cannot disagree. The pass is
    `run_missing_cv`, the same one `/reads/missing-cv/fetch` runs, with the same
    rolling-hour check and the same refusal shape (202, `queued: false`, a reason).
    """
    payload = load_edition_contents(conn, edition_id, custom=custom)
    if payload is None:
        raise HTTPException(
            status_code=404,
            detail="user edition not found" if custom else "canonical edition not found",
        )
    ids = [
        issue.cv_issue_id
        for group in payload.groups
        for issue in group.issues
        if issue.needs_fetch and issue.cv_issue_id is not None
    ]
    planned = len(ids)
    if not planned:
        return ReadsFetchPlan(
            planned_calls=0,
            queued=False,
            reason="every issue in this book has its CV page",
        )

    probe = RequestBudget(conn)
    used = probe.hourly_count()
    if used + planned > probe.limit:
        return ReadsFetchPlan(
            planned_calls=planned,
            queued=False,
            reason=(
                f"rolling hour cannot hold this pass "
                f"({used}/{probe.limit} used, {planned} needed)"
            ),
        )

    api_key = os.environ.get("COMICVINE_API_KEY")
    if transport is None and not api_key:
        return ReadsFetchPlan(
            planned_calls=planned,
            queued=False,
            reason="COMICVINE_API_KEY is not set",
        )

    batch = ids
    if transport is not None:
        # A replay fetches only the pages the fixture holds, exactly as the reads
        # pass guards itself; the plan still counts the whole missing set.
        recorded = set(transport.pages)
        batch = [issue_id for issue_id in batch if f"issue/4000-{issue_id}" in recorded]

    # D43: same slot as every other pass, and the same background thread.
    try:
        job = fetch_jobs.start("reads", "missing CV in this book", total=len(batch))
    except fetch_jobs.Busy:
        return ReadsFetchPlan(planned_calls=planned, queued=False, reason=RUNNING_REASON)
    fetch_jobs.launch(
        job,
        fetch_jobs.run_missing_cv,
        cv_issue_ids=batch,
        transport=transport,
        api_key=api_key,
    )
    return ReadsFetchPlan(planned_calls=planned, queued=True, fetched=0)
