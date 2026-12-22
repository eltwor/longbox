"""The fetch routes: queued lists, issue lists, deep fetch, refresh, and
/fetches/status."""

from __future__ import annotations

import logging
import math
import os
from datetime import (
    UTC,
    datetime,
    timedelta,
)
from typing import Literal

from fastapi import (
    APIRouter,
    HTTPException,
)
from pydantic import BaseModel

from longbox.api import fetch_jobs
from longbox.api.deps import (
    DEEP_BATCH,
    RUNNING_REASON,
    Connection,
    IssueTransportDep,
    TransportDep,
)
from longbox.api.fetch_jobs import FetchStatus
from longbox.api.volumes import (
    FetchPlan,
    QueuedVolume,
    QueueFetchPlan,
    RefreshPlan,
    fetch_issues,
    pairing_outcome,
    planned_calls,
    queued_lists,
    volume_row,
)
from longbox.canonical import ensure_cv_issue_rows
from longbox.comicvine.client import (
    BudgetExceeded,
    ComicVineClient,
    ComicVineError,
    RecordingBudget,
    RequestBudget,
)
from longbox.comicvine.queue import (
    ID_BATCH,
    LiveVolumeSource,
    load_owned,
    load_owned_current,
    plan_volume_details,
    run_queue,
)
from longbox.matching import pairing

log = logging.getLogger("longbox.gate")

router = APIRouter()


class DeepFetchWrite(BaseModel):
    """D88: the issues the picker chose, or nothing for the whole volume.

    `None` is not the same statement as `[]`: no body means the click that has always
    meant "everything still missing", and an empty list is a selection that chose
    nothing, which is refused rather than quietly turned into the whole volume.
    """

    issue_ids: list[int] | None = None


@router.post("/volumes/queue/fetch", response_model=QueueFetchPlan, status_code=202)
def fetch_queued_lists(
    conn: Connection,
    transport: TransportDep,
    only: Literal["current", "all"] = "current",
    notify: bool = False,
) -> QueueFetchPlan:
    """D123: drain the queue "Refresh ongoing" built, one budget decision for it.

    The refresh answers a plan and stops there on purpose — a mass click must not
    spend a thousand calls — but a plan with no way to carry it out is a dead end.
    This is the way: one click, the same rolling-hour arithmetic as a single
    volume fetch, and a background job that pulls each queued list in turn
    (`run_queued_issue_lists`), stores it, gives its issues canonical rows and runs
    the matcher. The queue is re-read from local metadata (`queued_lists`), never
    re-planned against ComicVine, so asking what is queued costs no call and the
    set cannot drift from the one the page was shown.

    It is declared before `/volumes/{cv_volume_id}/fetch` on purpose: `queue` is a
    word, not a volume id, and the later route would answer 422 for it.
    """
    queued = queued_lists(conn, only)
    if not queued:
        return QueueFetchPlan(reason="nothing is queued")

    planned = sum(planned_calls(conn, item.cv_volume_id) for item in queued)
    probe = RequestBudget(conn)
    used = probe.hourly_count()
    if used + planned > probe.limit:
        return QueueFetchPlan(
            volumes=len(queued),
            planned_calls=planned,
            reason=f"rolling hour is full ({used}/{probe.limit})",
        )

    api_key = os.environ.get("COMICVINE_API_KEY")
    if transport is None and not api_key:
        return QueueFetchPlan(
            volumes=len(queued),
            planned_calls=planned,
            reason="COMICVINE_API_KEY is not set",
        )

    try:
        job = fetch_jobs.start(
            "queue", "the queued issue lists", total=len(queued)
        )
    except fetch_jobs.Busy:
        return QueueFetchPlan(
            volumes=len(queued),
            planned_calls=planned,
            reason=RUNNING_REASON,
        )
    fetch_jobs.launch(
        job,
        fetch_jobs.run_queued_issue_lists,
        cv_volume_ids=[item.cv_volume_id for item in queued],
        transport=transport,
        api_key=api_key,
        notify=notify,
    )
    return QueueFetchPlan(
        volumes=len(queued), planned_calls=planned, queued=True
    )


@router.post("/volumes/{cv_volume_id}/fetch", response_model=FetchPlan, status_code=202)
def request_volume_issues(
    cv_volume_id: int,
    conn: Connection,
    transport: TransportDep,
    notify: bool = False,
) -> FetchPlan:
    """Fetch one volume's issue list inside the rolling hour, or refuse to.

    A refusal is a 202 with `queued: false` and a reason, not an error: nothing
    broke, the budget simply cannot hold the call yet, and the caller can try
    again later. Nothing is written when the answer is no.

    D120: the list is re-pulled on every click. It was pulled exactly once per
    volume — the route refused with "volume already fetched" — which is why
    `#/volumes/3816` read four issues of a 228-issue run: four *detail pages* had
    been fetched and the list behind them was never asked for again. An issue list
    is the one thing about a volume that changes on its own as ComicVine adds
    issues, and `fetch_issues` is a full pull through `store_issues`, which is
    idempotent: a re-pull of an unchanged volume writes nothing and costs
    `ceil(count/100)` calls. The catalogue-record route below keeps its own shape;
    that record does not drift.
    """
    if volume_row(conn, cv_volume_id) is None:
        raise HTTPException(status_code=404, detail="unknown volume")

    planned = planned_calls(conn, cv_volume_id)
    probe = RequestBudget(conn)
    used = probe.hourly_count()
    if used + planned > probe.limit:
        return FetchPlan(
            planned_calls=planned,
            queued=False,
            reason=f"rolling hour is full ({used}/{probe.limit})",
        )

    api_key = os.environ.get("COMICVINE_API_KEY")
    if transport is None and not api_key:
        return FetchPlan(
            planned_calls=planned,
            queued=False,
            reason="COMICVINE_API_KEY is not set",
        )

    # Only a live run spends the real budget. A recorded run keeps its calls in
    # memory, exactly as `python -m longbox.comicvine.fetch --recorded` does.
    budget = (
        RecordingBudget()
        if transport is not None
        else RequestBudget(conn, wait_on_limit=False, max_calls=planned)
    )
    client = ComicVineClient(api_key or "recorded", transport=transport, budget=budget)
    try:
        fetch_issues(conn, client, cv_volume_id, notify=notify)
    except BudgetExceeded as exc:
        conn.rollback()
        return FetchPlan(planned_calls=planned, queued=False, reason=str(exc))
    # The reads above this line opened a transaction on this connection, so
    # `store_issues`' own commit is a savepoint. Commit here, before the response
    # is sent, or the caller can read the volume before its rows are visible.
    conn.commit()
    # D83: the issue list is stored, so give each stored issue the canonical row a
    # read keys on. This route never deep-fetches, so without it a refreshed
    # volume's cards stay plain text until a pass that may never come. Local only:
    # inserts where the row is missing, and no ComicVine call.
    ensure_cv_issue_rows(conn, cv_volume_id)
    # D117: the issue list is here, so the volume can be told what it is — by the same
    # matcher the deep fetch runs, from the local dump, with no ComicVine call. A volume
    # that pairs now gives its issues their GCD identity, and D86's editions rebuild puts
    # them in the books that reprint them; without this a volume pulled by this route
    # stayed cv-only until somebody ran a pass that might never come, and the compendium
    # holding its issues could not list them (`#/issues/3809961`).
    #
    # A pairing failure is not a fetch failure: the pages above are stored either way, and
    # the volume keeps the cv-only rows it already has.
    outcome = None
    try:
        outcome = pairing_outcome(
            conn, cv_volume_id, pairing.pair_after_fetch(conn, cv_volume_id)
        )
    except Exception:  # an unpaired volume is not an unstored one
        conn.rollback()
        log.exception("pairing volume %s failed after its issue list", cv_volume_id)
    else:
        # P9b: the verdict row lives in the transaction the pairing reads opened
        # (record's own transaction block only releases its savepoint), so without
        # this commit it would stay uncommitted until the request teardown — after
        # the response is sent, and after the teardown's invalidation. Commit the
        # successful pairing here, before returning: the write is durable when the
        # answer arrives, and the commit hook drops the gallery snapshot in-handler.
        # The commit sits in the else block on purpose: a commit error propagates
        # out of the handler instead of being masked as a pairing failure, and the
        # rollback path above is untouched — the earlier fetch stays durable either
        # way because it committed before the pairing ran.
        conn.commit()
    # D144: the answer carries what the pairing decided. The owner pressed Fetch on a
    # CV-only volume, the pair landed at 08:21 through D133's reconcile, and the toast
    # said "fetch completed" — the verdict existed and never reached the page.
    return FetchPlan(planned_calls=planned, queued=True, pairing=outcome)


@router.post("/volumes/{cv_volume_id}/deep-fetch", response_model=FetchPlan, status_code=202)
def deep_fetch_volume(
    cv_volume_id: int,
    conn: Connection,
    transport: IssueTransportDep,
    body: DeepFetchWrite | None = None,
) -> FetchPlan:
    """Fetch this volume's issue pages — the ones behind characters and copy.

    The queue, the budget and the client are all the deep fetch's own: the plan is
    `queue.plan_volume_details`, every call goes through `CreditSource`, and each
    page is stored with `store_issue_credits`, which writes `cv.credit_fetch` in the
    same transaction. Nothing here is a second ComicVine client.

    D88: a body of `{"issue_ids": [...]}` narrows the pass to the issues the picker
    ticked. The narrowing happens after the queue is read, so a chosen issue that
    already has its page is not fetched twice, and an id belonging to another volume
    is simply not in this volume's queue. The slice, the budget check and the one
    slot are the same either way, and a re-click plans only what the last one left.

    `planned_calls` is how many of this volume's issues still lack a page — the
    whole remaining job, or the chosen part of it — so the same number shrinks with
    each click and the response can be compared with `GET /volumes/{id}`.

    A refusal is a 202 with `queued: false` and a reason, never an error: the
    rolling hour is a limit on what can be asked for, not a fault.
    """
    if volume_row(conn, cv_volume_id) is None:
        raise HTTPException(status_code=404, detail="unknown volume")

    queued_issues = plan_volume_details(conn, cv_volume_id)
    chosen = None if body is None or body.issue_ids is None else set(body.issue_ids)
    if chosen is not None:
        if not chosen:
            return FetchPlan(
                planned_calls=0,
                queued=False,
                reason="no issue was chosen for this pass",
            )
        queued_issues = [issue_id for issue_id in queued_issues if issue_id in chosen]
        if not queued_issues:
            return FetchPlan(
                planned_calls=0,
                queued=False,
                reason="every chosen issue already has its page stored",
            )

    planned = len(queued_issues)
    if not planned:
        return FetchPlan(
            planned_calls=0, queued=False, reason="every issue of this volume has detail stored"
        )

    # One call per issue, so the pass needs `min(planned, DEEP_BATCH)` calls and the
    # rolling hour has to hold all of them: a half-made pass is a page that lies
    # about which issues it reached.
    need = min(planned, DEEP_BATCH)
    probe = RequestBudget(conn)
    used = probe.hourly_count()
    if used + need > probe.limit:
        return FetchPlan(
            planned_calls=planned,
            queued=False,
            reason=(
                f"rolling hour cannot hold this pass "
                f"({used}/{probe.limit} used, {need} needed)"
            ),
        )

    api_key = os.environ.get("COMICVINE_API_KEY")
    if transport is None and not api_key:
        return FetchPlan(
            planned_calls=planned,
            queued=False,
            reason="COMICVINE_API_KEY is not set",
        )

    batch = queued_issues[:need]
    if transport is not None:
        # A replay fetches only the pages the fixture holds: an unrecorded issue
        # answers with an empty page, and storing that would mark it fetched with no
        # copy at all. Same guard as `deep.py --recorded`.
        recorded = set(transport.pages)
        batch = [issue_id for issue_id in batch if f"issue/4000-{issue_id}" in recorded]

    # D43: one pass at a time, and the pass runs off this request. The counters the
    # page polls start here, so the answer is the plan and the work is the thread's.
    try:
        job = fetch_jobs.start("volume", f"volume {cv_volume_id}", total=len(batch))
    except fetch_jobs.Busy:
        return FetchPlan(
            planned_calls=planned, queued=False, reason=RUNNING_REASON
        )
    fetch_jobs.launch(
        job,
        fetch_jobs.run_volume_details,
        cv_volume_id=cv_volume_id,
        batch=batch,
        transport=transport,
        api_key=api_key,
    )
    return FetchPlan(planned_calls=planned, queued=True)


@router.post("/volumes/refresh", response_model=RefreshPlan, status_code=202)
def refresh_volumes(    conn: Connection,
    transport: TransportDep,
    only: Literal["current", "all"] = "current",
) -> RefreshPlan:
    """Re-check the owned volumes' issue counts inside the rolling hour, or refuse.

    "Refresh ongoing" is the M9 queue, called from the UI: one id-batch call per 50
    volumes (tier 1), then the diff of ComicVine's `count_of_issues` and
    `last_issue` against the rows we hold (tier 2). The second tier is a plan, not a
    burst of page fetches — each queued volume is still its own explicit fetch, so a
    mass action cannot quietly spend a thousand calls.

    `only=current` covers the volumes GCD still calls current, which is the set a
    reader means by "keep my ongoing runs up to date". A volume with no series link
    has no flag and is never in it.
    """
    owned = load_owned_current(conn) if only == "current" else load_owned(conn)
    planned = math.ceil(len(owned) / ID_BATCH) if owned else 0
    if not owned:
        return RefreshPlan(
            scope=only,
            planned_calls=0,
            volumes=0,
            queued=False,
            reason=(
                "no ongoing volumes"
                if only == "current"
                else "no volumes on the shelf"
            ),
        )

    probe = RequestBudget(conn)
    used = probe.hourly_count()
    if used + planned > probe.limit:
        return RefreshPlan(
            scope=only,
            planned_calls=planned,
            volumes=len(owned),
            queued=False,
            reason=f"rolling hour is full ({used}/{probe.limit})",
        )

    api_key = os.environ.get("COMICVINE_API_KEY")
    if transport is None and not api_key:
        return RefreshPlan(
            scope=only,
            planned_calls=planned,
            volumes=len(owned),
            queued=False,
            reason="COMICVINE_API_KEY is not set",
        )

    # Only a live run spends the real budget: a recorded run keeps its calls in
    # memory, exactly as the per-volume fetch does.
    budget = (
        RecordingBudget()
        if transport is not None
        else RequestBudget(conn, wait_on_limit=False, max_calls=planned)
    )
    source = LiveVolumeSource(
        ComicVineClient(api_key or "recorded", transport=transport, budget=budget)
    )
    try:
        report = run_queue(
            conn,
            source,
            datetime.now(UTC),
            staleness=timedelta(0),
            owned=owned,
        )
    except (BudgetExceeded, ComicVineError) as exc:
        conn.rollback()
        return RefreshPlan(
            scope=only,
            planned_calls=planned,
            volumes=len(owned),
            queued=False,
            reason=str(exc),
        )
    # `run_queue` writes volume metadata and the queue's own timestamp through its
    # own transactions; commit before answering so a reload sees what it planned.
    conn.commit()
    # D123: the plan is kept, not dropped. The refresh cannot fetch these lists —
    # each one is its own budget decision — so answering only a count leaves the
    # reader with nothing to act on, and the old wording claimed the lists had
    # *changed* when nothing had been fetched at all.
    return RefreshPlan(
        scope=only,
        planned_calls=planned,
        volumes=len(owned),
        queued=True,
        queued_volumes=len(report.queue),
        queue=[
            QueuedVolume(
                cv_volume_id=item.cv_volume_id,
                name=item.name,
                reasons=list(item.reasons),
            )
            for item in report.queue
        ],
    )


@router.get("/fetches/status", response_model=FetchStatus)
def get_fetch_status() -> FetchStatus:
    """The running fetch and the last finished one — what the buttons poll.

    Read-only and open: it answers without a token, because the page polls it every
    two seconds while a pass runs and the numbers are not the owner's data. It is a
    record of this process, not of the database, so there is nothing here to guard.
    """
    return fetch_jobs.status()
