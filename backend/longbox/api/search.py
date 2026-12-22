"""One local search across the shelf, the characters and the creators.

Three queries, no ComicVine; an empty query answers three empty lists, not a browse."""

from __future__ import annotations

import psycopg
from pydantic import BaseModel

from longbox.api.characters import (
    ABSORBED_CTE,
    DISAMBIGUATION,
    DISPLAY_NAME,
    FAMILY_CTE,
    MATCH_CTE,
    NOT_ABSORBED,
    PERSON_JOIN,
)
from longbox.api.creators import LIVE_ISSUES

SERIES_SQL = """
select cs.id,
       cs.cv_volume_id,
       coalesce(
           nullif(cs.name, ''),
           nullif(cv.name, ''),
           'CV volume ' || cs.cv_volume_id
       ) as name,
       (
           select count(*)
           from canonical_issue ci
           where ci.canonical_series_id = cs.id
       ) as issue_count,
       (
           select count(*)
           from canonical_issue ci
           join user_issue_read r on r.canonical_issue_id = ci.id
           where ci.canonical_series_id = cs.id
       ) as read_count,
       -- D10: the 40px cover pattern 1 asks for. The first shelf issue of the
       -- series is its face; a series with nothing on the shelf has none, and the
       -- row falls back to the initials box.
       (
           select cvi.cover_url
           from canonical_issue ci
           join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id
           where ci.canonical_series_id = cs.id
             and cvi.cover_url is not null
           order by ci.id
           limit 1
       ) as cover_url
from canonical_series cs
left join cv.volume cv on cv.cv_volume_id = cs.cv_volume_id
where lower(
          coalesce(
              nullif(cs.name, ''),
              nullif(cv.name, ''),
              'CV volume ' || cs.cv_volume_id
          )
      ) like '%%' || lower(%s) || '%%'
order by lower(
             coalesce(
                 nullif(cs.name, ''),
                 nullif(cv.name, ''),
                 'CV volume ' || cs.cv_volume_id
             )
         ),
         cs.id
limit %s
"""

# Characters are matched the same way the characters endpoint matches them: through
# the person's name, the names of the rows that belong to it and their aliases, with
# the persona that matched carried along so "Robin" can say which Robin this is. The
# CTEs come from `api/characters.py` so the two endpoints cannot disagree.
CHARACTER_SQL = f"""
with {FAMILY_CTE},
{ABSORBED_CTE},
{MATCH_CTE}
select cc.id,
       {DISPLAY_NAME} as name,
       {DISAMBIGUATION} as disambiguation,
       case
           when lower({DISPLAY_NAME}) like %(pat)s then null
           else h.alias
       end as matched_alias
from hit h
join canonical_character cc on cc.id = h.cid
{PERSON_JOIN}
left join absorbed a on a.id = cc.id
where {NOT_ABSORBED}
order by lower({DISPLAY_NAME}), cc.id
limit %(limit)s
"""

CREATOR_SQL = f"""
with hit as (
    select cc.id as cid,
           min(n.name) filter (
               where lower(n.name) like '%%' || lower(%s) || '%%'
           ) as alias
    from canonical_creator cc
    left join gcd.gcd_creator_name_detail n
           on n.creator_id = cc.gcd_creator_id
    where lower(cc.name) like '%%' || lower(%s) || '%%'
       or exists (
           select 1 from gcd.gcd_creator_name_detail n2
           where n2.creator_id = cc.gcd_creator_id
             and lower(n2.name) like '%%' || lower(%s) || '%%'
       )
    group by cc.id
),
-- The page of rows, before any count is computed: an aggregate per candidate
-- would pay for the whole alphabet to print twenty names.
listed as (
    select cc.id as cid,
           cc.name,
           case
               when lower(cc.name) like '%%' || lower(%s) || '%%' then null
               else h.alias
           end as matched_alias,
           cc.cv_creator_id,
           cc.gcd_creator_id
    from hit h
    join canonical_creator cc on cc.id = h.cid
    -- Creators the dump credits without a name are not an alphabet: last, as on
    -- the Creators page.
    order by (cc.name = ''), lower(cc.name), cc.id
    limit %s
)
select l.cid,
       l.name,
       l.matched_alias,
       l.cv_creator_id,
       l.gcd_creator_id,
       -- The same definition the Creators page prints: distinct credited issues
       -- that live on the shelf and carry a read mark.
       (
           select count(distinct ci.gcd_issue_id)
           from creator_issue ci
           join {LIVE_ISSUES} live on live.gcd_issue_id = ci.gcd_issue_id
           join canonical_issue can on can.gcd_issue_id = ci.gcd_issue_id
           join user_issue_read r on r.canonical_issue_id = can.id
           where ci.canonical_creator_id = l.cid
       ) as read_issues
from listed l
order by (l.name = ''), lower(l.name), l.cid
"""


class SearchSeries(BaseModel):
    canonical_series_id: int
    cv_volume_id: int
    name: str
    issue_count: int
    read_count: int
    # D10's 40px row thumbnail: the series' first shelf issue, or nothing.
    cover_url: str | None


class SearchCharacter(BaseModel):
    canonical_character_id: int
    name: str
    disambiguation: str | None
    matched_alias: str | None


class SearchCreator(BaseModel):
    canonical_creator_id: int
    name: str
    matched_alias: str | None
    cv_creator_id: int | None
    gcd_creator_id: int | None
    # D10: what the row prints instead of an id — "64 read".
    read_issues: int


class SearchResponse(BaseModel):
    series: list[SearchSeries]
    characters: list[SearchCharacter]
    creators: list[SearchCreator]


def search_all(conn: psycopg.Connection, q: str, limit: int = 20) -> SearchResponse:
    query = q.strip()
    if not query:
        return SearchResponse(series=[], characters=[], creators=[])
    with conn.cursor() as cur:
        cur.execute(SERIES_SQL, (query, limit))
        series = [
            SearchSeries(
                canonical_series_id=row[0],
                cv_volume_id=row[1],
                name=row[2],
                issue_count=row[3],
                read_count=row[4],
                cover_url=row[5],
            )
            for row in cur.fetchall()
        ]
        # D53: the match CTE now carries the exact/prefix tiers itself (they used to
        # live in the rank the characters endpoint applied), so the same three
        # patterns go to both statements.
        lowered = query.lower()
        cur.execute(
            CHARACTER_SQL,
            {
                "pat": f"%{lowered}%",
                "exact": lowered,
                "prefix": f"{lowered}%",
                "limit": limit,
            },
        )
        characters = [
            SearchCharacter(
                canonical_character_id=row[0],
                name=row[1],
                disambiguation=row[2],
                matched_alias=row[3],
            )
            for row in cur.fetchall()
        ]
        cur.execute(CREATOR_SQL, (query, query, query, query, limit))
        creators = [
            SearchCreator(
                canonical_creator_id=row[0],
                name=row[1],
                matched_alias=row[2],
                cv_creator_id=row[3],
                gcd_creator_id=row[4],
                read_issues=row[5],
            )
            for row in cur.fetchall()
        ]
    return SearchResponse(series=series, characters=characters, creators=creators)
