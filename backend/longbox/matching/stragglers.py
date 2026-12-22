"""D133: the two passes the volume tier cannot make.

Both read the stored `cv` rows, the crosswalk and the dump; nothing reaches ComicVine."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Iterable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from pathlib import Path

import psycopg
from dotenv import load_dotenv

from longbox.canonical import sync_canonical
from longbox.matching import volumes
from longbox.matching.normalise import (
    cover_corroborates,
    normalise_issue_number,
    number_is_unnumbered,
    store_corroborates,
)
from longbox.matching.volumes import IssuePair, SeriesIssue

ROOT = Path(__file__).resolve().parents[3]

#: The straggler pass found its GCD issue: one row of the volume's own series, with a
#: date that agrees, and nobody else's.
CORROBORATED = "corroborated"
#: The series has no issue with that number at all — a volume the dump groups
#: differently, or a number ComicVine spells its own way.
ABSENT = "absent"
#: The number exists but every such row is another ComicVine issue's already.
TAKEN = "taken"
#: The number exists and no date agrees: `pair_issues` would have paired it on two
#: silent dates inside a volume, but a volume pair is evidence this pass does not have.
UNCORROBORATED = "uncorroborated"
#: Two or more of the series' rows at that number agree on a date: a renumbering, and a
#: person has to say which is which.
AMBIGUOUS = "ambiguous"

#: Every crosswalked issue of the volume names one series: that series is the volume's.
DERIVED = "derived"
#: The crosswalked issues name more than one series: listed, never written.
SPLIT = "split"

#: The dump's marker for an issue it has no number for. A series holding exactly one of
#: these, and nothing else live, holds one issue — D140's rule, and the only number-blind
#: pairing in this module.
UNNUMBERED = "[nn]"

#: D212: GCD's square brackets mean "this issue prints no number", and `[nn]` is only the
#: most common spelling of it. The dump also files one-shots and premiums as `[1]`, `[2]`,
#: `[Chromium Edition]` — 6,306 bracketed rows, of which 5,970 are `[nn]` — and the owner's
#: case is `[2]`: Batman: The Vengeance of Bane II, a 1995 one-shot ComicVine calls `#1`.
#: Every bracketed spelling is the same statement, so D140's shape test reads
#: `number_is_unnumbered` instead of the one literal.
is_unnumbered = number_is_unnumbered

#: D140: which rule decided a straggler. The pair is the same shape either way; the row a
#: person reads later has to say which question was answered.
RULE_NUMBER = "number"
RULE_UNNUMBERED = "single-nn"
#: D221: one issue on each side, and a date that agrees. The number is not consulted: the
#: owner's rule is that a volume holding one issue and a series holding one issue are the
#: same issue once a date corroborates it.
RULE_SINGLE_SINGLE = "single-single"

#: Both signals agreeing is the strongest thing this pass can see.
BOTH_DATES = 0.99
#: One agreeing is what the issue tier inside a volume settles for anyway.
ONE_DATE = 0.95
#: D140: neither date spoke, because there is no number to compare it to either. The
#: evidence is the series' one-issue shape, so the confidence says so — it is the floor
#: `volumes.py` gives a year-and-name match, not a date match wearing its clothes.
UNNUMBERED_ONLY = 0.90

#: The keys `reconcile` reports, so a caller can add the two passes together.
RECONCILE_KEYS = (
    "volume_rows",
    "issue_rows",
    "canonical_series",
    "canonical_issues",
    "linked_from_cv",
    "issue_casts_projected",
    "stats_rebuilt",
    "edition_issues_inserted",
    "edition_issues_cleared",
)

#: `apply`'s nouns, mapped onto the reconciliation's.
_ALIASES = {"volumes": "volume_rows", "issues": "issue_rows"}


@dataclass(frozen=True, slots=True)
class StragglerIssue:
    """One cv-only canonical issue whose volume is paired: the question this answers."""

    cv_issue_id: int
    cv_volume_id: int
    number: str
    cover_date: str | None
    store_date: str | None
    gcd_series_id: int
    series_name: str
    volume_name: str
    #: D221: how many issues this volume holds, crosswalked ones included. One is the
    #: owner's rule — the series' single issue cannot be any other issue of the volume.
    #: Two or more means it could be either, so the shape says nothing and a number has
    #: to decide. The volume's whole length is the honest count: a volume whose other
    #: issue went to a sibling series (D167) is not a one-issue volume.
    volume_issues: int


@dataclass(frozen=True, slots=True)
class StragglerPlan:
    """What the pass would do with one such issue, and the pair when it would write."""

    issue: StragglerIssue
    decision: str
    pair: IssuePair | None = None
    note: str = ""
    #: D140: `RULE_NUMBER` for the number-and-date rule, `RULE_UNNUMBERED` for `[nn]`.
    rule: str = RULE_NUMBER


@dataclass(frozen=True, slots=True)
class Majority:
    """One unpaired volume's issue crosswalk, as a vote over its GCD series."""

    cv_volume_id: int
    volume_name: str
    total: int
    #: `(gcd_series_id, series name, crosswalked issues)`, most issues first.
    shares: tuple[tuple[int, str, int], ...]
    decision: str
    gcd_series_id: int | None = None

    @property
    def share(self) -> float:
        """The winning series' fraction of the crosswalked issues."""
        return self.shares[0][2] / self.total if self.shares and self.total else 0.0


# ---------------------------------------------------------------------------
# Reading. Both queries are the whole premise, so they say what they exclude.
# ---------------------------------------------------------------------------

_STRAGGLER_SQL = """
select ci.cv_issue_id,
       i.cv_volume_id,
       coalesce(i.issue_number, ''),
       i.cover_date,
       i.store_date,
       vc.gcd_series_id,
       s.name,
       (select count(*) from cv.issue all_i
        where all_i.cv_volume_id = i.cv_volume_id) as volume_issues
from canonical_issue ci
join cv.issue i on i.cv_issue_id = ci.cv_issue_id
join volume_crosswalk vc
  on vc.cv_volume_id = i.cv_volume_id and vc.orphaned_at is null
join gcd.gcd_series s on s.id = vc.gcd_series_id
where ci.gcd_issue_id is null
{scope}
order by i.cv_volume_id, ci.cv_issue_id
"""

_MAJORITY_SQL = """
select i.cv_volume_id,
       gs.id,
       gs.name,
       count(*) as issues,
       sum(count(*)) over (partition by i.cv_volume_id) as total
from cv.issue i
join issue_crosswalk ic
  on ic.cv_issue_id = i.cv_issue_id and ic.orphaned_at is null
join gcd.gcd_issue gi on gi.id = ic.gcd_issue_id
join gcd.gcd_series gs on gs.id = gi.series_id
where not exists (
        select 1 from volume_crosswalk vc
        where vc.cv_volume_id = i.cv_volume_id and vc.orphaned_at is null)
{scope}
group by i.cv_volume_id, gs.id, gs.name
order by i.cv_volume_id, issues desc, gs.id
"""

_NAMES_SQL = """
select ids.cv_volume_id,
       coalesce(nullif(v.name, ''), nullif(c.name, '')) as name
from unnest(%s::bigint[]) as ids(cv_volume_id)
left join cv.volume v on v.cv_volume_id = ids.cv_volume_id
left join cv.catalog_volume c on c.cv_volume_id = ids.cv_volume_id
"""


def volume_names(
    conn: psycopg.Connection, ids: Iterable[int]
) -> dict[int, str]:
    """The volume's name, the stored record first and the catalogue second.

    A ComicVine-only volume can be either: the fetch writes `cv.volume`, discovery
    writes `cv.catalog_volume`, and the shelf writes neither. The fallback names the id,
    because a nameless row in a report the owner reads is not a row.
    """
    wanted = sorted({int(value) for value in ids})
    if not wanted:
        return {}
    with conn.cursor() as cur:
        cur.execute(_NAMES_SQL, (wanted,))
        rows = cur.fetchall()
    names = {
        int(volume_id): name
        for volume_id, name in rows
        if name is not None and name.strip()
    }
    return {
        volume_id: names.get(volume_id) or f"CV volume {volume_id}"
        for volume_id in wanted
    }


def claimed_issues(conn: psycopg.Connection) -> set[int]:
    """Every GCD issue a live crosswalk row already points at.

    A GCD issue is one issue, so a second ComicVine row claiming it would be a
    duplicate the fold cannot untangle — the same guard `pair_issues` keeps with its
    local `claimed` set, widened to the whole crosswalk.
    """
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_issue_id from issue_crosswalk "
            "where orphaned_at is null and gcd_issue_id is not null"
        )
        return {int(row[0]) for row in cur.fetchall()}


def volume_methods(conn: psycopg.Connection, ids: Iterable[int]) -> dict[int, str]:
    """Each volume's own crosswalk method, which its straggler rows inherit.

    A straggler is decided inside a volume nobody disputed, so the row saying how that
    volume was matched (`exact`, `fuzzy`, `manual`) is the honest word for it. The
    straggler rule itself is in the row's notes.
    """
    wanted = sorted({int(value) for value in ids})
    if not wanted:
        return {}
    with conn.cursor() as cur:
        cur.execute(
            "select cv_volume_id, method from volume_crosswalk "
            "where orphaned_at is null and cv_volume_id = any(%s)",
            (wanted,),
        )
        return {int(row[0]): row[1] for row in cur.fetchall()}


def _scope(only: int | Sequence[int] | None) -> tuple[str, tuple[object, ...]]:
    ids = (
        [int(only)]
        if isinstance(only, int)
        else sorted({int(value) for value in (only or ())})
    )
    if not ids:
        return "", ()
    return "  and i.cv_volume_id = any(%s)", (ids,)


# ---------------------------------------------------------------------------
# The straggler pass. `decide` is a pure function of the volume's series, the
# issue's own dates, and what is already claimed — the reason it can be tested
# without a database.
# ---------------------------------------------------------------------------


def decide(
    issue: StragglerIssue,
    rows: Sequence[SeriesIssue],
    claimed: AbstractSet[int],
) -> tuple[str, IssuePair | None, str, str]:
    """Which GCD issue of the paired series this cv-only row is, or why it is none.

    The number is the identity and a date is the corroboration: inside a volume that is
    already paired, two silent dates are not evidence enough to write a row the volume
    pair did not. `pair_issues` may pair on silence because the volume's name and year
    vouched for it; here the only voucher is the row itself.

    D140 adds the one number-blind case, and only after the number has failed to match:
    a series whose single live issue is the dump's `[nn]`. The fourth element of the
    answer says which rule spoke, because the row a person reads later has to.

    D221 is the second number-blind case, also only after the number has failed: when the
    volume holds one issue and the series holds one live issue, and *a* date agrees, the
    two are the same issue whatever they are numbered. D140 asks the same question of a
    narrower shape and settles for silence; D221 needs a positive signal, so it fires
    where D140's `[nn]` test or its date veto refused — `#1` against a `[nn]` the dump
    key-dates two months after the cover, or against a `7`.
    """
    wanted = normalise_issue_number(issue.number)
    if not wanted:
        return ABSENT, None, "no issue number to compare", RULE_NUMBER
    same = [row for row in rows if normalise_issue_number(row.number) == wanted]
    if not same:
        answer = _decide_unnumbered(issue, rows, claimed)
        if answer[0] == CORROBORATED:
            return answer
        return _decide_single_single(issue, rows, claimed) or answer
    free = [row for row in same if row.gcd_issue_id not in claimed]
    if not free:
        return (
            TAKEN,
            None,
            f"#{issue.number} is already another ComicVine issue's",
            RULE_NUMBER,
        )
    agreed: list[tuple[SeriesIssue, bool | None, bool | None]] = []
    for row in free:
        cover = cover_corroborates(issue.cover_date, row.key_date)
        store = store_corroborates(issue.store_date, row.on_sale_date)
        if cover is True or store is True:
            agreed.append((row, cover, store))
    if not agreed:
        return (
            UNCORROBORATED,
            None,
            f"#{issue.number} in {issue.series_name} shares no date",
            RULE_NUMBER,
        )
    if len(agreed) > 1:
        return (
            AMBIGUOUS,
            None,
            f"{len(agreed)} rows of {issue.series_name} print #{issue.number}",
            RULE_NUMBER,
        )
    row, cover, store = agreed[0]
    return (
        CORROBORATED,
        IssuePair(issue.cv_issue_id, row.gcd_issue_id, cover, store),
        f"gcd {row.gcd_issue_id} from {issue.series_name}",
        RULE_NUMBER,
    )


def _decide_unnumbered(
    issue: StragglerIssue,
    rows: Sequence[SeriesIssue],
    claimed: AbstractSet[int],
) -> tuple[str, IssuePair | None, str, str]:
    """D140: the series whose only live issue is unnumbered is the volume's single issue.

    Reached only when the series prints no issue with ComicVine's number, so the two
    fall-backs below — a second live issue, a row someone already holds — are the whole
    guard. A date can still veto: `None` abstains (the dump's `2027-00-00` is a year with
    no month, and an empty `on_sale_date` is no date at all), and `False` on either side
    means both were readable and they disagreed, which is not this issue.

    D212: "unnumbered" is the bracket, not the spelling. `[nn]` is how GCD writes most of
    them, but a one-shot it files with a sequence number writes `[1]`, `[2]`;
    `is_unnumbered` is the one predicate either shape answers, so the rule holds for
    Batman: The Vengeance of Bane II (`[2]`) exactly as it holds for the 2026 Annual.
    """
    if len(rows) != 1:
        return (
            ABSENT,
            None,
            f"{issue.series_name} has {len(rows)} live issues and no #{issue.number}",
            RULE_NUMBER,
        )
    row = rows[0]
    if not is_unnumbered(row.number):
        return (
            ABSENT,
            None,
            f"{issue.series_name} has no #{issue.number}",
            RULE_NUMBER,
        )
    if row.gcd_issue_id in claimed:
        return (
            TAKEN,
            None,
            (
                f"the {UNNUMBERED} issue of {issue.series_name} is another "
                "ComicVine issue's"
            ),
            RULE_NUMBER,
        )
    cover = cover_corroborates(issue.cover_date, row.key_date)
    store = store_corroborates(issue.store_date, row.on_sale_date)
    if cover is False or store is False:
        return (
            UNCORROBORATED,
            None,
            f"the {UNNUMBERED} issue of {issue.series_name} shares no date",
            RULE_NUMBER,
        )
    return (
        CORROBORATED,
        IssuePair(issue.cv_issue_id, row.gcd_issue_id, cover, store),
        f"single unnumbered ({row.number}) issue in series (D140)",
        RULE_UNNUMBERED,
    )


def _decide_single_single(
    issue: StragglerIssue,
    rows: Sequence[SeriesIssue],
    claimed: AbstractSet[int],
) -> tuple[str, IssuePair | None, str, str] | None:
    """D221: one issue on each side and a date that agrees is the pair, numbering aside.

    The owner's rule, from the case it was written for: cv volume 26593 (`JLA/WildC.A.T.s`)
    against gcd series 14839, whose only live issue is gcd 256524, numbered `[nn]` and key-
    dated 1997-09-00. ComicVine says `#1` with a 1997-07 cover, so every rule in this
    module refused it — D140 on the two-month cover gap — and the owner had to name the
    issue by hand. Both volumes hold one issue; the store date agrees to the day; the
    number, on this evidence, is the least reliable thing either side says.

    `None` means "not this question": two issues on either side and the shape says
    nothing, so the caller keeps its own answer. The corroboration is the guard, and it
    is not weakened — a positive signal is required, so silent dates still do not pair
    (D133), and two readable signals that disagree are no positive signal. A `False`
    beside a `True` is the case this rule exists for: one date is the evidence and the
    other is a disagreement about which month the cover belongs to.
    """
    if issue.volume_issues != 1 or len(rows) != 1:
        return None
    row = rows[0]
    if row.gcd_issue_id in claimed:
        return (
            TAKEN,
            None,
            f"the only issue of {issue.series_name} is another ComicVine issue's",
            RULE_SINGLE_SINGLE,
        )
    cover = cover_corroborates(issue.cover_date, row.key_date)
    store = store_corroborates(issue.store_date, row.on_sale_date)
    if cover is True or store is True:
        return (
            CORROBORATED,
            IssuePair(issue.cv_issue_id, row.gcd_issue_id, cover, store),
            (
                f"one issue on each side: {issue.series_name}'s only issue "
                f"({row.number}) against the volume's only issue (D221)"
            ),
            RULE_SINGLE_SINGLE,
        )
    return (
        UNCORROBORATED,
        None,
        f"one issue on each side but {issue.series_name} shares no date",
        RULE_SINGLE_SINGLE,
    )


def plan_stragglers(
    conn: psycopg.Connection, only: int | Sequence[int] | None = None
) -> list[StragglerPlan]:
    """Every cv-only issue of a paired volume, decided."""
    scope, params = _scope(only)
    with conn.cursor() as cur:
        cur.execute(_STRAGGLER_SQL.format(scope=scope), params)
        rows = cur.fetchall()
    if not rows:
        return []
    names = volume_names(conn, {int(row[1]) for row in rows})
    series = volumes.series_issues(conn, {int(row[5]) for row in rows})
    claimed = claimed_issues(conn)
    plans: list[StragglerPlan] = []
    for (
        cv_issue_id,
        cv_volume_id,
        number,
        cover_date,
        store_date,
        series_id,
        name,
        volume_issues,
    ) in rows:
        issue = StragglerIssue(
            cv_issue_id=int(cv_issue_id),
            cv_volume_id=int(cv_volume_id),
            number=number or "",
            cover_date=cover_date,
            store_date=store_date,
            gcd_series_id=int(series_id),
            series_name=name or "",
            volume_name=names[int(cv_volume_id)],
            volume_issues=int(volume_issues),
        )
        decision, pair, note, rule = decide(
            issue, series.get(issue.gcd_series_id, ()), claimed
        )
        plans.append(StragglerPlan(issue, decision, pair, note, rule))
    return plans


def _confidence(pair: IssuePair) -> float:
    """How sure the row is: both dates, one date, or D140's number-blind shape."""
    if pair.cover is True and pair.store is True:
        return BOTH_DATES
    if pair.cover is True or pair.store is True:
        return ONE_DATE
    return UNNUMBERED_ONLY


def _written_note(plan: StragglerPlan) -> str:
    """The sentence the crosswalk row carries, naming which question was answered."""
    pair = plan.pair
    assert pair is not None
    dates = f"cover={_signal(pair.cover)} store={_signal(pair.store)}"
    if plan.rule == RULE_UNNUMBERED:
        return f"single unnumbered issue in series (D140/D212), {dates}"
    if plan.rule == RULE_SINGLE_SINGLE:
        return f"one issue on each side, a date agrees (D221), {dates}"
    return f"number+date inside a paired volume (D133 straggler), {dates}"


def apply_stragglers(
    conn: psycopg.Connection, plans: Sequence[StragglerPlan]
) -> dict[str, int]:
    """Write the corroborated stragglers, then pay what a pairing write owes.

    The rows are written `on conflict do nothing`, the rule every matcher keeps: a
    crosswalk row that exists was decided by something with more information than this
    pass has. Then `volumes.after_pairing` runs the whole tail — the canonical fold that
    gives the issue its row, the cast projection, the recount and D86's edition rebuild —
    because a new issue identity is exactly what that tail is for.
    """
    approved = [plan for plan in plans if plan.decision == CORROBORATED and plan.pair]
    if not approved:
        return {"issues": 0}
    methods = volume_methods(conn, {plan.issue.cv_volume_id for plan in approved})
    with conn.transaction(), conn.cursor() as cur:
        for plan in approved:
            pair = plan.pair
            issue = plan.issue
            assert pair is not None  # `approved` says so
            cur.execute(
                "insert into issue_crosswalk "
                "(cv_issue_id, gcd_issue_id, method, confidence, notes) "
                "values (%s, %s, %s, %s, %s) "
                "on conflict (cv_issue_id) do nothing",
                (
                    pair.cv_issue_id,
                    pair.gcd_issue_id,
                    methods.get(issue.cv_volume_id, "fuzzy"),
                    _confidence(pair),
                    _written_note(plan),
                ),
            )
    write = volumes.after_pairing(
        conn, sorted({plan.issue.cv_volume_id for plan in approved})
    )
    return {"issues": len(approved), **write}


# ---------------------------------------------------------------------------
# The volume-row pass.
# ---------------------------------------------------------------------------


def majority_shares(
    conn: psycopg.Connection, only: int | Sequence[int] | None = None
) -> dict[int, tuple[int, list[tuple[int, str, int]]]]:
    """Each unpaired volume's crosswalked issues, counted by the series they name."""
    scope, params = _scope(only)
    with conn.cursor() as cur:
        cur.execute(_MAJORITY_SQL.format(scope=scope), params)
        rows = cur.fetchall()
    index: dict[int, tuple[int, list[tuple[int, str, int]]]] = {}
    for cv_volume_id, series_id, name, issues, total in rows:
        bucket = index.setdefault(int(cv_volume_id), (int(total), []))
        bucket[1].append((int(series_id), name or "", int(issues)))
    return index


def plan_majorities(
    conn: psycopg.Connection, only: int | Sequence[int] | None = None
) -> list[Majority]:
    """Every unpaired volume that holds crosswalked issues, as a vote."""
    shares = majority_shares(conn, only)
    if not shares:
        return []
    taken = volumes.taken_series(conn)
    names = volume_names(conn, shares)
    plans: list[Majority] = []
    for cv_volume_id in sorted(shares):
        total, bucket = shares[cv_volume_id]
        bucket.sort(key=lambda share: (-share[2], share[0]))
        if len(bucket) > 1:
            decision, series_id = SPLIT, None
        elif bucket[0][0] in taken:
            decision, series_id = TAKEN, bucket[0][0]
        else:
            decision, series_id = DERIVED, bucket[0][0]
        plans.append(
            Majority(
                cv_volume_id=cv_volume_id,
                volume_name=names[cv_volume_id],
                total=total,
                shares=tuple(bucket),
                decision=decision,
                gcd_series_id=series_id,
            )
        )
    return plans


def apply_majorities(
    conn: psycopg.Connection, rows: Sequence[Majority]
) -> dict[str, int]:
    """Write the derived volume rows, then let the canonical projection see them.

    `manual` is the method: the crosswalk rows under this volume were decided by the
    shelf import's UPC match, and this row is only the sum of them — calling it `exact`
    would credit a name comparison that never ran. The confidence is the issue share,
    and it is 1.0 by construction, which is what "every single issue agrees" means.
    """
    derived = [row for row in rows if row.decision == DERIVED and row.gcd_series_id]
    if not derived:
        return {"volumes": 0}
    with conn.transaction(), conn.cursor() as cur:
        for row in derived:
            cur.execute(
                "insert into volume_crosswalk "
                "(cv_volume_id, gcd_series_id, method, confidence, notes) "
                "values (%s, %s, %s, %s, %s) "
                "on conflict (cv_volume_id, gcd_series_id) do nothing",
                (
                    row.cv_volume_id,
                    row.gcd_series_id,
                    volumes.MANUAL_METHOD,
                    round(row.share, 3),
                    (
                        "volume-level: issue-majority "
                        f"{row.shares[0][2]}/{row.total} crosswalked issues "
                        f"in gcd {row.gcd_series_id}"
                    ),
                ),
            )
    projection = sync_canonical(conn)
    # D129's rule, for the same reason: these pages were fetched while the volume had
    # no identity, so their stored casts were projected against nothing. There is no
    # character recount here — `merge_issue_credits` recounts the characters it touches,
    # and this pass adds no character of its own.
    casts = volumes.reproject_issue_casts(conn, [row.cv_volume_id for row in derived])
    return {
        "volumes": len(derived),
        "canonical_series": projection["series"],
        "canonical_issues": projection["issues"],
        "linked_from_cv": projection["linked_from_cv"],
        "issue_casts_projected": casts,
    }


# ---------------------------------------------------------------------------
# The two callers: a fetch's post-step, and the dump's own re-match.
# ---------------------------------------------------------------------------


def _merge(parts: Sequence[dict[str, int]]) -> dict[str, int]:
    totals = dict.fromkeys(RECONCILE_KEYS, 0)
    for part in parts:
        for key, value in part.items():
            target = _ALIASES.get(key, key)
            if target in totals:
                totals[target] += int(value)
    return totals


def reconcile(
    conn: psycopg.Connection, only: int | Sequence[int] | None = None
) -> dict[str, int]:
    """Run both passes, silently when the volume owes nothing.

    This is what `pairing.pair_after_fetch` calls after it stores a volume's issues: a
    fetch is the moment a volume's issues, its crosswalks and its neighbour rows are all
    in one state, and a volume that was paired issue-by-issue is exactly the case
    `already_paired` returns early on. Every counter is zero for the ordinary volume,
    and no write happens at all.
    """
    rows = plan_majorities(conn, only)
    derived = apply_majorities(conn, rows)
    strays = apply_stragglers(conn, plan_stragglers(conn, only))
    return _merge([derived, strays])


def reconcile_all(conn: psycopg.Connection) -> dict[str, int]:
    """Both passes over the whole database — the dump's re-match and the CLI."""
    return reconcile(conn)


def _signal(value: bool | None) -> str:
    return "na" if value is None else ("ok" if value else "no")


# ---------------------------------------------------------------------------
# The command line: two tables a person reads before `--apply`.
# ---------------------------------------------------------------------------


def straggler_table(plans: Sequence[StragglerPlan]) -> str:
    lines = [
        "| cv issue | number | volume | series (gcd) | cover | store | decision | note |",
        "| ---: | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for plan in plans:
        pair = plan.pair
        lines.append(
            f"| {plan.issue.cv_issue_id} | {plan.issue.number or '-'} "
            f"| {plan.issue.cv_volume_id} {plan.issue.volume_name} "
            f"| {plan.issue.series_name} ({plan.issue.gcd_series_id}) "
            f"| {_signal(pair.cover) if pair else '-'} "
            f"| {_signal(pair.store) if pair else '-'} "
            f"| {plan.decision} | {plan.note} |"
        )
    if not plans:
        lines.append("| - | - | - | - | - | - | none | no cv-only issue in a paired volume |")
    return "\n".join(lines)


def majority_table(rows: Sequence[Majority]) -> str:
    lines = [
        "| cv volume | name | crosswalked | series (gcd) | share | decision |",
        "| ---: | --- | ---: | --- | ---: | --- |",
    ]
    for row in rows:
        series = ", ".join(
            f"{name} ({series_id}) x{issues}" for series_id, name, issues in row.shares
        )
        lines.append(
            f"| {row.cv_volume_id} | {row.volume_name} | {row.total} "
            f"| {series} | {row.share:.2f} | {row.decision} |"
        )
    if not rows:
        lines.append("| - | - | 0 | - | 0.00 | none |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="The two pairing passes the volume tier cannot make (D133).",
        epilog="The default prints both tables and writes nothing.",
    )
    parser.add_argument("--apply", action="store_true", help="write what they allow")
    parser.add_argument(
        "--only",
        default=None,
        help="comma-separated ComicVine volume ids: both passes, these and nothing else",
    )
    args = parser.parse_args(argv)
    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    only = (
        None
        if args.only is None
        else [int(part) for part in str(args.only).split(",") if part.strip()]
    )
    with psycopg.connect(url) as conn:
        strays = plan_stragglers(conn, only)
        rows = plan_majorities(conn, only)
        print("### cv-only issues inside paired volumes")
        print(straggler_table(strays))
        print()
        print("### unpaired volumes holding crosswalked issues")
        print(majority_table(rows))
        print()
        summary = {
            "stragglers": {
                decision: sum(1 for plan in strays if plan.decision == decision)
                for decision in (CORROBORATED, ABSENT, TAKEN, UNCORROBORATED, AMBIGUOUS)
            },
            "volumes": {
                decision: sum(1 for row in rows if row.decision == decision)
                for decision in (DERIVED, SPLIT, TAKEN)
            },
        }
        if args.apply:
            summary["wrote"] = _merge(
                [apply_majorities(conn, rows), apply_stragglers(conn, strays)]
            )
        print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
