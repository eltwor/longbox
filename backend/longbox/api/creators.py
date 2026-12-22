"""Creators: who worked on what, split by role.

Everything here reads Postgres; the credits were indexed by `longbox.creators`."""

from __future__ import annotations

import psycopg
from pydantic import BaseModel

from longbox.api.library import SERIES_ISSUE_ORDER
from longbox.api.volume_page import (
    ARTIST_ROLES,
    COVER_ROLES,
    GROUP_ORDER,
    OTHER_ROLES,
    WRITER_ROLES,
    role_group,
)

LIVE_ISSUES = (
    "(select distinct gcd_issue_id from issue_crosswalk where orphaned_at is null)"
)

# Catalog, owned and read issue counts for one creator, all distinct issues.
COUNTS = f"""
       (select count(distinct ci.gcd_issue_id)
          from creator_issue ci
         where ci.canonical_creator_id = cc.id) as catalog_issues,
       (select count(distinct ci.gcd_issue_id)
          from creator_issue ci
          join {LIVE_ISSUES} live on live.gcd_issue_id = ci.gcd_issue_id
         where ci.canonical_creator_id = cc.id) as owned_issues,
       (select count(distinct ci.gcd_issue_id)
          from creator_issue ci
          join {LIVE_ISSUES} live on live.gcd_issue_id = ci.gcd_issue_id
          join canonical_issue can on can.gcd_issue_id = ci.gcd_issue_id
          join user_issue_read r on r.canonical_issue_id = can.id
         where ci.canonical_creator_id = cc.id) as read_issues
"""

ROLES = """
       coalesce(
           (
               select jsonb_agg(
                          jsonb_build_object(
                              'role', r.role,
                              'catalog_issues', r.catalog_issues,
                              'owned_issues', r.owned_issues
                          )
                          order by r.role
                      )
               from (
                   select ci.role,
                          count(distinct ci.gcd_issue_id) as catalog_issues,
                          count(distinct ci.gcd_issue_id) filter (
                              where exists (
                                  select 1 from issue_crosswalk ic
                                  where ic.gcd_issue_id = ci.gcd_issue_id
                                    and ic.orphaned_at is null
                              )
                          ) as owned_issues
                   from creator_issue ci
                   where ci.canonical_creator_id = cc.id
                   group by ci.role
               ) r
           ),
           '[]'::jsonb
       ) as roles
"""

# D7's tabs and its "creative credits only" toggle are the same classification
# `volume_page.role_group` applies to the issue and volume pages, so the tokens are
# derived from that vocabulary rather than restated: three lists that cannot drift.
GROUP_TOKENS = {
    "writer": sorted(WRITER_ROLES),
    "artist": sorted(ARTIST_ROLES),
    "cover": sorted(COVER_ROLES),
}
CREATIVE_TOKENS = sorted(WRITER_ROLES | ARTIST_ROLES | COVER_ROLES | OTHER_ROLES)


def groups_of(tokens: list[str]) -> list[str]:
    """The pattern 7 groups a creator's role tokens add up to, in its order."""
    found = {role_group(token) for token in tokens}
    return [group for group in GROUP_ORDER if group in found]


# One row per creator whose name, or one of whose GCD aliases, matches. The
# matched alias is reported so a search for "Waid" can say which spelling hit.
SEARCH_SQL = f"""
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
)
select cc.id,
       cc.name,
       case
           when lower(cc.name) like '%%' || lower(%s) || '%%' then null
           else h.alias
       end as matched_alias,
       cc.cv_creator_id,
       cc.gcd_creator_id,
       {ROLES},
       {COUNTS},
       (f.canonical_creator_id is not null) as favourite,
       count(*) over () as total
from hit h
join canonical_creator cc on cc.id = h.cid
left join user_creator_favourite f on f.canonical_creator_id = cc.id
-- Alphabetical, but the 6,840 creators the dump credits without a name are not
-- an alphabet: they go last so page one is still readable.
order by (cc.name = ''), lower(cc.name), cc.id
limit %s offset %s
"""

# D7's master list. Same projection as the name search, plus three things a
# read-first panel needs: the role tokens (so a tab and the creative-only toggle
# are one array overlap rather than a subquery per row), the ranking by read count,
# and the filters applied *before* the window count so `total` is the number of
# rows the filters keep.
INDEX_SQL = f"""
with live_issues as ({LIVE_ISSUES}),
-- Two aggregates over the credit table (1.37M rows), each done once and joined:
-- one statement per candidate took 2.6s, because a correlated count over the whole
-- table for each of 20,915 creators is 20,915 scans.
owned_counts as (
    select ci.canonical_creator_id as cid,
           count(distinct ci.gcd_issue_id) as owned_issues
    from creator_issue ci
    join live_issues live on live.gcd_issue_id = ci.gcd_issue_id
    group by 1
),
read_counts as (
    select ci.canonical_creator_id as cid,
           count(distinct ci.gcd_issue_id) as read_issues
    from creator_issue ci
    join live_issues live on live.gcd_issue_id = ci.gcd_issue_id
    join canonical_issue can on can.gcd_issue_id = ci.gcd_issue_id
    join user_issue_read r on r.canonical_issue_id = can.id
    group by 1
),
-- The name search and the toggles that need no role vocabulary prune first: a
-- read-only index is 866 people, not 20,915.
candidates as (
    select cc.id,
           cc.name,
           cc.cv_creator_id,
           cc.gcd_creator_id,
           coalesce(o.owned_issues, 0) as owned_issues,
           coalesce(r.read_issues, 0) as read_issues,
           (f.canonical_creator_id is not null) as favourite,
           case
               when %(q)s = '' then null
               when lower(cc.name) like '%%' || lower(%(q)s) || '%%' then null
               else (
                   select min(n.name)
                   from gcd.gcd_creator_name_detail n
                   where n.creator_id = cc.gcd_creator_id
                     and lower(n.name) like '%%' || lower(%(q)s) || '%%'
               )
           end as matched_alias
    from canonical_creator cc
    left join owned_counts o on o.cid = cc.id
    left join read_counts r on r.cid = cc.id
    left join user_creator_favourite f on f.canonical_creator_id = cc.id
    where (%(read_only)s::boolean = false or r.read_issues is not null)
      and (%(favourites)s::boolean = false or f.canonical_creator_id is not null)
      and (
          %(q)s = ''
          or lower(cc.name) like '%%' || lower(%(q)s) || '%%'
          or exists (
              select 1 from gcd.gcd_creator_name_detail n2
              where n2.creator_id = cc.gcd_creator_id
                and lower(n2.name) like '%%' || lower(%(q)s) || '%%'
          )
      )
),
-- The role tab and "creative credits only" are one indexed `exists` per surviving
-- row, which is why the tokens are read here and not from a full-table aggregate.
kept as (
    select c.*, count(*) over () as total
    from candidates c
    where (
        %(creative)s::boolean = false
        or exists (
            select 1 from creator_issue ci
            where ci.canonical_creator_id = c.id
              and lower(trim(ci.role)) = any(%(creative_tokens)s::text[])
        )
    )
      and (
        %(group)s = 'all'
        or exists (
            select 1 from creator_issue ci
            where ci.canonical_creator_id = c.id
              and lower(trim(ci.role)) = any(%(group_tokens)s::text[])
        )
    )
)
select k.id, k.name, k.cv_creator_id, k.gcd_creator_id,
       -- Read for the rows on this page only: the projection runs after the limit.
       (
           select array_agg(distinct lower(trim(ci.role)))
           from creator_issue ci
           where ci.canonical_creator_id = k.id
       ) as tokens,
       k.owned_issues, k.read_issues, k.favourite, k.matched_alias, k.total
from kept k
order by {{order}}
limit %(limit)s offset %(offset)s
"""

# The one volume row a reader owns, so a grouped row has a cover and a shelf year.
OWNED_SERIES_CTE = """
owned as (
    select distinct on (gcd_series_id) gcd_series_id, id, cv_volume_id, name
    from canonical_series
    where gcd_series_id is not null
    order by gcd_series_id, id
)
"""

# D7's detail pane: this creator's issues grouped by the series a reader thinks in,
# with the role tokens that decide which labelled run on the row an issue sits in.
# ComicVine wins an issue it credits, exactly as the flat issue list does, so the
# two cannot disagree about what he did.
CREATOR_VOLUMES_SQL = f"""
with {OWNED_SERIES_CTE},
picks as (
    select gcd_issue_id,
           case when bool_or(source = 'comicvine') then 'comicvine' else 'gcd' end
               as source
    from creator_issue
    where canonical_creator_id = %(id)s
    group by 1
), tokens as (
    select p.gcd_issue_id,
           array(
               select distinct lower(trim(ci.role))
               from creator_issue ci
               where ci.canonical_creator_id = %(id)s
                 and ci.gcd_issue_id = p.gcd_issue_id
                 and ci.source = p.source
               order by 1
           ) as tokens
    from picks p
), rows as (
    select t.gcd_issue_id,
           t.tokens,
           coalesce(gi.number, '') as number,
           coalesce(gi.sort_code, 0) as sort_code,
           gi.id as issue_row_id,
           gi.series_id,
           (live.gcd_issue_id is not null) as on_shelf,
           (r.canonical_issue_id is not null) as read,
           can.id as canonical_issue_id,
           -- The role tab and "read issues only" both narrow the row, and they do
           -- it here so a volume's counts are the counts of what it lists.
           case
               when %(group)s = 'all' then true
               else t.tokens && %(group_tokens)s::text[]
           end as in_group
    from tokens t
    join gcd.gcd_issue gi on gi.id = t.gcd_issue_id
    left join {LIVE_ISSUES} live on live.gcd_issue_id = t.gcd_issue_id
    left join canonical_issue can on can.gcd_issue_id = t.gcd_issue_id
    left join user_issue_read r on r.canonical_issue_id = can.id
), kept as (
    select * from rows
    where in_group
      and (%(read_only)s::boolean = false or read)
), grouped as (
    select k.series_id,
           coalesce(nullif(o.name, ''), nullif(gs.name, ''), 'Unknown series') as name,
           coalesce(cat.start_year, gs.year_began) as year,
           cat.cover_url as cover_url,
           o.cv_volume_id,
           count(*) as issue_count,
           count(*) filter (where k.read) as read_count,
           bool_or(k.on_shelf) as on_shelf,
           json_agg(
               json_build_object(
                   'number', k.number,
                   'tokens', k.tokens,
                   'read', k.read,
                   'on_shelf', k.on_shelf,
                   'canonical_issue_id', k.canonical_issue_id
               )
               order by k.sort_code, k.issue_row_id
           ) as issues
    from kept k
    join gcd.gcd_series gs on gs.id = k.series_id
    left join owned o on o.gcd_series_id = k.series_id
    left join cv.catalog_volume cat on cat.cv_volume_id = o.cv_volume_id
    group by k.series_id, 2, 3, 4, 5
)
select series_id, name, year, cover_url, cv_volume_id, issue_count, read_count,
       on_shelf, issues
from grouped
order by read_count desc, lower(name), series_id
"""

DETAIL_SQL = f"""
select cc.id,
       cc.name,
       cc.cv_creator_id,
       cc.gcd_creator_id,
       {ROLES},
       {COUNTS},
       (f.canonical_creator_id is not null) as favourite
from canonical_creator cc
left join user_creator_favourite f on f.canonical_creator_id = cc.id
where cc.id = %s
"""

ALIASES_SQL = """
select distinct name
from gcd.gcd_creator_name_detail
where creator_id = %s and trim(coalesce(name, '')) <> ''
order by name
"""

ROLE_VOCABULARY_SQL = """
select distinct role from creator_issue where canonical_creator_id = %s order by role
"""

# One row per issue, one source: the roles come from the source that wins, so a
# writer credited by ComicVine is not shown as an editor because GCD's one loaded
# credit type says so.
ISSUES_SQL = f"""
with picks as (
    select gcd_issue_id,
           case when bool_or(source = 'comicvine') then 'comicvine' else 'gcd' end
               as source
    from creator_issue
    where canonical_creator_id = %s
    group by 1
), rows as (
    select p.gcd_issue_id,
           p.source,
           array(
               select distinct ci.role
               from creator_issue ci
               where ci.canonical_creator_id = %s
                 and ci.gcd_issue_id = p.gcd_issue_id
                 and ci.source = p.source
               order by ci.role
           ) as roles
    from picks p
)
select d.gcd_issue_id,
       coalesce(nullif(gs.name, ''), 'Unknown series') as series_name,
       coalesce(gi.number, '') as issue_number,
       d.roles,
       d.source,
       (live.gcd_issue_id is not null) as owned,
       (r.canonical_issue_id is not null) as read,
       ci.id as canonical_issue_id,
       count(*) over () as total
from rows d
left join gcd.gcd_issue gi on gi.id = d.gcd_issue_id
left join gcd.gcd_series gs on gs.id = gi.series_id
left join {LIVE_ISSUES} live on live.gcd_issue_id = d.gcd_issue_id
left join canonical_issue ci on ci.gcd_issue_id = d.gcd_issue_id
left join user_issue_read r on r.canonical_issue_id = ci.id
where (%s::text is null or %s::text = any(d.roles))
  and (%s = 'all' or live.gcd_issue_id is not null)
order by {{order}}
limit %s offset %s
"""


class RoleCount(BaseModel):
    role: str
    catalog_issues: int
    owned_issues: int


class CreatorItem(BaseModel):
    canonical_creator_id: int
    name: str
    matched_alias: str | None
    cv_person_id: int | None
    gcd_creator_id: int | None
    roles: list[RoleCount]
    owned_issues: int
    read_issues: int
    favourite: bool
    #: D7: the pattern 7 groups this creator works in, so a row can print its
    #: letters and a tab can mark them without the page re-deriving the vocabulary.
    groups: list[str] = []


class CreatorPage(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[CreatorItem]


class CreatorDetail(BaseModel):
    canonical_creator_id: int
    name: str
    aliases: list[str]
    cv_person_id: int | None
    gcd_creator_id: int | None
    roles: list[RoleCount]
    catalog_issues: int
    owned_issues: int
    read_issues: int
    favourite: bool


class CreatorVolumeIssue(BaseModel):
    """One issue inside a labelled run: the number and the two states a chip shows."""

    number: str
    read: bool
    on_shelf: bool
    canonical_issue_id: int | None


class CreatorRoleRun(BaseModel):
    """One role label and the issues this creator did that job on."""

    role: str
    issues: list[CreatorVolumeIssue]


class CreatorVolumeGroup(BaseModel):
    """D7, pattern 4: one volume with the issues, split by what he did on them."""

    series_id: int
    name: str
    year: int | None
    cover_url: str | None
    issue_count: int
    read_count: int
    on_shelf: bool
    #: D19: the catalogue volume this row's name opens, or `null` when the row has
    #: no volume page — the route is ComicVine's volume id, not the series id.
    cv_volume_id: int | None = None
    runs: list[CreatorRoleRun]


class CreatorVolumes(BaseModel):
    """The detail pane's grouped issue list, in one read."""

    canonical_creator_id: int
    name: str
    total_issues: int
    total_read: int
    total_volumes: int
    groups: list[CreatorVolumeGroup]


class CreatorIssue(BaseModel):
    gcd_issue_id: int
    series_name: str
    issue_number: str
    roles: list[str]
    source: str
    owned: bool
    read: bool
    canonical_issue_id: int | None


class CreatorIssuesPage(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[CreatorIssue]


def _roles(value) -> list[RoleCount]:
    return [RoleCount(**item) for item in (value or [])]


def search_creators(
    conn: psycopg.Connection, q: str, page: int, page_size: int
) -> CreatorPage:
    query = q.strip()
    offset = (page - 1) * page_size
    with conn.cursor() as cur:
        cur.execute(
            SEARCH_SQL, (query, query, query, query, page_size, offset)
        )
        rows = cur.fetchall()
    total = int(rows[0][-1]) if rows else 0
    return CreatorPage(
        total=total,
        page=page,
        page_size=page_size,
        items=[
            CreatorItem(
                canonical_creator_id=row[0],
                name=row[1],
                matched_alias=row[2],
                cv_person_id=row[3],
                gcd_creator_id=row[4],
                roles=_roles(row[5]),
                owned_issues=row[7],
                read_issues=row[8],
                favourite=row[9],
            )
            for row in rows
        ],
    )


def index_creators(
    conn: psycopg.Connection,
    q: str,
    page: int,
    page_size: int,
    group: str = "all",
    creative: bool = False,
    read_only: bool = False,
    favourites: bool = False,
    sort: str = "name",
) -> CreatorPage:
    """The read-first master list: filter, rank by read count, then page.

    Every filter is applied in the statement, before the window count, so `total`
    is the number of people the panel is actually offering rather than the size of
    the table it filtered.
    """
    query = q.strip()
    order = (
        "read_issues desc, (name = ''), lower(name), id"
        if sort == "read"
        else "(name = ''), lower(name), id"
    )
    params = {
        "q": query,
        "read_only": read_only,
        "favourites": favourites,
        "creative": creative,
        "creative_tokens": CREATIVE_TOKENS,
        "group": group,
        "group_tokens": GROUP_TOKENS.get(group, []),
        "limit": page_size,
        "offset": (page - 1) * page_size,
    }
    with conn.cursor() as cur:
        cur.execute(INDEX_SQL.format(order=order), params)
        rows = cur.fetchall()
    total = int(rows[0][9]) if rows else 0
    return CreatorPage(
        total=total,
        page=page,
        page_size=page_size,
        items=[
            CreatorItem(
                canonical_creator_id=row[0],
                name=row[1],
                matched_alias=row[8],
                cv_person_id=row[2],
                gcd_creator_id=row[3],
                # The panel prints letters and a read count; the per-role counts
                # belong to the detail, which asks for them from `/creators/{id}`.
                roles=[],
                owned_issues=row[5],
                read_issues=row[6],
                favourite=row[7],
                groups=groups_of(list(row[4] or [])),
            )
            for row in rows
        ],
    )


def _runs(
    issues: list[CreatorVolumeIssue], token_lists: list[list[str]]
) -> list[CreatorRoleRun]:
    """Split one volume's issues into labelled runs, each issue in exactly one.

    A person who pencilled and cover-arted the same issue is one issue: the run it
    prints in is the first of pattern 7's groups that their roles reach, so the
    chips on a row never count the same number twice.
    """
    buckets: dict[str, list[int]] = {}
    for index, tokens in enumerate(token_lists):
        groups = groups_of(tokens)
        role = groups[0] if groups else "Other"
        buckets.setdefault(role, []).append(index)
    return [
        CreatorRoleRun(role=role, issues=[issues[index] for index in buckets[role]])
        for role in GROUP_ORDER
        if role in buckets
    ]


def creator_volumes(
    conn: psycopg.Connection,
    creator_id: int,
    group: str = "all",
    read_only: bool = True,
) -> CreatorVolumes | None:
    """The grouped issue list for one creator, or None when they are unknown."""
    with conn.cursor() as cur:
        cur.execute("select name from canonical_creator where id = %s", (creator_id,))
        found = cur.fetchone()
        if found is None:
            return None
        cur.execute(
            CREATOR_VOLUMES_SQL,
            {
                "id": creator_id,
                "group": group,
                "group_tokens": GROUP_TOKENS.get(group, []),
                "read_only": read_only,
            },
        )
        rows = cur.fetchall()

    groups: list[CreatorVolumeGroup] = []
    for row in rows:
        issues = [
            CreatorVolumeIssue(
                number=str(issue["number"]),
                read=bool(issue["read"]),
                on_shelf=bool(issue["on_shelf"]),
                canonical_issue_id=issue["canonical_issue_id"],
            )
            for issue in row[8]
        ]
        tokens = [list(issue["tokens"] or []) for issue in row[8]]
        groups.append(
            CreatorVolumeGroup(
                series_id=row[0],
                name=row[1],
                year=row[2],
                cover_url=row[3],
                cv_volume_id=row[4],
                issue_count=row[5],
                read_count=row[6],
                on_shelf=row[7],
                runs=_runs(issues, tokens),
            )
        )
    return CreatorVolumes(
        canonical_creator_id=creator_id,
        name=found[0],
        total_issues=sum(group.issue_count for group in groups),
        total_read=sum(group.read_count for group in groups),
        total_volumes=len(groups),
        groups=groups,
    )


def load_creator(
    conn: psycopg.Connection, creator_id: int
) -> CreatorDetail | None:
    with conn.cursor() as cur:
        cur.execute(DETAIL_SQL, (creator_id,))
        row = cur.fetchone()
        if row is None:
            return None
        aliases: list[str] = []
        if row[3] is not None:
            cur.execute(ALIASES_SQL, (row[3],))
            aliases = [item[0] for item in cur.fetchall()]
    return CreatorDetail(
        canonical_creator_id=row[0],
        name=row[1],
        aliases=aliases,
        cv_person_id=row[2],
        gcd_creator_id=row[3],
        roles=_roles(row[4]),
        catalog_issues=row[5],
        owned_issues=row[6],
        read_issues=row[7],
        favourite=row[8],
    )


def unknown(conn: psycopg.Connection, creator_id: int) -> bool:
    with conn.cursor() as cur:
        cur.execute("select 1 from canonical_creator where id = %s", (creator_id,))
        return cur.fetchone() is None


def roles_of(conn: psycopg.Connection, creator_id: int) -> list[str]:
    with conn.cursor() as cur:
        cur.execute(ROLE_VOCABULARY_SQL, (creator_id,))
        return [row[0] for row in cur.fetchall()]


def creator_issues(
    conn: psycopg.Connection,
    creator_id: int,
    page: int,
    page_size: int,
    role: str | None = None,
    scope: str = "all",
) -> CreatorIssuesPage:
    if scope == "shelf":
        order = f"coalesce(nullif(gs.name, ''), 'Unknown series'), {SERIES_ISSUE_ORDER}"
    else:
        order = "coalesce(nullif(gs.name, ''), 'Unknown series'), gi.number, d.gcd_issue_id"
    sql = ISSUES_SQL.format(order=order)
    offset = (page - 1) * page_size
    with conn.cursor() as cur:
        cur.execute(
            sql,
            (creator_id, creator_id, role, role, scope, page_size, offset),
        )
        rows = cur.fetchall()
    total = int(rows[0][-1]) if rows else 0
    return CreatorIssuesPage(
        total=total,
        page=page,
        page_size=page_size,
        items=[
            CreatorIssue(
                gcd_issue_id=row[0],
                series_name=row[1],
                issue_number=row[2],
                roles=list(row[3]),
                source=row[4],
                owned=row[5],
                read=row[6],
                canonical_issue_id=row[7],
            )
            for row in rows
        ],
    )
