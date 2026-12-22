"""Read marks, series ranges and the missing-page fetches: /reads and
/issues/{id}/read."""

from __future__ import annotations

import os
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
    ReadState,
    ReadWrite,
    _read_state,
    _require_issue,
    _require_series,
)
from longbox.api.library import SERIES_ISSUE_ORDER
from longbox.api.reads import (
    MissingCvPage,
    load_missing_cv,
    missing_cv_ids,
)
from longbox.api.volumes import ReadsFetchPlan
from longbox.character_stats import refresh_reads
from longbox.comicvine.client import RequestBudget
from longbox.comicvine.identify import plan_identify

router = APIRouter()


class ReadViaWrite(BaseModel):
    """The explicit override behind `v_read_group`.

    `edition_id` null clears it, which is the only way to say "go back to the
    month's answer" without losing the read mark.
    """

    edition_id: int | None = None
    kind: Literal["edition", "custom"] = "edition"


class ProgressWrite(BaseModel):
    through: str


class ProgressState(BaseModel):
    canonical_series_id: int
    through: str
    marked: int
    cleared: int
    read_count: int
    issue_count: int


PROGRESS_ISSUES_SQL = f"""
select ci.id, coalesce(gi.number, cvi.issue_number, '') as issue_number
from canonical_issue ci
left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
left join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id
where ci.canonical_series_id = %s
order by {SERIES_ISSUE_ORDER}
"""


CONTAINS_ISSUE_SQL = {
    "edition": (
        "select 1 from edition_issue "
        "where canonical_edition_id = %s and canonical_issue_id = %s"
    ),
    "custom": (
        "select 1 from user_edition_issue "
        "where user_edition_id = %s and canonical_issue_id = %s"
    ),
}


EXISTS_EDITION_SQL = {
    "edition": "select 1 from canonical_edition where id = %s",
    "custom": "select 1 from user_edition where id = %s",
}


#: How many issue pages one "Deep fetch reads" click may ask for. Same bound and the
#: same reason as D14's: a request cannot hold a connection for the 18 s a paced run
#: waits between calls, so the click spends one slice and leaves the rest queued. The
#: queue is the reads with no page of their own, so the next click plans exactly the
#: remainder — an import, a "Mark all read", or one manual mark all land here.
READS_BATCH = DEEP_BATCH


@router.get("/issues/{issue_id}/read", response_model=ReadState)
def get_read(issue_id: int, conn: Connection) -> ReadState:
    _require_issue(conn, issue_id)
    return _read_state(conn, issue_id)


@router.put("/issues/{issue_id}/read", response_model=ReadState)
def mark_read(
    issue_id: int,
    conn: Connection,
    body: ReadWrite | None = None,
) -> ReadState:
    _require_issue(conn, issue_id)
    read_at = body.read_at if body else None
    with conn.cursor() as cur:
        cur.execute(
            "insert into user_issue_read (canonical_issue_id, read_at) "
            "values (%s, coalesce(%s::date, current_date)) "
            "on conflict (canonical_issue_id) do nothing",
            (issue_id, read_at),
        )
    # D53: the characters who appear in this issue just gained a read. Refreshed
    # inside the transaction, so the count and the mark commit together.
    refresh_reads(conn, [issue_id])
    conn.commit()
    return _read_state(conn, issue_id)


@router.delete("/issues/{issue_id}/read", response_model=ReadState)
def unmark_read(issue_id: int, conn: Connection) -> ReadState:
    _require_issue(conn, issue_id)
    with conn.cursor() as cur:
        cur.execute(
            "delete from user_issue_read where canonical_issue_id = %s", (issue_id,)
        )
    refresh_reads(conn, [issue_id])
    conn.commit()
    return _read_state(conn, issue_id)


@router.put("/issues/{issue_id}/read-via", response_model=ReadState)
def set_read_via(issue_id: int, conn: Connection, body: ReadViaWrite) -> ReadState:
    """Say which edition I read an issue in, or clear the claim.

    This is the explicit half of C2's History rule. Without it, `v_read_group`
    guesses from the month (the owned edition holding the most of that month's
    reads); with it, the answer is the owner's. `edition_id` null clears the
    claim, so the read mark stays and the guess resumes.

    The edition has to exist and has to contain the issue: a group whose
    contents contradict the read would be worse than the guess.
    """
    _require_issue(conn, issue_id)
    with conn.cursor() as cur:
        cur.execute(
            "select 1 from user_issue_read where canonical_issue_id = %s", (issue_id,)
        )
        if cur.fetchone() is None:
            raise HTTPException(status_code=422, detail="issue is not marked read")

    if body.edition_id is not None:
        with conn.cursor() as cur:
            cur.execute(EXISTS_EDITION_SQL[body.kind], (body.edition_id,))
            if cur.fetchone() is None:
                raise HTTPException(status_code=404, detail="edition not found")
            cur.execute(
                CONTAINS_ISSUE_SQL[body.kind], (body.edition_id, issue_id)
            )
            if cur.fetchone() is None:
                raise HTTPException(
                    status_code=422, detail="edition does not contain this issue"
                )

    with conn.cursor() as cur:
        cur.execute(
            "update user_issue_read "
            "set read_via_edition_id = %s, read_via_kind = %s "
            "where canonical_issue_id = %s",
            (
                body.edition_id,
                body.kind if body.edition_id is not None else "edition",
                issue_id,
            ),
        )
    conn.commit()
    return _read_state(conn, issue_id)


@router.put("/series/{series_id}/progress", response_model=ProgressState)
def set_progress(
    series_id: int,
    conn: Connection,
    body: ProgressWrite,
) -> ProgressState:
    _require_series(conn, series_id)

    through = body.through.strip()
    if not through:
        raise HTTPException(status_code=422, detail="through must not be empty")

    with conn.cursor() as cur:
        cur.execute(PROGRESS_ISSUES_SQL, (series_id,))
        rows = cur.fetchall()

    # A series is targetable when its rows display a number to target. That is a
    # property of the issue links, not of canonical_series.gcd_series_id: three
    # series have numbered issue rows and no series-level GCD link.
    if not any(number for _, number in rows):
        raise HTTPException(
            status_code=422,
            detail="series displays no issue number; progress is not targetable",
        )

    matches = [index for index, (_, number) in enumerate(rows) if number == through]
    if not matches:
        raise HTTPException(
            status_code=422, detail="through matches no issue in this series"
        )
    if len(matches) > 1:
        raise HTTPException(
            status_code=422, detail="through matches more than one issue in this series"
        )

    target = matches[0]
    ids = [row[0] for row in rows]
    marked_ids = ids[: target + 1]
    cleared_ids = ids[target + 1 :]

    with conn.transaction(), conn.cursor() as cur:
        marked = 0
        if marked_ids:
            cur.execute(
                "insert into user_issue_read (canonical_issue_id, read_at) "
                "select canonical_issue_id, current_date "
                "from unnest(%s::bigint[]) as target(canonical_issue_id) "
                "on conflict (canonical_issue_id) do nothing",
                (marked_ids,),
            )
            marked = cur.rowcount
        cleared = 0
        if cleared_ids:
            cur.execute(
                "delete from user_issue_read where canonical_issue_id = any(%s)",
                (cleared_ids,),
            )
            cleared = cur.rowcount
        # D53: a progress toggle is a write per issue in the range, so the refresh is
        # one call for all of them — after the inserts and deletes, before the count
        # the response prints.
        refresh_reads(conn, marked_ids + cleared_ids)
        cur.execute(
            "select count(*) from canonical_issue ci "
            "join user_issue_read r on r.canonical_issue_id = ci.id "
            "where ci.canonical_series_id = %s",
            (series_id,),
        )
        read_count = cur.fetchone()[0]

    conn.commit()
    return ProgressState(
        canonical_series_id=series_id,
        through=through,
        marked=marked,
        cleared=cleared,
        read_count=read_count,
        issue_count=len(rows),
    )


@router.post("/reads/deep-fetch", response_model=ReadsFetchPlan, status_code=202)
def deep_fetch_reads(conn: Connection, transport: IssueTransportDep) -> ReadsFetchPlan:
    """Give every read issue its own page, so History can always name it (D25).

    The gap this closes is D24's: a read whose canonical issue has no `cv.issue` row
    has no number, no dates and no volume, and History can only print a bare `#`.
    D24 repaired the reads that arrived from the library file by hand; this is the
    same repair a reader can ask for from the Library header, whichever path added
    the read.

    The plan, the client and the store are `longbox.comicvine.identify`'s — the CLI
    and this route run one implementation, so `--dry-run` answers exactly what this
    endpoint would. Each page is its own call, each success commits on its own, and
    D24's link runs inside `store_issue`, so a fetched read lands in its series too.

    `planned_calls` is the whole remaining job, not the slice this call takes, so the
    number shrinks with each click. A refusal is a 202 with `queued: false` and a
    reason: the rolling hour is a limit on what can be asked for, not a fault.
    """
    targets = plan_identify(conn)
    planned = len(targets)
    if not planned:
        return ReadsFetchPlan(
            planned_calls=0,
            queued=False,
            reason="every read issue has its own page",
        )

    # One call per issue, so the pass needs this many calls and the rolling hour has
    # to hold all of them: a half-made pass would look like a complete one.
    need = min(planned, READS_BATCH)
    probe = RequestBudget(conn)
    used = probe.hourly_count()
    if used + need > probe.limit:
        return ReadsFetchPlan(
            planned_calls=planned,
            queued=False,
            reason=(
                f"rolling hour cannot hold this pass "
                f"({used}/{probe.limit} used, {need} needed)"
            ),
        )

    api_key = os.environ.get("COMICVINE_API_KEY")
    if transport is None and not api_key:
        return ReadsFetchPlan(
            planned_calls=planned,
            queued=False,
            reason="COMICVINE_API_KEY is not set",
        )

    batch = targets[:need]
    if transport is not None:
        # A replay fetches only the pages the fixture holds: an unrecorded issue
        # answers with an empty page, and storing that would invent a row. The same
        # guard the two fetchers above use.
        recorded = set(transport.pages)
        batch = [
            target for target in batch if f"issue/4000-{target.cv_issue_id}" in recorded
        ]

    # Only a live run spends the real budget; a recorded run keeps its calls in
    # memory, exactly as every other fetch here does.
    # D43: same slot as the volume pass, and the same background thread.
    try:
        job = fetch_jobs.start("reads", "read issues", total=len(batch))
    except fetch_jobs.Busy:
        return ReadsFetchPlan(planned_calls=planned, queued=False, reason=RUNNING_REASON)
    fetch_jobs.launch(
        job,
        fetch_jobs.run_reads,
        batch=batch,
        transport=transport,
        api_key=api_key,
    )
    # Nothing is fetched yet: the count grows on `GET /fetches/status`, which is
    # what the button polls.
    return ReadsFetchPlan(planned_calls=planned, queued=True, fetched=0)


@router.get("/reads/missing-cv", response_model=MissingCvPage)
def reads_missing_cv(conn: Connection) -> MissingCvPage:
    """D201: the read issues whose ComicVine page never filled in its credit rows.

    The list is computed live from `cv.issue_person` and `cv.issue_character`, so an
    issue leaves it the moment a re-fetch fills its rows — nothing is stored, and
    nothing has to be remembered. `longbox.api.reads` holds the one statement both
    halves read, so the list and the re-fetch plan cannot disagree.
    """
    return load_missing_cv(conn)


@router.post("/reads/missing-cv/fetch", response_model=ReadsFetchPlan, status_code=202)
def reads_missing_cv_fetch(conn: Connection, transport: IssueTransportDep) -> ReadsFetchPlan:
    """D201: re-check exactly the listed issues on ComicVine, through the same queue.

    The plan is the missing list's own ids — `missing_cv_ids` reads the same
    statement the GET serves — enqueued into the one fetch slot `POST
    /issues/{id}/fetch` and `/reads/deep-fetch` take, with the same rolling-hour
    check and the same refusal shape (202, `queued: false`, a reason). Each page is
    stored with `overwrite`, because a re-check exists to replace a first pass that
    half-filled the rows. The ComicVine calls happen only when the owner clicks on
    the hosted app; a recorded run spends none.
    """
    ids = missing_cv_ids(conn)
    planned = len(ids)
    if not planned:
        return ReadsFetchPlan(
            planned_calls=0,
            queued=False,
            reason="every read issue has its credit rows",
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
        # pass guards itself; the plan still counts the whole list.
        recorded = set(transport.pages)
        batch = [issue_id for issue_id in batch if f"issue/4000-{issue_id}" in recorded]

    # D43: same slot as every other pass, and the same background thread.
    try:
        job = fetch_jobs.start("reads", "missing CV details", total=len(batch))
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
