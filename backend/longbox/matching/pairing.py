"""Pair a ComicVine volume the moment its fetch finishes (D82).

`verdict` decides whether a fetch may write a pair by itself."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import psycopg

from longbox import canonical
from longbox.matching import stragglers, volumes
from longbox.matching.volumes import Candidate, Proposal

#: The name score the runtime may pair on by itself. `volumes.apply` is a review
#: tool a person runs; this is a fetch that ended while nobody was looking, so the
#: name has to be the whole name (Jaccard 1.0 rounds to 1.0, 0.99 is the floor the
#: extended tier never reaches) and the issues have to corroborate it.
AUTO_NAME_SCORE = 0.99

#: What the pairing did, in the page's words.
DECISION_AUTO = "auto"
#: The volume was paired before this pass: nothing was written, not even the record.
DECISION_PAIRED = "paired"
#: One candidate, but the gate did not open: a person has to look at it.
DECISION_REVIEW = "review"
#: A volume with no issues has nothing to pair against.
DECISION_NO_ISSUES = "no_issues"

#: D144: what each verdict means, in one clause a page can print after the word.
#:
#: The words are the record's own — this module's four and `volumes`' three refusals
#: (`no_candidate`, `ambiguous`, `series_taken`), plus the `manual` method a person's
#: pick is recorded under. A fetch that ends must say *why* it left a volume CV-only;
#: "fetch completed" was the whole of the answer before this, and an owner watching a
#: volume stay unpaired had nothing to read.
REASONS: dict[str, str] = {
    DECISION_AUTO: "one candidate at the whole name, and every issue agreed",
    DECISION_PAIRED: "already paired",
    DECISION_REVIEW: "one candidate, but it did not clear the gate",
    DECISION_NO_ISSUES: "no issues to pair against",
    "no_candidate": "nothing in the catalogue matches the name",
    "ambiguous": "more than one candidate, and none of them settles it",
    "series_taken": "the only candidate belongs to another volume",
    "manual": "the owner chose this series",
}


def describe(decision: str) -> str:
    """D144: the verdict's reason, in the page's words; never an empty answer."""
    return REASONS.get(decision, "the matcher left it alone")


@dataclass(frozen=True, slots=True)
class Pairing:
    """One volume's recorded verdict: what was decided, and what it leaned on."""

    decision: str
    paired: bool
    candidates: tuple[dict[str, Any], ...] = ()
    #: D144: the volume this verdict is about. A fetch answers with it because the
    #: page that pressed the button has to forget exactly this volume's cached reads.
    cv_volume_id: int | None = None


def candidate_rows(candidates: Sequence[Candidate]) -> list[dict[str, Any]]:
    """The candidates as the record keeps them: the candidates file's own columns."""
    return [
        {
            "gcd_series_id": candidate.series.series_id,
            "name": candidate.series.name,
            "name_score": round(candidate.name_score, 3),
            "tier": candidate.tier,
            "year_rule": candidate.year_rule,
        }
        for candidate in candidates
    ]


def verdict(proposal: Proposal) -> str:
    """What the runtime may do with one proposal, in `volume_pairing`'s words.

    `proposal.decision` already answers "is this one candidate, and does that series
    belong to another volume?" — a proposal that does not apply is refused with its
    own word (`no_candidate`, `ambiguous`, `series_taken`). What is left is the gate
    this module adds: the name has to be whole, and the issues have to agree.

    D212: an issue the dump files without a number can never agree on one, so requiring
    every issue to pair by number refused every volume holding an unnumbered one-shot —
    Batman: The Vengeance of Bane II (`[2]`) among them, stuck at `review` with a perfect
    name and a matching year. D140's shape answers for those: when the series holds one
    live issue and it is unnumbered, the issue is the volume's, so it counts as agreed
    for the gate. Every other issue still has to pair, and a series with a second live
    issue still refuses — the rule stays exactly as narrow as D140 wrote it.
    """
    if not proposal.applies:
        return proposal.decision
    candidate = proposal.candidate
    assert candidate is not None  # `applies` says so
    if candidate.name_score < AUTO_NAME_SCORE:
        return DECISION_REVIEW
    if len(proposal.pairs) + _unnumbered_answerable(proposal) < len(proposal.volume.issues):
        return DECISION_REVIEW
    return DECISION_AUTO


def _unnumbered_answerable(proposal: Proposal) -> int:
    """How many of the volume's unanswered issues D140/D212's shape accounts for.

    `plan_stragglers` needs the volume to be paired, so this asks the same question the
    other way round: among the issues that did not pair, how many have no number the dump
    could ever compare — and is the series' own shape the one-issue one that says yes?
    """
    candidate = proposal.candidate
    if candidate is None:
        return 0
    unanswered = [
        issue
        for issue in proposal.volume.issues
        if issue.cv_issue_id not in {pair.cv_issue_id for pair in proposal.pairs}
    ]
    if not unanswered:
        return 0
    return len(unanswered) if candidate.single_unnumbered_issue else 0


def already_paired(conn: psycopg.Connection, cv_volume_id: int) -> bool:
    """Whether this volume is paired already — the premise `plan_volumes` keeps.

    A volume-level row is the answer, and a single crosswalked issue is
    `baseline.py`'s: either way something else has already decided, and this pass
    must not decide again.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            select exists (
                       select 1 from volume_crosswalk vc
                       where vc.cv_volume_id = %s and vc.orphaned_at is null)
                or exists (
                       select 1
                       from cv.issue i
                       join issue_crosswalk ic on ic.cv_issue_id = i.cv_issue_id
                       where i.cv_volume_id = %s and ic.orphaned_at is null)
            """,
            (cv_volume_id, cv_volume_id),
        )
        row = cur.fetchone()
    return bool(row[0]) if row else False


def record(
    conn: psycopg.Connection,
    cv_volume_id: int,
    decision: str,
    *,
    paired: bool,
    candidates: Sequence[Candidate] = (),
) -> Pairing:
    """Write the verdict down, replacing the previous one for this volume."""
    rows = candidate_rows(candidates)
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "insert into volume_pairing "
            "(cv_volume_id, decision, paired, candidates) "
            "values (%s, %s, %s, %s::jsonb) "
            "on conflict (cv_volume_id) do update set "
            "checked_at = now(), "
            "decision = excluded.decision, "
            "paired = excluded.paired, "
            "candidates = excluded.candidates",
            (cv_volume_id, decision, paired, json.dumps(rows)),
        )
    return Pairing(decision, paired, tuple(rows), cv_volume_id)


def read(conn: psycopg.Connection, cv_volume_id: int) -> Pairing | None:
    """The volume's recorded verdict, or None when no fetch has paired it yet."""
    with conn.cursor() as cur:
        cur.execute(
            "select decision, paired, candidates from volume_pairing "
            "where cv_volume_id = %s",
            (cv_volume_id,),
        )
        row = cur.fetchone()
    if row is None:
        return None
    return Pairing(row[0], bool(row[1]), tuple(row[2] or ()), cv_volume_id)


def pair_after_fetch(conn: psycopg.Connection, cv_volume_id: int) -> Pairing:
    """The whole post-fetch step for one volume: canonical rows, then the pairing.

    Both halves are what the volume page needs. The canonical rows come first and
    always: an unpaired volume's issues must still open, or the page is dead cards
    whatever the matcher says. Then the matcher, and the gate above decides whether
    that verdict is written or only recorded.

    Idempotent: a paired volume returns `paired` and nothing moves, so a second pass
    over the same volume cannot write a second crosswalk row.
    """
    canonical.ensure_cv_issue_rows(conn, cv_volume_id)
    # D133 first, and before the early return below: a volume whose issues were
    # crosswalked one at a time is exactly the `already_paired` case, and it is the one
    # that still owes a volume row and its stragglers. Both passes are silent when the
    # volume owes nothing, so the ordinary fetch pays two indexed queries.
    stragglers.reconcile(conn, cv_volume_id)
    if already_paired(conn, cv_volume_id):
        return Pairing(DECISION_PAIRED, True, cv_volume_id=cv_volume_id)

    planned = volumes.plan_volumes(conn, only=cv_volume_id)
    if not planned or not planned[0].issues:
        # Nothing to pair against: the name alone is not evidence (D81).
        return record(conn, cv_volume_id, DECISION_NO_ISSUES, paired=False)

    proposal = volumes.build_plan(conn, planned)[0]
    considered = tuple(
        candidate
        for candidate in (proposal.candidate, *proposal.others)
        if candidate is not None
    )
    decision = verdict(proposal)
    if decision != DECISION_AUTO:
        return record(
            conn, cv_volume_id, decision, paired=False, candidates=considered
        )

    # One transaction inside `apply`: the crosswalk rows, the projection and the
    # character recount land together, exactly as the reviewed CLI apply does. D129 is
    # the fourth thing that call does — it re-projects the casts of the pages this
    # volume already had fetched, which were projected against nothing while there was
    # no GCD issue to key them on — so the D127 route and D124's dump reload reach it
    # by reaching this function, and no caller has to remember.
    volumes.apply(conn, [proposal])
    # D212: the pass above ran before this volume had a series, and D140/D212's rule only
    # reaches an issue inside a *paired* volume — so a newly paired one would leave its
    # unnumbered issue cv-only until somebody fetched the volume again. The owner's case
    # is exactly that: Batman: The Vengeance of Bane II pairs to gcd 10181, whose single
    # issue is `[2]`, and the page kept saying the issue had no identity. Reconciling
    # once more here is cheap (both passes are silent when nothing is owed) and makes the
    # one click that pairs a volume also give its unnumbered issue its identity.
    stragglers.reconcile(conn, cv_volume_id)
    return record(
        conn, cv_volume_id, DECISION_AUTO, paired=True, candidates=considered
    )
