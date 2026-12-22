"""One issue: its page and its detail."""

from __future__ import annotations

import os

from fastapi import (
    APIRouter,
    HTTPException,
)

from longbox.api import fetch_jobs
from longbox.api.deps import (
    RUNNING_REASON,
    Connection,
    IssueTransportDep,
)
from longbox.api.issues import (
    IssueDetail,
    IssuePairRequest,
    IssuePairResult,
    NoComicVineIssue,
    UnknownGcdIssue,
    issue_fetch_target,
    load_issue_detail,
    pair_issue_with_gcd,
)
from longbox.api.volumes import FetchPlan
from longbox.comicvine.client import RequestBudget

router = APIRouter()


#: What a refetch request answers when the caller did not say "again". The page reads
#: `page_stored` first, so this is the stale-tab case, not the ordinary one.
ALREADY_FETCHED = "this issue's page is already stored"


@router.post("/issues/{issue_id}/fetch", response_model=FetchPlan, status_code=202)
def fetch_issue_page(
    issue_id: int,
    conn: Connection,
    transport: IssueTransportDep,
    overwrite: bool = False,
) -> FetchPlan:
    """D87: one issue's ComicVine page, from the issue's own page.

    The gap this closes is a page the volume's fetch can never reach: a canonical issue
    with a `cv_issue_id` and no `cv.issue` row — ComicVine knows it, nothing ever wrote
    its cover, cast or copy, and `#/issues/<id>` printed a monogram. One
    `issue/4000-<id>/` call, through the same `CreditSource`, budget and
    `store_issue_credits` the deep fetch uses, so the sentinel rule, the character
    rows and the `cv.credit_fetch` marker in that transaction are that path's own and
    there is no second way to store an issue page.

    `overwrite=true` is the owner's "Refetch anyway": the stored deck and description
    are replaced and the issue's character and person rows are deleted and re-inserted
    from the fresh page in the same transaction, so a first pass that half-filled them
    is corrected rather than merged. Without it, a page that already exists answers
    with `ALREADY_FETCHED` and nothing is written.

    A refusal is a 202 with `queued: false` and a reason, the shape every fetch here
    answers with: no ComicVine row to ask, a page already stored, no key, a full
    rolling hour, or the one fetch slot already taken.
    """
    target = issue_fetch_target(conn, issue_id)
    if target is None:
        raise HTTPException(status_code=404, detail="canonical issue not found")
    cv_issue_id, page_stored = target
    if cv_issue_id is None:
        return FetchPlan(
            planned_calls=0,
            queued=False,
            reason="this issue has no ComicVine row to ask",
        )
    if page_stored and not overwrite:
        return FetchPlan(planned_calls=0, queued=False, reason=ALREADY_FETCHED)

    probe = RequestBudget(conn)
    used = probe.hourly_count()
    if used + 1 > probe.limit:
        return FetchPlan(
            planned_calls=1,
            queued=False,
            reason=f"rolling hour is full ({used}/{probe.limit})",
        )

    api_key = os.environ.get("COMICVINE_API_KEY")
    if transport is None and not api_key:
        return FetchPlan(
            planned_calls=1,
            queued=False,
            reason="COMICVINE_API_KEY is not set",
        )

    # D43: one call, one job — the same slot the volume and reads passes take, so a
    # page cannot start a second pass inside somebody else's.
    try:
        job = fetch_jobs.start("issue", "this issue", total=1)
    except fetch_jobs.Busy:
        return FetchPlan(planned_calls=1, queued=False, reason=RUNNING_REASON)
    fetch_jobs.launch(
        job,
        fetch_jobs.run_issue_page,
        cv_issue_id=cv_issue_id,
        overwrite=overwrite,
        transport=transport,
        api_key=api_key,
    )
    return FetchPlan(planned_calls=1, queued=True)


@router.get("/issues/{issue_id}/detail", response_model=IssueDetail)
def get_issue_detail(issue_id: int, conn: Connection) -> IssueDetail:
    """One issue with its characters, creators and the editions that collect it.

    Local tables only. Opening an issue never queues a ComicVine call.
    """
    detail = load_issue_detail(conn, issue_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="canonical issue not found")
    return detail


@router.post("/issues/{issue_id}/pair-gcd", response_model=IssuePairResult)
def pair_issue_to_gcd_issue(
    issue_id: int,
    conn: Connection,
    body: IssuePairRequest,
) -> IssuePairResult:
    """D217: pair ONE issue to a GCD issue, by the id the owner pasted.

    The gap this closes is the one the matcher cannot reach: a CV-only issue of an
    ALREADY-PAIRED volume. The volume's own "Match to GCD" answers "already paired" and
    is telling the truth about the volume — `issue_crosswalk` has no row for the issue,
    `canonical_issue.gcd_issue_id` is NULL, and no rule will ever look at it again. Only
    a person can, and the id he has is the one in the comics.org address of the page he
    is reading (`comics.org/issue/<id>/`, which the field parses for him).

    Local dump only: the GCD issue is validated against `gcd.gcd_issue` and the pair is
    written into `issue_crosswalk`, so `cv.request_log` cannot move — the same promise
    the volume route makes. An identical second call writes nothing; a different id
    replaces the pair, because the owner re-pairs his own wrong matches by naming the
    right issue rather than by deleting a row first.
    """
    try:
        result = pair_issue_with_gcd(conn, issue_id, body.gcd_issue_id)
    except UnknownGcdIssue as missing:
        raise HTTPException(status_code=404, detail="unknown GCD issue") from missing
    except NoComicVineIssue as missing:
        raise HTTPException(
            status_code=400, detail="this issue has no ComicVine row to pair"
        ) from missing
    if result is None:
        raise HTTPException(status_code=404, detail="canonical issue not found")
    return result
