"""Persist ComicVine issues and record which ones have no GCD counterpart.

Writes only to the `cv` schema, the notification event stream, and one link: an
issue stored without a series gets one from its volume, because that is the
only thing a read needs to be nameable (D24). The GCD set is read, never
written.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import psycopg

from longbox.canonical import link_series_from_cv
from longbox.comicvine.client import ComicVineIssue
from longbox.matching.baseline import find_number_matches, load_series_numbers
from longbox.notifications import record_new_issue_event
from longbox.push import dispatch_after_commit


@dataclass(slots=True)
class FetchSummary:
    cv_volume_id: int
    gcd_series_id: int
    fetched: int = 0
    new_issues: int = 0
    updated_issues: int = 0
    new_statuses: int = 0
    in_gcd: int = 0
    missing: int = 0
    ambiguous: int = 0
    covers: int = 0
    cover_sentinels: int = 0
    titles: int = 0
    in_gcd_examples: list[tuple[int, str, int]] = field(default_factory=list)
    missing_examples: list[tuple[int, str]] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "cv_volume_id": self.cv_volume_id,
            "gcd_series_id": self.gcd_series_id,
            "fetched": self.fetched,
            "new_issues": self.new_issues,
            "updated_issues": self.updated_issues,
            "new_statuses": self.new_statuses,
            "in_gcd": self.in_gcd,
            "missing": self.missing,
            "ambiguous": self.ambiguous,
            "covers": self.covers,
            "cover_sentinels": self.cover_sentinels,
            "titles": self.titles,
            "in_gcd_examples": self.in_gcd_examples,
            "missing_examples": self.missing_examples,
        }


ISSUE_UPSERT_SQL = (
    "insert into cv.issue "
    "(cv_issue_id, cv_volume_id, issue_number, cover_date, "
    " store_date, issue_name, cover_url, fetched_at) "
    "values (%s, %s, %s, %s, %s, %s, %s, now()) "
    "on conflict (cv_issue_id) do update set "
    "cv_volume_id = excluded.cv_volume_id, "
    "issue_number = excluded.issue_number, "
    "cover_date = excluded.cover_date, "
    "store_date = excluded.store_date, "
    "issue_name = excluded.issue_name, "
    "cover_url = excluded.cover_url, "
    "fetched_at = excluded.fetched_at"
)


def _upsert_issue(cur: psycopg.Cursor, issue: ComicVineIssue) -> None:
    cur.execute(
        ISSUE_UPSERT_SQL,
        (
            issue.cv_issue_id,
            issue.cv_volume_id,
            issue.issue_number,
            issue.cover_date,
            issue.store_date,
            issue.issue_name,
            issue.cover_url,
        ),
    )


def store_issue(conn: psycopg.Connection, issue: ComicVineIssue) -> None:
    """Store one issue's own row, and let it find its series (D24).

    The same row a volume fetch writes, for an issue whose volume no fetch has
    listed — a read that arrived from a library file. The link is the point of it:
    `cv_volume_id` is what tells `link_series_from_cv` which series holds the issue,
    so storing the row and linking it happen in one transaction and cannot disagree.
    """
    with conn.transaction(), conn.cursor() as cur:
        _upsert_issue(cur, issue)
    link_series_from_cv(conn, [issue.cv_issue_id])


def _state_for(
    cv_issue_id: int,
    issue_number: str,
    crosswalk: dict[int, int],
    gcd_series_id: int,
    series_index,
) -> tuple[str, int | None]:
    if cv_issue_id in crosswalk:
        return "in_gcd", crosswalk[cv_issue_id]
    lookup = find_number_matches({gcd_series_id: series_index}, issue_number)
    if lookup.ambiguous:
        return "ambiguous", None
    if lookup.issues:
        return "in_gcd", lookup.issues[0].issue_id
    return "missing", None


def store_issues(
    conn: psycopg.Connection,
    issues: list[ComicVineIssue],
    gcd_series_id: int,
    *,
    notify: bool = True,
) -> FetchSummary:
    """Upsert the fetched issue list and its GCD gap status. Idempotent.

    R2: when this fetch inserts new `cv.issue` rows and `notify` is true, one
    notification event is recorded inside the same transaction using the exact
    new-id set. A no-op re-pull inserts nothing and records no event. Manual
    fetches pass `notify=False`: their new rows are stored without surfacing an
    event, while scheduled refreshes opt in.

    R7: a recorded event also dispatches one Web Push per stored subscription,
    but only after this transaction commits — `dispatch_after_commit` runs the
    send now when the connection is idle (this block just committed) and
    otherwise defers it to the caller's next commit, dropping it on rollback.
    Push failures are isolated inside the dispatch and never reach this code.
    """
    if not issues:
        return FetchSummary(0, gcd_series_id)
    summary = FetchSummary(issues[0].cv_volume_id, gcd_series_id, fetched=len(issues))
    ids = [issue.cv_issue_id for issue in issues]
    new_issue_numbers: dict[int, str] = {}
    event_id: int | None = None
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "select cv_issue_id from cv.issue where cv_issue_id = any(%s)", (ids,)
        )
        existing = {row[0] for row in cur.fetchall()}
        for issue in issues:
            if issue.cv_issue_id not in existing:
                new_issue_numbers.setdefault(issue.cv_issue_id, issue.issue_number)
            if issue.cover_url:
                summary.covers += 1
            if issue.cover_sentinel:
                summary.cover_sentinels += 1
            if issue.issue_name:
                summary.titles += 1
            _upsert_issue(cur, issue)
        cur.execute(
            "select cv_issue_id, gcd_issue_id from issue_crosswalk "
            "where cv_issue_id = any(%s) and orphaned_at is null",
            (ids,),
        )
        crosswalk = {row[0]: row[1] for row in cur.fetchall()}
        cur.execute(
            "select cv_issue_id from cv.issue_status where cv_issue_id = any(%s)",
            (ids,),
        )
        existing_status = {row[0] for row in cur.fetchall()}

        series_index = load_series_numbers(conn, gcd_series_id, {})
        for issue in issues:
            state, gcd_issue_id = _state_for(
                issue.cv_issue_id,
                issue.issue_number,
                crosswalk,
                gcd_series_id,
                series_index,
            )
            if state == "in_gcd":
                summary.in_gcd += 1
                if len(summary.in_gcd_examples) < 3 and gcd_issue_id is not None:
                    summary.in_gcd_examples.append(
                        (issue.cv_issue_id, issue.issue_number, gcd_issue_id)
                    )
            elif state == "ambiguous":
                summary.ambiguous += 1
            else:
                summary.missing += 1
                if len(summary.missing_examples) < 3:
                    summary.missing_examples.append(
                        (issue.cv_issue_id, issue.issue_number)
                    )
            cur.execute(
                "insert into cv.issue_status "
                "(cv_issue_id, cv_volume_id, gcd_issue_id, state, checked_at) "
                "values (%s, %s, %s, %s, now()) "
                "on conflict (cv_issue_id) do update set "
                "gcd_issue_id = excluded.gcd_issue_id, "
                "state = excluded.state, "
                "checked_at = excluded.checked_at",
                (issue.cv_issue_id, issue.cv_volume_id, gcd_issue_id, state),
            )
        if new_issue_numbers and notify:
            event_id = record_new_issue_event(
                cur,
                cv_volume_id=summary.cv_volume_id,
                new_issues=list(new_issue_numbers.items()),
            )
    # R7: the event is durable only once this transaction has committed, so the
    # push dispatch hangs off the commit, never off the insert.
    if event_id is not None:
        dispatch_after_commit(conn, event_id)
    # D24: a volume fetch is also the moment its reads learn their series — the
    # issue list just told us every issue's volume, which is all a crosswalk-less
    # read was missing. A no-op for issues that already have a series.
    link_series_from_cv(conn, ids)
    summary.new_issues = len(new_issue_numbers)
    summary.updated_issues = len(ids) - summary.new_issues
    summary.new_statuses = len(ids) - len(existing_status)
    return summary
