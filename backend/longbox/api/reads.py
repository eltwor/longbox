"""The read issues whose ComicVine page never filled in its credit rows (D201).

Computed, never stored: an issue is listed while one of its credit tables is empty."""

from __future__ import annotations

from datetime import date

import psycopg
from pydantic import BaseModel

#: D201: a read issue with an empty credit table. Newest read first, because the
#: issues the owner read most recently are the ones ComicVine is most likely to have
#: updated since — and `read_at desc` is the order the page prints them in, so the
#: list does not move under the reader between two looks.
#:
#: The name is the volume's, falling back to the series' the way History names a
#: group, and then to the ComicVine id — a volume nobody has named yet is still an
#: issue the owner read and still has a page to re-check.
MISSING_CV_SQL = """
select ci.id,
       ci.cv_issue_id,
       i.issue_number,
       i.cv_volume_id,
       coalesce(
           nullif(v.name, ''),
           nullif(cs.name, ''),
           'CV volume ' || i.cv_volume_id
       ),
       r.read_at,
       not exists (
           select 1 from cv.issue_person p where p.cv_issue_id = i.cv_issue_id
       ),
       not exists (
           select 1 from cv.issue_character c where c.cv_issue_id = i.cv_issue_id
       )
from user_issue_read r
join canonical_issue ci on ci.id = r.canonical_issue_id
join cv.issue i on i.cv_issue_id = ci.cv_issue_id
left join cv.volume v on v.cv_volume_id = i.cv_volume_id
left join canonical_series cs on cs.id = ci.canonical_series_id
where not exists (
          select 1 from cv.issue_person p where p.cv_issue_id = i.cv_issue_id
      )
   or not exists (
          select 1 from cv.issue_character c where c.cv_issue_id = i.cv_issue_id
      )
order by r.read_at desc, ci.id desc
"""


class MissingCvIssue(BaseModel):
    """One read issue ComicVine has not credited yet.

    `missing_credits` and `missing_characters` are separate because the two tables
    are written by different halves of the same page and one can be filled while the
    other is not — the owner's list says which, not just "incomplete".
    """

    #: The page the entry links to (`#/issues/<id>`).
    canonical_issue_id: int
    #: The id the re-fetch asks ComicVine for.
    cv_issue_id: int
    issue_number: str
    cv_volume_id: int
    volume_name: str
    read_at: date
    missing_credits: bool
    missing_characters: bool


class MissingCvPage(BaseModel):
    """What History's "Missing CV details" section lists, and how many there are."""

    issues: list[MissingCvIssue]
    #: The same number as `len(issues)`, stated so the section's heading does not
    #: depend on the client counting its own array.
    count: int


def load_missing_cv(conn: psycopg.Connection) -> MissingCvPage:
    """Every read issue with an empty credit table, newest read first."""
    with conn.cursor() as cur:
        cur.execute(MISSING_CV_SQL)
        rows = cur.fetchall()
    issues = [
        MissingCvIssue(
            canonical_issue_id=row[0],
            cv_issue_id=row[1],
            issue_number=row[2],
            cv_volume_id=row[3],
            volume_name=row[4],
            read_at=row[5],
            missing_credits=row[6],
            missing_characters=row[7],
        )
        for row in rows
    ]
    return MissingCvPage(issues=issues, count=len(issues))


def missing_cv_ids(conn: psycopg.Connection) -> list[int]:
    """The ComicVine ids a re-check would ask for — the list above, ids only.

    The plan and the page read one statement, so a click cannot fetch an issue the
    section is not showing.
    """
    with conn.cursor() as cur:
        cur.execute(MISSING_CV_SQL)
        return [row[1] for row in cur.fetchall()]
