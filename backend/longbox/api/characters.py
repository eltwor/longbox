"""Characters: who appears where, and which issues two characters share.

Everything here reads Postgres; no endpoint in this module can call ComicVine."""

from __future__ import annotations

import psycopg
from pydantic import BaseModel

from longbox import tints
from longbox.api.library import SERIES_ISSUE_ORDER
from longbox.story_characters import STORY_CONTENT_TYPES

# The issues the shelf actually holds, by GCD id. One place, so "owned" means
# the same thing here as it does on the library page.
LIVE_ISSUES = (
    "(select distinct gcd_issue_id from issue_crosswalk where orphaned_at is null)"
)

# Counts come from `character_stats` (D53), not from the view. The view is one row
# per (canonical character, issue) — after C1 a character's appearances are the
# appearances of every GCD row that belongs to it, deduplicated per pair — and
# aggregating it per request is what made this endpoint take 13 seconds: three
# `count(*)` subqueries for every candidate row of 60,989.
#
# The table holds exactly those three counts, written by `longbox.character_stats`;
# a row is missing only before the first rebuild, so the coalesce keeps an unfilled
# character reading as zero rather than dropping out of the page.
STATS_JOIN = "left join character_stats st on st.canonical_id = cc.id"

COUNTS = """
       coalesce(st.catalog_issues, 0) as catalog_issues,
       coalesce(st.owned_issues, 0) as owned_issues,
       coalesce(st.read_issues, 0) as read_issues
"""

# A row that has been folded into another one is not listed: the point of C1 is one
# entry per person, and the survivor is the entry. `canonical_id <> cc.id` keeps
# the survivor itself, which owns its own membership row.
#
# D53 made this a set. As a correlated `not exists` it was one index probe per
# candidate row — 60,989 of them, ~140ms of `/characters` — where the absorbed ids are
# a single hash join over `character_member` (66k rows) computed once.
ABSORBED_CTE = """
absorbed as (
    select p.id
    from canonical_character p
    join character_member m on m.gcd_character_id = p.gcd_character_id
    where m.canonical_id <> p.id
)"""

NOT_ABSORBED = "       a.id is null"

# A character's family: every row that belongs to it, itself included. `member_id`
# is the row that is named, `cid` is the entry that owns it.
#
# D101: the second branch is every character with no membership row to start from —
# the ComicVine-only rows, and a GCD row the merge has not reached yet (today none,
# but `character_member` is a projection a rebuild regenerates, so "all of them have
# one" is a fact about last night's run, not a property of this statement). It was
# `gcd_character_id is null`, which silently dropped a GCD row between its insert and
# the next merge: browse listed it, a search could not find it. Membership is how a
# family is discovered, not how a character is allowed to exist.
FAMILY_CTE = """
fam as (
    select m.canonical_id as cid, p.id as member_id, p.name as member_name
    from character_member m
    join canonical_character p on p.gcd_character_id = m.gcd_character_id
    union all
    select cc.id, cc.id, cc.name
    from canonical_character cc
    left join character_member m2 on m2.gcd_character_id = cc.gcd_character_id
    where m2.gcd_character_id is null
)"""

# D46: how many shelf issues one *persona* appears in. `v_character_issue` cannot
# answer this — it has already folded every persona into its person, which is the whole
# point of C1 — so the count is taken one level down, from the persona's own credit
# rows, through the same live crosswalk the view uses.
#
# Written once because two queries need it: the list's family map and the detail's
# lateral. If the ordering says "more appearances first" in one place and "lowest id
# first" in the other, a person's portrait would change with the page.
# D53 moved that count into `character_stats.persona_shelf_issues`: the family map is
# built over `imaged`, ~3k rows, and counting per persona through the crosswalk was
# the rest of `/characters/most-read`'s 2.4s.
PERSONA_SHELF = "coalesce(pst.persona_shelf_issues, 0)"
PERSONA_JOIN = "left join character_stats pst on pst.canonical_id = p.id"

# D46: the family's best portrait, for the people whose own ComicVine row has none.
#
# A merged person (C1) usually has `cv_character_id` null — the survivor is a GCD
# filing, not a ComicVine character — so D40's pull, which fills `cv.character`
# per *persona*, can never give the person page a picture. The rule here is the one
# a reader would use: show the persona the shelf knows best.
#
# `imaged` is small (every ComicVine character with a picture, ~3k rows) and `family`
# is one `distinct on` over the membership table, so the list pays two cheap CTEs
# rather than a lateral per view row.
FAMILY_IMAGE_CTE = f"""
imaged as (
    select p.id,
           p.gcd_character_id,
           c2.image_url,
           {PERSONA_SHELF} as shelf_issues
    from canonical_character p
    join cv.character c2 on c2.cv_character_id = p.cv_character_id
    {PERSONA_JOIN}
    where c2.image_url is not null
),
family_image as (
    select distinct on (m.canonical_id) m.canonical_id as cid, i.image_url
    from character_member m
    join imaged i on i.gcd_character_id = m.gcd_character_id
    order by m.canonical_id, i.shelf_issues desc, i.id
)"""

# The person's name, with the row's own name as the fallback for anyone who is
# nobody's person: a nameless row, or a filing no heuristic could key.
PERSON_JOIN = "left join character_person cp on cp.canonical_id = cc.id"
DISPLAY_NAME = "coalesce(cp.display_name, cc.name)"
# A person's disambiguation is the name it now prints, so it is noise; a row that is
# not a person keeps its own.
DISAMBIGUATION = (
    "case when cp.display_name is null then cc.disambiguation else null end"
)

# Who a query hits: the entry whose own name matches, or whose family's names or
# aliases match. `hit` then carries the persona that matched, so a search for
# "Robin" can say which Robin each result is.
# D53: the match set is built once, and the rank and the alias are read off it.
#
# Those two used to be correlated subqueries against `fam` — a materialized CTE of
# 67,190 rows with no index — so the planner re-scanned it per candidate row. For
# "robin" that was 51 rows times five CTE scans and 470ms of a 625ms query, all of it
# spent finding the same shortlist over again. One pass over the matching names gives
# the same three facts the rank needs and the shortest name the alias prints.
MATCH_CTE = """
match_names as (
    select f.cid, f.member_name as name
    from fam f
    where lower(f.member_name) like %(pat)s
    union
    select f.cid, n.name
    from fam f
    join canonical_character_name n on n.canonical_character_id = f.member_id
    where lower(n.name) like %(pat)s
),
hit as (
    select cid,
           -- The shortest matching name is the one to print: a query for "Robin"
           -- means the persona, not "Red Robin".
           (array_agg(name order by length(name), name))[1] as alias,
           bool_or(lower(name) = %(exact)s) as exact_name,
           bool_or(lower(name) like %(prefix)s) as prefix_name
    from match_names
    group by cid
)"""

# The browse case's rank: with every name matching, the generic `case` can only
# separate a nameless row (rank 0, which is what `lower(name) = ''` gets it there)
# from everything else (rank 1).
BROWSE_RANK = (
    f"       (case when lower({DISPLAY_NAME}) = '' then 0 else 1 end) as match_rank"
)

# Whether a character has anything on the shelf at all. This is what the picker's
# default filter is: a reader typing "Batman" means the Batman they own. D53: the
# shelf count is already in the row, so this is a comparison, not a second pass.
ON_SHELF = "       coalesce(st.owned_issues, 0) > 0 as on_shelf"

# D5: the typeahead's order, and the reason "Batman" is one entry rather than
# thirty. An exact name or alias beats a prefix, which beats a substring; inside a
# tier the character you have read most comes first. Without this a search for
# "Batman" opens on "**DELETE** Batman", which is a filing joke, not a character.
#
# D101: `h.exact_name` only counts when there is a term. An empty term lowers to `''`,
# and a family that holds a nameless persona then "matched exactly" — so Jean-Paul
# Valley (whose family holds the unnamed GCD 80506) rose to rank 0 on the browse page
# and pushed everyone else down a slot, while the empty-term statement that skips the
# match set ranked him by his own name. Two shapes for one question, and the browse
# page was the one that read right: with no term the rank is the display name's.
MATCH_RANK = """
       (case
           when lower({display}) = %(exact)s then 0
           when %(exact)s <> '' and h.exact_name then 0
           when lower({display}) like %(prefix)s then 1
           when h.prefix_name then 1
           else 2
       end) as match_rank
"""

# One row per character whose name or aliases match, with the alias that matched
# so a search for "Robin" can say which of the twenty-odd Robins it found. `known`
# holds every match and its rank; the outer select applies the scope, so the page's
# totals and its rows can never disagree about what matched.
SEARCH_SQL = f"""
with {FAMILY_CTE},
{ABSORBED_CTE},
{MATCH_CTE},
known as (
    select cc.id,
           {DISPLAY_NAME} as name,
           {DISAMBIGUATION} as disambiguation,
           cc.year_first_published,
           h.alias as hit_alias,
           {COUNTS},
           {ON_SHELF},
           -- D164: the dump holds the same person several times over — "Hal Jordan"
           -- is a US row with ComicVine's id and a Spanish "Lanterna Verde" row with
           -- more credits — and credits alone put the foreign persona first. A row
           -- ComicVine can name is a row a reader can check, so it sorts first.
           (cc.cv_character_id is not null) as has_cv,
           {MATCH_RANK.format(display=DISPLAY_NAME)}
    from hit h
    join canonical_character cc on cc.id = h.cid
    {PERSON_JOIN}
    {STATS_JOIN}
    left join absorbed a on a.id = cc.id
    where {NOT_ABSORBED}
)
select id, name, disambiguation, year_first_published,
       case when lower(name) like %(pat)s then null else hit_alias end as matched_alias,
       catalog_issues, owned_issues, read_issues, on_shelf, match_rank
from known
where %(scope)s = 'all'
   or (%(scope)s = 'shelf' and on_shelf)
   or (%(scope)s = 'catalog' and not on_shelf)
order by match_rank, read_issues desc, has_cv desc, lower(name), id
limit %(limit)s offset %(offset)s
"""

# D53: the browse case — an empty query, which matches every character.
#
# With no term there is no match set worth building: every name matches, the alias is
# discarded, and the only two ranks are "nameless" and everything else. The generic
# statement paid for the shortlist anyway (a 67k-row `union` aggregated per character:
# 10s for the same page), so the empty term reads the table directly. The rows are the
# generic statement's rows — `tests/test_character_stats.py` pins the two against each
# other — and the rank falls back to what the generic `case` computes when every name
# matches: 0 for an empty name, 1 for the rest.
SEARCH_BROWSE_SQL = f"""
with {ABSORBED_CTE},
known as (
    select cc.id,
           {DISPLAY_NAME} as name,
           {DISAMBIGUATION} as disambiguation,
           cc.year_first_published,
           {COUNTS},
           {ON_SHELF},
           {BROWSE_RANK}
    from canonical_character cc
    {PERSON_JOIN}
    {STATS_JOIN}
    left join absorbed a on a.id = cc.id
    where {NOT_ABSORBED}
)
select id, name, disambiguation, year_first_published,
       null::text as matched_alias,
       catalog_issues, owned_issues, read_issues, on_shelf, match_rank
from known
where %(scope)s = 'all'
   or (%(scope)s = 'shelf' and on_shelf)
   or (%(scope)s = 'catalog' and not on_shelf)
order by match_rank, read_issues desc, lower(name), id
limit %(limit)s offset %(offset)s
"""

SEARCH_BROWSE_TOTALS_SQL = f"""
with {ABSORBED_CTE}
select count(*) filter (where coalesce(st.owned_issues, 0) > 0) as shelf_total,
       count(*) filter (where coalesce(st.owned_issues, 0) = 0) as catalog_total
from canonical_character cc
{STATS_JOIN}
left join absorbed a on a.id = cc.id
where {NOT_ABSORBED}
"""

# The two counts the picker needs to say "12 more in the catalogue": every match,
# split by whether the shelf holds any of it. Same CTEs, so it cannot drift.
SEARCH_TOTALS_SQL = f"""
with {FAMILY_CTE},
{ABSORBED_CTE},
{MATCH_CTE},
known as (
    select {ON_SHELF}
    from hit h
    join canonical_character cc on cc.id = h.cid
    {PERSON_JOIN}
    {STATS_JOIN}
    left join absorbed a on a.id = cc.id
    where {NOT_ABSORBED}
)
select count(*) filter (where on_shelf) as shelf_total,
       count(*) filter (where not on_shelf) as catalog_total
from known
"""

DETAIL_SQL = f"""
select cc.id,
       {DISPLAY_NAME} as name,
       {DISAMBIGUATION} as disambiguation,
       cc.year_first_published,
       cc.cv_character_id,
       cc.gcd_character_id,
       {COUNTS},
       -- The portrait chain, outermost first: what the owner pasted (D47), then the
       -- picture on the person's own ComicVine row (D40), then the best portrait among
       -- the personas merged into them (D46). Null all the way through, and the page
       -- draws its monogram (pattern 11).
       coalesce(ov.cover_url, c.image_url, family.image_url) as cover_url
from canonical_character cc
{PERSON_JOIN}
{STATS_JOIN}
left join cv.character c on c.cv_character_id = cc.cv_character_id
left join character_cover ov on ov.canonical_character_id = cc.id
-- D46: one lateral, over the person's own members (a handful of rows).
left join lateral (
    select c2.image_url
    from character_member m
    join canonical_character p on p.gcd_character_id = m.gcd_character_id
    join cv.character c2 on c2.cv_character_id = p.cv_character_id
    {PERSONA_JOIN}
    where m.canonical_id = cc.id
      and c2.image_url is not null
    order by {PERSONA_SHELF} desc, p.id
    limit 1
) family on true
where cc.id = %s
"""

# Every name the person answers to: the names of the rows that belong to it (its
# personas) and every alias GCD filed against those rows. The person's own name is
# not an alias of itself, and the list is capped in the UI, not here.
ALIASES_SQL = """
with fam as (
    select p.id as member_id, p.name as member_name
    from character_member m
    join canonical_character p on p.gcd_character_id = m.gcd_character_id
    where m.canonical_id = %(id)s
    union
    select cc.id, cc.name
    from canonical_character cc
    where cc.id = %(id)s
),
combined as (
    select member_name as name from fam
    union
    select n.name
    from fam f
    join canonical_character_name n on n.canonical_character_id = f.member_id
)
select distinct btrim(name) from combined
where btrim(name) <> ''
  and lower(btrim(name)) <> lower(%(display)s)
order by 1
"""

# The index covers the shelf unevenly, and the page says so: one number for the
# whole shelf, the same on every character page.
COVERAGE_SQL = """
select
    count(*) filter (
        where exists (
            select 1 from character_issue ci where ci.gcd_issue_id = can.gcd_issue_id
        )
    ) as indexed_shelf_issues,
    count(*) as total_shelf_issues
from canonical_issue can
where exists (
    select 1 from issue_crosswalk ic
    where ic.gcd_issue_id = can.gcd_issue_id and ic.orphaned_at is null
)
"""

# Issue rows for a set of (gcd_issue_id, source) pairs: series name and number
# from the GCD dump, owned and read derived, source already deduplicated by the
# caller's CTE.
ISSUE_PROJECTION = f"""
select d.gcd_issue_id,
       coalesce(nullif(gs.name, ''), 'Unknown series') as series_name,
       coalesce(gi.number, '') as issue_number,
       d.source,
       (live.gcd_issue_id is not null) as owned,
       (r.canonical_issue_id is not null) as read,
       ci.id as canonical_issue_id,
       count(*) over () as total
from {{source}} d
left join gcd.gcd_issue gi on gi.id = d.gcd_issue_id
left join gcd.gcd_series gs on gs.id = gi.series_id
left join {LIVE_ISSUES} live on live.gcd_issue_id = d.gcd_issue_id
left join canonical_issue ci on ci.gcd_issue_id = d.gcd_issue_id
left join user_issue_read r on r.canonical_issue_id = ci.id
{{where}}
order by {{order}}
limit %s offset %s
"""

CHARACTER_SOURCE = """
(select vi.issue_id as gcd_issue_id, vi.source
   from v_character_issue vi
  where vi.canonical_id = %s)
"""

COOCCURRENCE_SOURCE = """
(select a.issue_id as gcd_issue_id,
        case when bool_or(a.source = 'comicvine') then 'comicvine' else 'gcd' end
            as source
   from v_character_issue a
   join v_character_issue b on b.issue_id = a.issue_id
  where a.canonical_id = %s
    and b.canonical_id = %s
  group by a.issue_id)
"""


class CharacterItem(BaseModel):
    canonical_character_id: int
    name: str
    disambiguation: str | None
    year_first_published: int | None
    matched_alias: str | None
    catalog_issues: int
    owned_issues: int
    read_issues: int
    # D5: whether the shelf holds any of this character. The picker's default filter.
    on_shelf: bool = False


class CharacterPage(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[CharacterItem]
    # D5: every match, split by whether it is on the shelf, so the typeahead can
    # offer "N more in the catalogue" without a second query per keystroke.
    shelf_total: int = 0
    catalog_total: int = 0


class ShelfCoverage(BaseModel):
    """How much of the shelf the character index knows at all.

    Global, not per character: 1,751 of 4,592 shelf issues carry a character
    credit from either source. A character page cannot promise more than that.
    """

    indexed_shelf_issues: int
    total_shelf_issues: int


class CharacterDetail(BaseModel):
    canonical_character_id: int
    name: str
    disambiguation: str | None
    year_first_published: int | None
    cv_character_id: int | None
    gcd_character_id: int | None
    aliases: list[str]
    catalog_issues: int
    owned_issues: int
    read_issues: int
    shelf_coverage: ShelfCoverage
    #: D40: the portrait, from the character's ComicVine row. Null when no run has
    #: fetched it (or ComicVine has no picture), and the page draws a monogram.
    cover_url: str | None = None
    #: D103: the page's `--tint` — the portrait's own dominant colour, computed once
    #: from the portrait bytes and then read from `canonical_character.tint`. Null when
    #: there is no portrait (or no bytes to read), and the page falls back to
    #: `var(--color-accent)` exactly as a coverless volume page does.
    tint: str | None = None


class CharacterIssue(BaseModel):
    gcd_issue_id: int
    series_name: str
    issue_number: str
    source: str
    owned: bool
    read: bool
    canonical_issue_id: int | None


class CharacterIssuesPage(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[CharacterIssue]


class CharacterRef(BaseModel):
    id: int
    name: str


class CoOccurrencePage(BaseModel):
    a: CharacterRef
    b: CharacterRef
    total: int
    page: int
    page_size: int
    items: list[CharacterIssue]


class CharacterPortrait(BaseModel):
    """One card on the Characters landing: a person, and what they cost you."""

    canonical_character_id: int
    name: str
    disambiguation: str | None
    cover_url: str | None
    read_issues: int
    owned_issues: int


class MostReadPage(BaseModel):
    total: int
    #: How many characters the shelf has any read of, and any appearance at all.
    characters_read: int
    characters_on_shelf: int
    items: list[CharacterPortrait]


class CharacterVolumeIssue(BaseModel):
    """One issue inside a volume row: the number, and the two states a chip shows."""

    number: str
    read: bool
    on_shelf: bool
    #: D19: the shelf's issue this chip opens, or `null` for one it does not hold
    #: (a catalogue-only appearance has no page to link to).
    canonical_issue_id: int | None = None
    #: D187: the story this appearance was credited for, so a chip can say
    #: "History of the DCU: Part 7" instead of letting Jason Todd's 52 #8 credit read as
    #: "he is in this issue". Null on a ComicVine row (`character_issue.story_id` is
    #: null there — the publisher's credit is not a story's) and on an issue whose
    #: stories carry a single content story, where the label would say nothing.
    story_id: int | None = None
    story_title: str | None = None


class CharacterVolumeGroup(BaseModel):
    """D5, pattern 4: one volume with the issues the character appears in."""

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
    issues: list[CharacterVolumeIssue]


class VolumeTotals(BaseModel):
    issues: int
    volumes: int


class CharacterVolumes(BaseModel):
    """The grouped result list, for one character or for a pair.

    `groups` is the requested scope's rows; `shelf` and `appearances` are both
    scopes' totals, so the two tabs can carry their counts without a second call.
    """

    scope: str
    a: CharacterRef
    b: CharacterRef | None = None
    total_issues: int
    total_volumes: int
    shelf: VolumeTotals
    appearances: VolumeTotals
    groups: list[CharacterVolumeGroup]


# --- D5: the grouped result list --------------------------------------------

# A volume's own row: the issues a character appears in, grouped by series. The
# series is the unit a reader thinks in ("Batman (1940)"), so the grouping key is
# the GCD series and the owned volume is attached to it when there is one — that
# is where the cover and the shelf year come from. A series nobody owns still gets
# a row: "All appearances" means all of them, cover or no cover.
#
# C5/C5a: a split GCD series has no canonical_series row of its own — GCD 16530
# (Superman 2006) files its canonical issues under canonical series 91363, whose
# own gcd_series_id is the sibling 116 (Superman 1939, CV volume 773) — so the
# direct join leaves the group with no volume link and no cover. `resolved` adds
# the fallback, and its rule is exact:
#
#   - only ASSIGNED canonical issues vote: a canonical_issue row whose
#     canonical_series_id is not null. A NULL assignment abstains, and a GCD
#     issue with no canonical_issue row at all abstains too — neither counts as
#     a vote for "no series".
#   - when the assigned votes name exactly one canonical series, the GCD series
#     resolves to it; when they name two or more different ones, the series
#     stays unresolved (a conflict), and with no assigned votes at all it stays
#     unresolved too.
#   - C5a: the fallback then yields a link only when the resolved series'
#     cv_volume_id exists in cv.catalog_volume or cv.volume — the either-side
#     rule the volume route itself loads by (VOLUME_SQL's full join). The column
#     has no foreign key, so a canonical_series row alone is not proof of a live
#     route; a target in neither table leaves the group unresolved, never
#     linked to a dead volume.
#
# The direct (owned) branch is untouched by all of this. The grouping key stays
# the GCD series throughout: 116 and 16530 remain two rows, and both may link to
# volume 773. Name, year, order and counts keep their existing contracts — the
# resolution only supplies the link and the cover chain.
OWNED_SERIES_CTE = """
owned as (
    select distinct on (gcd_series_id) gcd_series_id, id, cv_volume_id, name
    from canonical_series
    where gcd_series_id is not null
    order by gcd_series_id, id
),
split as (
    select gi.series_id, min(can.canonical_series_id) as canonical_series_id
    from gcd.gcd_issue gi
    join canonical_issue can on can.gcd_issue_id = gi.id
    left join owned o on o.gcd_series_id = gi.series_id
    where o.gcd_series_id is null
      and can.canonical_series_id is not null
    group by gi.series_id
    having count(distinct can.canonical_series_id) = 1
),
resolved as (
    select o.gcd_series_id, o.id, o.cv_volume_id
    from owned o
    union all
    select s.series_id, cs.id, cs.cv_volume_id
    from split s
    join canonical_series cs on cs.id = s.canonical_series_id
    where exists (
        select 1 from cv.catalog_volume cat
         where cat.cv_volume_id = cs.cv_volume_id
    ) or exists (
        select 1 from cv.volume vol
         where vol.cv_volume_id = cs.cv_volume_id
    )
)
"""

SUBJECT_CTE = """
subject as (
    select vi.issue_id, vi.on_shelf, vi.read
    from v_character_issue vi
    where vi.canonical_id = %(a)s
      and (%(b)s::bigint is null or exists (
            select 1 from v_character_issue vb
             where vb.canonical_id = %(b)s and vb.issue_id = vi.issue_id
      ))
)
"""

VOLUME_GROUPS_SQL = f"""
with {SUBJECT_CTE},
{OWNED_SERIES_CTE},
grouped as (
    select gi.series_id,
           coalesce(nullif(o.name, ''), nullif(gs.name, ''), 'Unknown series') as name,
           coalesce(cat.start_year, gs.year_began) as year,
           catr.cover_url as catalogue_cover,
           r.id as canonical_series_id,
           r.cv_volume_id,
           count(*) as issue_count,
           count(*) filter (where s.read) as read_count,
           bool_or(s.on_shelf) as on_shelf,
           json_agg(
               json_build_object(
                   'number', coalesce(gi.number, ''),
                   'read', s.read,
                   'on_shelf', s.on_shelf,
                   -- D19: the chip opens the shelf's issue. A catalogue-only
                   -- appearance has no canonical row, and the chip stays text.
                   'canonical_issue_id', can.id,
                   -- D187: which story the appearance was credited for. Only where
                   -- the issue has more than one content story — with one, the label
                   -- would repeat what the whole issue already is. `character_issue`
                   -- holds the winning story per (person, issue), and a ComicVine row
                   -- has none, so its chip carries no label at all.
                   'story_id', case when story.content_stories > 1
                                    then story.story_id end,
                   'story_title', case when story.content_stories > 1
                                       then nullif(st.title, '') end
               )
               order by coalesce(gi.sort_code, 0), gi.id
           ) as issues
    from subject s
    join gcd.gcd_issue gi on gi.id = s.issue_id
    join gcd.gcd_series gs on gs.id = gi.series_id
    left join owned o on o.gcd_series_id = gi.series_id
    -- C5: the resolved series carries the link and the cover chain; the direct
    -- `owned` row above still carries the name and the year, so a split group
    -- keeps its own identity (Superman 2006) while opening the volume that
    -- holds its issues.
    left join resolved r on r.gcd_series_id = gi.series_id
    left join canonical_issue can on can.gcd_issue_id = gi.id
    -- D187: the row's own story, and how many content stories the issue has. The pair
    -- case (two characters) takes the first character's story: the row is one line for
    -- both, and the label is about the issue, not about which of the two led.
    left join lateral (
        select (select ci2.story_id
                  from character_issue ci2
                 where ci2.canonical_character_id = %(a)s
                   and ci2.gcd_issue_id = gi.id
                   and ci2.story_id is not null
                 order by ci2.story_id
                 limit 1) as story_id,
               (select count(*)
                  from gcd.gcd_story cst
                  join gcd.gcd_story_type ct on ct.id = cst.type_id
                 where cst.issue_id = gi.id
                   and ct.name = any(%(types)s)) as content_stories
    ) story on true
    left join gcd.gcd_story st on st.id = story.story_id
    left join cv.catalog_volume cat on cat.cv_volume_id = o.cv_volume_id
    left join cv.catalog_volume catr on catr.cv_volume_id = r.cv_volume_id
    where %(scope)s = 'all' or s.on_shelf
    group by gi.series_id, o.name, gs.name, gs.year_began, cat.start_year,
             catr.cover_url, r.id, r.cv_volume_id
)
select g.series_id, g.name, g.year,
       -- D85: the Library card's chain, in the Library's order — the owner's pasted
       -- cover, then the catalogue's, then the first fetched issue's — so a group and
       -- its card cannot disagree about the picture. Only about 150 of the 9,735
       -- catalogue rows carry a cover, and a shelf series that is GCD-only or was never
       -- enriched has none, which is why the card drew a cover and this page drew a
       -- monogram.
       coalesce(custom.cover_url, g.catalogue_cover, face.cover_url) as cover_url,
       g.cv_volume_id, g.issue_count, g.read_count, g.on_shelf, g.issues
from grouped g
left join user_series_cover custom on custom.canonical_series_id = g.canonical_series_id
left join lateral (
    -- The Library's `face`, the same aggregate and the same order: the earliest
    -- dated issue's cover, so the two surfaces pick the same picture.
    select (array_agg(i.cover_url order by i.cover_date nulls last, i.cv_issue_id))[1]
               as cover_url
    from cv.issue i
    where i.cv_volume_id = g.cv_volume_id
) face on true
order by lower(g.name), g.series_id
"""

VOLUME_TOTALS_SQL = f"""
with {SUBJECT_CTE}
select count(*) filter (where s.on_shelf) as shelf_issues,
       count(*) as all_issues,
       count(distinct case when s.on_shelf then gi.series_id end) as shelf_volumes,
       count(distinct gi.series_id) as all_volumes
from subject s
join gcd.gcd_issue gi on gi.id = s.issue_id
"""

# The landing's grid: the people this shelf has read most of. `v_character_issue`
# is one row per (character, issue), so `count(*)` is issues, not rows of anything
# else, and the filter is the same read mark the rest of the app uses.
#
# One statement, one pass over the view: the two counts the page's mono line needs
# ride along with the cards, because a second aggregate over 1.19M rows costs more
# than the page is worth. The person join and the portrait join are joins, not
# per-row subselects — the subselect version took four times as long.
MOST_READ_SQL = f"""
with {FAMILY_IMAGE_CTE},
per_character as (
    -- D53: the counts are one row each in `character_stats`, so this is a join and
    -- no longer a grouped pass over 1.19M view rows. `catalog_issues > 0` is the
    -- view's own membership rule: a folded persona has a stats row too (D46's
    -- per-persona shelf count) but appears nowhere, and must not be carded.
    select cc.id,
           coalesce(cp.display_name, cc.name) as name,
           case when cp.display_name is null then cc.disambiguation else null end
               as disambiguation,
           -- The same chain the detail reads — the owner's portrait, then the own
           -- image, then the family's best — so a card and its page cannot show
           -- different people.
           coalesce(ov.cover_url, c.image_url, f.image_url) as cover_url,
           coalesce(st.read_issues, 0) as read_issues,
           coalesce(st.owned_issues, 0) as owned_issues
    from canonical_character cc
    join character_stats st on st.canonical_id = cc.id and st.catalog_issues > 0
    left join character_person cp on cp.canonical_id = cc.id
    left join cv.character c on c.cv_character_id = cc.cv_character_id
    left join family_image f on f.cid = cc.id
    left join character_cover ov on ov.canonical_character_id = cc.id
),
counts as (
    select count(*) filter (where read_issues > 0) as characters_read,
           count(*) filter (where owned_issues > 0) as characters_on_shelf
    from per_character
)
select p.id, p.name, p.disambiguation, p.cover_url, p.read_issues, p.owned_issues,
       c.characters_read, c.characters_on_shelf,
       count(*) over () as total
from per_character p
cross join counts c
where p.read_issues > 0
order by p.read_issues desc, p.id
limit %s offset %s
"""

# Only reached when a page past the end returns nothing: the cards carry the
# counts, so this is the price of an empty page and nobody's usual path.
LANDING_COUNTS_SQL = """
select st.canonical_id,
       st.read_issues,
       st.owned_issues
from character_stats st
where st.catalog_issues > 0
"""


def most_read(conn: psycopg.Connection, limit: int, offset: int) -> MostReadPage:
    """Characters with a read mark, most read first: the landing's grid."""
    with conn.cursor() as cur:
        cur.execute(MOST_READ_SQL, (limit, offset))
        rows = cur.fetchall()
        if rows:
            total = int(rows[0][8])
            read_characters = int(rows[0][6])
            shelf_characters = int(rows[0][7])
        else:
            cur.execute(LANDING_COUNTS_SQL)
            totals = cur.fetchall()
            read_characters = sum(1 for row in totals if row[1] > 0)
            shelf_characters = sum(1 for row in totals if row[2] > 0)
            total = read_characters
    return MostReadPage(
        total=total,
        characters_read=read_characters,
        characters_on_shelf=shelf_characters,
        items=[
            CharacterPortrait(
                canonical_character_id=row[0],
                name=row[1],
                disambiguation=row[2],
                cover_url=row[3],
                read_issues=row[4],
                owned_issues=row[5],
            )
            for row in rows
        ],
    )


def _ref(conn: psycopg.Connection, character_id: int) -> CharacterRef:
    with conn.cursor() as cur:
        cur.execute(
            "select cc.id, coalesce(cp.display_name, cc.name) "
            "from canonical_character cc "
            "left join character_person cp on cp.canonical_id = cc.id "
            "where cc.id = %s",
            (character_id,),
        )
        row = cur.fetchone()
    return CharacterRef(id=character_id, name=row[1] if row else "")


def character_volumes(
    conn: psycopg.Connection,
    a: int,
    b: int | None,
    scope: str,
) -> CharacterVolumes:
    """The grouped issue list for one character, or for two together.

    One read: the groups, and both scopes' totals, so the tabs carry counts that
    come from the same query as the rows they filter.
    """
    a = resolve_character(conn, a) or a
    if b is not None:
        b = resolve_character(conn, b) or b
    params = {"a": a, "b": b, "scope": scope, "types": list(STORY_CONTENT_TYPES)}
    with conn.cursor() as cur:
        cur.execute(VOLUME_TOTALS_SQL, params)
        shelf_issues, all_issues, shelf_volumes, all_volumes = cur.fetchone()
        cur.execute(VOLUME_GROUPS_SQL, params)
        rows = cur.fetchall()
    groups = [
        CharacterVolumeGroup(
            series_id=row[0],
            name=row[1],
            year=row[2],
            cover_url=row[3],
            cv_volume_id=row[4],
            issue_count=row[5],
            read_count=row[6],
            on_shelf=row[7],
            issues=[CharacterVolumeIssue(**issue) for issue in row[8]],
        )
        for row in rows
    ]
    scoped_issues = all_issues if scope == "all" else shelf_issues
    scoped_volumes = all_volumes if scope == "all" else shelf_volumes
    return CharacterVolumes(
        scope=scope,
        a=_ref(conn, a),
        b=_ref(conn, b) if b is not None else None,
        total_issues=int(scoped_issues),
        total_volumes=int(scoped_volumes),
        shelf=VolumeTotals(issues=int(shelf_issues), volumes=int(shelf_volumes)),
        appearances=VolumeTotals(issues=int(all_issues), volumes=int(all_volumes)),
        groups=groups,
    )


def search_characters(
    conn: psycopg.Connection, q: str, page: int, page_size: int, scope: str = "all"
) -> CharacterPage:
    query = q.strip()
    offset = (page - 1) * page_size
    lowered = query.lower()
    params = {
        "pat": f"%{lowered}%",
        "exact": lowered,
        "prefix": f"{lowered}%",
        "scope": scope,
        "limit": page_size,
        "offset": offset,
    }
    # An empty term matches everything, so there is no shortlist to build: the browse
    # statement answers the same page from `character_stats` alone.
    page_sql = SEARCH_SQL if lowered else SEARCH_BROWSE_SQL
    totals_sql = SEARCH_TOTALS_SQL if lowered else SEARCH_BROWSE_TOTALS_SQL
    with conn.cursor() as cur:
        cur.execute(page_sql, params)
        rows = cur.fetchall()
        cur.execute(totals_sql, params)
        shelf_total, catalog_total = cur.fetchone()
    # The totals statement answers for both scopes at once, so the page's own total is
    # read off it rather than counted a second time by a window function over every
    # match (D53: that window cost 130ms of a 800ms page).
    total = (
        int(shelf_total) + int(catalog_total)
        if scope == "all"
        else int(shelf_total if scope == "shelf" else catalog_total)
    )
    items = [
        CharacterItem(
            canonical_character_id=row[0],
            name=row[1],
            disambiguation=row[2],
            year_first_published=row[3],
            matched_alias=row[4],
            catalog_issues=row[5],
            owned_issues=row[6],
            read_issues=row[7],
            on_shelf=row[8],
        )
        for row in rows
    ]
    return CharacterPage(
        total=total,
        page=page,
        page_size=page_size,
        items=items,
        shelf_total=int(shelf_total),
        catalog_total=int(catalog_total),
    )


def shelf_coverage(conn: psycopg.Connection) -> ShelfCoverage:
    with conn.cursor() as cur:
        cur.execute(COVERAGE_SQL)
        indexed, total = cur.fetchone()
    return ShelfCoverage(indexed_shelf_issues=indexed, total_shelf_issues=total)


def load_character(conn: psycopg.Connection, character_id: int) -> CharacterDetail | None:
    survivor = resolve_character(conn, character_id)
    if survivor is None:
        return None
    character_id = survivor
    with conn.cursor() as cur:
        cur.execute(DETAIL_SQL, (character_id,))
        row = cur.fetchone()
        if row is None:
            return None
        display = row[1]
        cur.execute(ALIASES_SQL, {"id": character_id, "display": display})
        aliases = [item[0] for item in cur.fetchall()]
    return CharacterDetail(
        canonical_character_id=row[0],
        name=row[1],
        disambiguation=row[2],
        year_first_published=row[3],
        cv_character_id=row[4],
        gcd_character_id=row[5],
        aliases=aliases,
        catalog_issues=row[6],
        owned_issues=row[7],
        read_issues=row[8],
        shelf_coverage=shelf_coverage(conn),
        cover_url=row[9],
        # D103: the colour the page is lit by, from the portrait it is showing. The
        # first read of a portrait decodes it (D92 cache first, one plain `urllib` GET
        # otherwise, never the ComicVine client) and the write lands in this request's
        # transaction; every later read is a column read.
        tint=tints.ensure_character(conn, row[0], row[9]),
    )


IMAGE_TARGET_SQL = """
select cc.cv_character_id, c.image_url
from canonical_character cc
left join cv.character c on c.cv_character_id = cc.cv_character_id
where cc.id = %s
"""


def image_target(
    conn: psycopg.Connection, character_id: int
) -> tuple[int | None, str | None] | None:
    """`(cv_character_id, portrait)` for the page's character, or None if unknown.

    Resolved through the same survivor rule the page uses, so a link kept from
    before a merge asks about the row that now holds the appearances (D41).
    """
    survivor = resolve_character(conn, character_id)
    if survivor is None:
        return None
    with conn.cursor() as cur:
        cur.execute(IMAGE_TARGET_SQL, (survivor,))
        row = cur.fetchone()
    return None if row is None else (row[0], row[1])


RESOLVE_SQL = """
with target as (select gcd_character_id from canonical_character where id = %s)
select coalesce(
           (select m.canonical_id from character_member m
              join target t on t.gcd_character_id = m.gcd_character_id),
           (select id from canonical_character where id = %s)
       )
"""


def resolve_character(conn: psycopg.Connection, character_id: int) -> int | None:
    """The survivor for an id: the character itself, or whoever absorbed it.

    A link kept from before a merge still works, and lands on the one entry that
    now holds the appearances.
    """
    with conn.cursor() as cur:
        cur.execute(RESOLVE_SQL, (character_id, character_id))
        row = cur.fetchone()
    return None if row is None or row[0] is None else row[0]


def unknown(conn: psycopg.Connection, character_id: int) -> bool:
    with conn.cursor() as cur:
        cur.execute("select 1 from canonical_character where id = %s", (character_id,))
        return cur.fetchone() is None


def _issue_page(
    conn: psycopg.Connection,
    sql: str,
    params: tuple,
    page: int,
    page_size: int,
) -> CharacterIssuesPage:
    offset = (page - 1) * page_size
    with conn.cursor() as cur:
        cur.execute(sql, (*params, page_size, offset))
        rows = cur.fetchall()
    total = int(rows[0][-1]) if rows else 0
    return CharacterIssuesPage(
        total=total,
        page=page,
        page_size=page_size,
        items=[
            CharacterIssue(
                gcd_issue_id=row[0],
                series_name=row[1],
                issue_number=row[2],
                source=row[3],
                owned=row[4],
                read=row[5],
                canonical_issue_id=row[6],
            )
            for row in rows
        ],
    )


def character_issues(
    conn: psycopg.Connection,
    character_id: int,
    page: int,
    page_size: int,
    scope: str = "all",
) -> CharacterIssuesPage:
    survivor = resolve_character(conn, character_id)
    if survivor is None:
        return CharacterIssuesPage(total=0, page=page, page_size=page_size, items=[])
    character_id = survivor
    if scope == "shelf":
        where = "where live.gcd_issue_id is not null"
        order = f"gs.name, {SERIES_ISSUE_ORDER}"
    else:
        where = ""
        order = "gs.name, gi.number, d.gcd_issue_id"
    sql = ISSUE_PROJECTION.format(source=CHARACTER_SOURCE, where=where, order=order)
    return _issue_page(conn, sql, (character_id,), page, page_size)


def co_occurrence(
    conn: psycopg.Connection,
    a: int,
    b: int,
    page: int,
    page_size: int,
) -> CoOccurrencePage:
    a = resolve_character(conn, a) or a
    b = resolve_character(conn, b) or b
    with conn.cursor() as cur:
        cur.execute(
            "select cc.id, coalesce(cp.display_name, cc.name) "
            "from canonical_character cc "
            "left join character_person cp on cp.canonical_id = cc.id "
            "where cc.id in (%s, %s)",
            (a, b),
        )
        names = {row[0]: row[1] for row in cur.fetchall()}
    sql = ISSUE_PROJECTION.format(
        source=COOCCURRENCE_SOURCE,
        where="",
        order="gs.name, gi.number, d.gcd_issue_id",
    )
    shared = _issue_page(conn, sql, (a, b), page, page_size)
    return CoOccurrencePage(
        a=CharacterRef(id=a, name=names.get(a, "")),
        b=CharacterRef(id=b, name=names.get(b, "")),
        total=shared.total,
        page=shared.page,
        page_size=shared.page_size,
        items=shared.items,
    )
