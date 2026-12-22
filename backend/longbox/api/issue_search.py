"""Find an issue to put in a reading list: by label, by series, or by exact number.

One local query, no ComicVine; an empty term answers nothing, not everything."""

from __future__ import annotations

import psycopg
from pydantic import BaseModel

#: The name an issue is filed under. Same fallback chain as the list rows and
#: the search rows, so the picker and the list it feeds print one string.
SERIES_NAME = """
    coalesce(
        nullif(cs.name, ''),
        nullif(cv.name, ''),
        'Unknown series'
    )
"""

#: The number, or an empty string when neither side stored one — never "0".
ISSUE_NUMBER = "coalesce(gi.number, cvi.issue_number, '')"

#: The year the issue is dated, from whichever side has a date. Used only to
#: tell two issues with the same number apart in the picker.
ISSUE_YEAR = """
    coalesce(
        substring(nullif(cvi.store_date, '') from '^[0-9]{4}'),
        substring(nullif(cvi.cover_date, '') from '^[0-9]{4}'),
        substring(nullif(gi.key_date, '') from '^[0-9]{4}')
    )
"""

ISSUE_SEARCH_SQL = f"""
select ci.id,
       {SERIES_NAME} as series_name,
       -- D128: the series' own id, so the picker can group its rows by volume and
       -- offer "add all" and a number range against the group they came from.
       ci.canonical_series_id,
       {ISSUE_NUMBER} as issue_number,
       {ISSUE_YEAR} as year,
       cvi.cover_url,
       r.read_at is not null as read
from canonical_issue ci
left join canonical_series cs on cs.id = ci.canonical_series_id
left join cv.volume cv on cv.cv_volume_id = cs.cv_volume_id
left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
left join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id
left join user_issue_read r on r.canonical_issue_id = ci.id
where lower({SERIES_NAME}) like %(pattern)s
   or lower(coalesce(nullif(gi.title, ''), nullif(cvi.issue_name, ''), ''))
      like %(pattern)s
   or (%(number)s <> '' and {ISSUE_NUMBER} = %(number)s)
order by lower({SERIES_NAME}),
         coalesce(
             nullif(regexp_replace({ISSUE_NUMBER}, '[^0-9]', '', 'g'), '')::int,
             2147483647
         ),
         ci.id
limit %(limit)s
"""


class IssueChoice(BaseModel):
    """One row of the picker: the issue, and where it sits in the run.

    D128: `canonical_series_id` is what makes a *group* of rows addressable — the modal
    puts the rows of one volume under one header, and that header's "Add all" and range
    controls need a series to name. `None` is a row whose series row is missing, which
    the page groups under its printed name and offers no bulk control for.
    """

    canonical_issue_id: int
    series_name: str
    canonical_series_id: int | None = None
    issue_number: str
    year: str | None
    cover_url: str | None
    read: bool


def search_issues(
    conn: psycopg.Connection, q: str, limit: int = 20
) -> list[IssueChoice]:
    term = q.strip()
    if not term:
        return []
    # "#27" is how a reader writes a number; the column stores "27".
    number = term.lstrip("#").strip()
    with conn.cursor() as cur:
        cur.execute(
            ISSUE_SEARCH_SQL,
            {
                "pattern": f"%{term.lower()}%",
                "number": number,
                "limit": limit,
            },
        )
        return [
            IssueChoice(
                canonical_issue_id=row[0],
                series_name=row[1],
                canonical_series_id=row[2],
                issue_number=row[3],
                year=row[4],
                cover_url=row[5],
                read=row[6],
            )
            for row in cur.fetchall()
        ]
