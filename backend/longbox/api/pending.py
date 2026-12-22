"""The Pending page: what is waiting on ComicVine or on GCD (D125).

Three local lists, each entry carrying the action that would answer it."""

from __future__ import annotations

import psycopg
from pydantic import BaseModel

from longbox.api.cv_volume_hidden import not_hidden
from longbox.story_characters import STORY_CONTENT_TYPES

#: D125a: a volume with a page and no live pair, the shelf's own volumes first.
#: `on_shelf` is the Library's meaning — ComicVine's volume row exists — and it is
#: the only ordering that matters here: a volume the shelf holds is one the reader
#: can already open.
CV_ONLY_VOLUMES_SQL = f"""
select cs.cv_volume_id,
       coalesce(
           nullif(cs.name, ''),
           nullif(cv.name, ''),
           nullif(cat.name, ''),
           'CV volume ' || cs.cv_volume_id
       ) as name,
       cat.start_year,
       coalesce(cv.count_of_issues, cat.count_of_issues) as cv_issue_count,
       (
           select count(*)
           from canonical_issue ci
           where ci.canonical_series_id = cs.id
       ) as issue_count,
       cv.cv_volume_id is not null as on_shelf
from canonical_series cs
left join cv.volume cv on cv.cv_volume_id = cs.cv_volume_id
left join cv.catalog_volume cat on cat.cv_volume_id = cs.cv_volume_id
where cs.cv_volume_id is not null
  and not exists (
      select 1 from volume_crosswalk vc
      where vc.cv_volume_id = cs.cv_volume_id and vc.orphaned_at is null
  )
  -- D205: a hidden series is off the page entirely, pending included.
  and not exists (
      select 1 from user_series_hidden h where h.canonical_series_id = cs.id
  )
  -- D218: and so is an ignored ComicVine volume, whatever its series says — the
  -- owner's wrong pull is dismissed as a volume, not as a run.
  and {not_hidden("cs", "cv_volume_id")}
order by (cv.cv_volume_id is not null) desc, lower(cs.name), cs.cv_volume_id
"""

#: D125a: the issues GCD has no identity for, read or not and fetched or not — a
#: read one is a page the owner has already opened and found empty, and a stored CV
#: page does not make a GCD pair appear. D216 (owner decision 2026-12-09): the list
#: is every `gcd_issue_id is null` row, so the section's empty state ("Every issue
#: has a GCD match") is true when it shows.
CV_ONLY_ISSUES_SQL = f"""
select ci.id,
       ci.cv_issue_id,
       coalesce(
           nullif(cs.name, ''),
           nullif(cv.name, ''),
           nullif(cat.name, ''),
           'Unknown series'
       ) as series_name,
       coalesce(cvi.issue_number, '') as number,
       exists (
           select 1 from user_issue_read r where r.canonical_issue_id = ci.id
       ) as read,
       -- D218: the volume the row's "Ignore this volume" writes. Null for an issue
       -- with no ComicVine page at all, and the page then offers the action nothing.
       cvi.cv_volume_id
from canonical_issue ci
left join canonical_series cs on cs.id = ci.canonical_series_id
left join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id
left join cv.volume cv on cv.cv_volume_id = cvi.cv_volume_id
left join cv.catalog_volume cat on cat.cv_volume_id = cvi.cv_volume_id
where ci.gcd_issue_id is null
  -- D205: a hidden series leaves the list. There is no fetch predicate beside it:
  -- D216 lists a stored CV page's issue too.
  and not exists (
      select 1 from user_series_hidden h where h.canonical_series_id = ci.canonical_series_id
  )
  -- D218: and every issue of an ignored ComicVine volume leaves with it. These are
  -- the owner's four "52" paperbacks: no series either, so nothing else could name
  -- them (cv_volume 35601, canonical_issue 3343442-3343445).
  and {not_hidden("cvi", "cv_volume_id")}
order by read desc,
         lower(coalesce(cs.name, cv.name, cat.name, '')),
         coalesce(cvi.issue_number, ''),
         ci.id
"""

#: D125a: read, and the page would have nothing to print. The three GCD sources
#: are `load_issue_detail`'s own (and the story text is filtered by the same
#: content-type allow-list, D94); the two ComicVine tables are what that page
#: reads for a ComicVine-backed issue.
READ_ISSUES_MISSING_SQL = """
select ci.id,
       ci.cv_issue_id,
       coalesce(
           nullif(cs.name, ''),
           nullif(cv.name, ''),
           nullif(cat.name, ''),
           'Unknown series'
       ) as series_name,
       coalesce(gi.number, cvi.issue_number, '') as number
from user_issue_read r
join canonical_issue ci on ci.id = r.canonical_issue_id
left join canonical_series cs on cs.id = ci.canonical_series_id
left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
left join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id
left join cv.volume cv on cv.cv_volume_id = cvi.cv_volume_id
left join cv.catalog_volume cat on cat.cv_volume_id = cvi.cv_volume_id
where not exists (
        select 1 from character_issue chr where chr.gcd_issue_id = ci.gcd_issue_id
    )
  -- D205: a read issue in a hidden series is off the page too.
  and not exists (
        select 1 from user_series_hidden h where h.canonical_series_id = ci.canonical_series_id
    )
  and not exists (
        select 1 from creator_issue cri where cri.gcd_issue_id = ci.gcd_issue_id
    )
  and not exists (
        select 1
        from issue_story_character isc
        join gcd.gcd_story st on st.id = isc.story_id
        join gcd.gcd_story_type t on t.id = st.type_id
        where isc.gcd_issue_id = ci.gcd_issue_id
          and t.name = any(%s)
    )
  and (
        ci.cv_issue_id is null
        or (
            not exists (
                select 1 from cv.issue_character ch
                where ch.cv_issue_id = ci.cv_issue_id
            )
            and not exists (
                select 1 from cv.issue_person p
                where p.cv_issue_id = ci.cv_issue_id
            )
        )
    )
order by lower(coalesce(cs.name, cv.name, cat.name, '')), ci.id
"""


class PendingVolume(BaseModel):
    """A volume ComicVine knows and GCD cannot describe yet."""

    cv_volume_id: int
    name: str
    start_year: int | None
    cv_issue_count: int | None
    canonical_issue_count: int
    on_shelf: bool


class PendingIssue(BaseModel):
    """An issue with a page and nothing behind it: "Volume #12", and whether read."""

    canonical_issue_id: int
    cv_issue_id: int | None
    label: str
    read: bool
    #: D218: the ComicVine volume this issue's page belongs to, which is what an
    #: "ignore this volume" action writes. Null when the issue has no stored page.
    cv_volume_id: int | None = None


class PendingPage(BaseModel):
    cv_only_volumes: list[PendingVolume]
    cv_only_issues: list[PendingIssue]
    read_issues_missing_data: list[PendingIssue]


def issue_label(series_name: str, number: str) -> str:
    """`Batman 2026 Annual #1` — the series and the number, and never an id."""
    name = series_name.strip()
    if not number.strip():
        return name
    return f"{name} #{number.strip()}"


def load_pending(conn: psycopg.Connection) -> PendingPage:
    """The three lists, each in its own query, all of them reads."""
    with conn.cursor() as cur:
        cur.execute(CV_ONLY_VOLUMES_SQL)
        volumes = [
            PendingVolume(
                cv_volume_id=int(row[0]),
                name=row[1],
                start_year=int(row[2]) if row[2] is not None else None,
                cv_issue_count=int(row[3]) if row[3] is not None else None,
                canonical_issue_count=int(row[4]),
                on_shelf=bool(row[5]),
            )
            for row in cur.fetchall()
        ]
        cur.execute(CV_ONLY_ISSUES_SQL)
        only_issues = [
            PendingIssue(
                canonical_issue_id=int(row[0]),
                cv_issue_id=int(row[1]) if row[1] is not None else None,
                label=issue_label(row[2], row[3]),
                read=bool(row[4]),
                cv_volume_id=int(row[5]) if row[5] is not None else None,
            )
            for row in cur.fetchall()
        ]
        cur.execute(READ_ISSUES_MISSING_SQL, (list(STORY_CONTENT_TYPES),))
        missing = [
            PendingIssue(
                canonical_issue_id=int(row[0]),
                cv_issue_id=int(row[1]) if row[1] is not None else None,
                label=issue_label(row[2], row[3]),
                read=True,
            )
            for row in cur.fetchall()
        ]
    return PendingPage(
        cv_only_volumes=volumes,
        cv_only_issues=only_issues,
        read_issues_missing_data=missing,
    )
