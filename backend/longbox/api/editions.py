"""Owned editions and the history projection that hangs off them.

The write is `user_edition_owned` only; the grouping rule lives in `v_read_group`."""

from __future__ import annotations

import csv
import io
import re
from datetime import date

import psycopg
from pydantic import BaseModel

from longbox.api.covers import FIRST_ISSUE_ORDER

# An edition "touches the shelf" when it reprints an issue the shelf actually
# holds — the crosswalk filter is what makes that true, since edition_issue also
# covers issues whose crosswalk row is orphaned. D8's Browse table prints both
# numbers it can be asked about: every issue the book contains, and the ones the
# shelf holds.
EDITION_SIZES = """
select ei.canonical_edition_id as edition_id,
       count(*) as issue_count,
       count(*) filter (
           where exists (
               select 1 from issue_crosswalk ic
               where ic.cv_issue_id = ci.cv_issue_id and ic.orphaned_at is null
           )
       ) as shelf_issue_count
from edition_issue ei
join canonical_issue ci on ci.id = ei.canonical_issue_id
group by ei.canonical_edition_id
"""

# D37: the cover Browse's rows draw when the owner has set none — the book's first
# issue, by the order the issue lists print. One row per book, so the join cannot
# multiply the table.
BROWSE_COVERS = f"""
edition_covers as (
    select distinct on (ei.canonical_edition_id)
           ei.canonical_edition_id as edition_id,
           i.cover_url
    from edition_issue ei
    join canonical_issue ci on ci.id = ei.canonical_issue_id
    join cv.issue i on i.cv_issue_id = ci.cv_issue_id
    where i.cover_url is not null
    order by ei.canonical_edition_id, {FIRST_ISSUE_ORDER}
)
"""

# Browse is search-first: text matches the name an edition has in GCD or the
# display title C2 derives from it, because the page prints the title and a
# reader searches for what they see.
BROWSE_WHERE = """
where (lower(e.name) like '%%' || lower(%s) || '%%'
       or lower(v.display_title) like '%%' || lower(%s) || '%%')
  and (%s = 'all'
       or (%s = 'only' and e.is_collection)
       or (%s = 'exclude' and not e.is_collection))
  -- D36: a `?ed=` link names one book. Browse has no pane, so the row is what it
  -- can open: the filter makes the table hold exactly that book, whether or not
  -- its title matches a search.
  and (%s::bigint is null or e.id = %s::bigint)
"""

EDITIONS_SQL = f"""
with sizes as ({EDITION_SIZES}),
{BROWSE_COVERS}
select e.id,
       e.name,
       e.number,
       e.year,
       e.page_count,
       e.is_collection,
       v.owned,
       s.shelf_issue_count,
       v.display_title,
       v.subtitle,
       s.issue_count,
       -- D21: the word the row's badge prints, so a relabel shows up in Browse
       -- without a second request. `kind_label` turns it into English.
       v.kind,
       v.format,
       -- D37: the owner's jacket, else the book's first issue, else nothing.
       coalesce(uc.cover_url, dc.cover_url)
from canonical_edition e
join sizes s on s.edition_id = e.id
join v_edition v on v.edition_id = e.id
left join edition_covers dc on dc.edition_id = e.id
left join edition_cover uc on uc.canonical_edition_id = e.id
{BROWSE_WHERE}
order by lower(e.name), e.number, e.id
limit %s offset %s
"""

EDITIONS_TOTAL_SQL = f"""
with sizes as ({EDITION_SIZES}),
{BROWSE_COVERS}
select count(*)
from canonical_edition e
join sizes s on s.edition_id = e.id
join v_edition v on v.edition_id = e.id
{BROWSE_WHERE}
"""

# The Owned tab: what the owner has said is in their hands, plus the custom
# books they typed in (those cannot be found anywhere else — Browse is the
# derived catalogue), each with the two counts its row and its pane print.
OWNED_SIZES = f"""
sizes as ({EDITION_SIZES}),
derived_reads as (
    select ei.canonical_edition_id as edition_id, count(*) as read_issues
    from edition_issue ei
    join canonical_issue ci on ci.id = ei.canonical_issue_id
    join user_issue_read r on r.canonical_issue_id = ei.canonical_issue_id
    join issue_crosswalk ic
        on ic.cv_issue_id = ci.cv_issue_id and ic.orphaned_at is null
    group by ei.canonical_edition_id
),
derived_cover as (
    select distinct on (ei.canonical_edition_id)
           ei.canonical_edition_id as edition_id,
           cvi.cover_url
    from edition_issue ei
    join canonical_issue ci on ci.id = ei.canonical_issue_id
    join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id
    where cvi.cover_url is not null
    order by ei.canonical_edition_id, ci.id
),
custom_sizes as (
    select ui.user_edition_id as edition_id,
           count(*) as issue_count,
           count(*) filter (
               where exists (
                   select 1 from user_issue_read r
                   where r.canonical_issue_id = ui.canonical_issue_id
               )
           ) as read_issues
    from user_edition_issue ui
    group by ui.user_edition_id
),
custom_cover as (
    select distinct on (ui.user_edition_id)
           ui.user_edition_id as edition_id,
           cvi.cover_url
    from user_edition_issue ui
    join canonical_issue ci on ci.id = ui.canonical_issue_id
    join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id
    where cvi.cover_url is not null
    order by ui.user_edition_id, ci.id
)
"""

OWNED_SQL = f"""
with {OWNED_SIZES}
select 'edition' as kind,
       e.id as edition_id,
       v.display_title,
       v.subtitle,
       v.format,
       e.is_collection,
       s.shelf_issue_count as issue_count,
       coalesce(r.read_issues, 0) as read_issues,
       -- D37: the owner's jacket, else the book's first issue, else nothing.
       coalesce(uc.cover_url, c.cover_url),
       true as owned,
       v.kind as derived_kind
from user_edition_owned o
join canonical_edition e on e.id = o.canonical_edition_id
join sizes s on s.edition_id = e.id
join v_edition v on v.edition_id = e.id
left join derived_reads r on r.edition_id = e.id
left join derived_cover c on c.edition_id = e.id
left join edition_cover uc on uc.canonical_edition_id = e.id
-- D79: a forked book is listed once, as its fork. The derived row steps aside
-- while the copy exists and comes back if the copy is deleted.
where not exists (
    select 1 from user_edition f where f.forked_from_edition_id = e.id
)
union all
select 'custom',
       u.id,
       -- D79: a kind the name already says is not printed twice, so a fork reads
       -- as the book it copies ("The 52 Omnibus", not "The 52 Omnibus (omnibus)").
       case when nullif(btrim(coalesce(u.format, '')), '') is not null
                 and strpos(lower(u.name), lower(btrim(u.format))) = 0
            then u.name || ' (' || btrim(u.format) || ')'
            else u.name end,
       null,
       u.format,
       false,
       coalesce(s.issue_count, 0),
       coalesce(s.read_issues, 0),
       -- D79: the jacket the fork copied, before the first-issue fallback.
       coalesce(u.cover_url, c.cover_url),
       u.owned,
       null as derived_kind
from user_edition u
left join custom_sizes s on s.edition_id = u.id
left join custom_cover c on c.edition_id = u.id
"""
ORDERED_OWNED_SQL = f"select * from ({OWNED_SQL}) rows order by lower(display_title), kind, edition_id"

OWNED_TOTALS_SQL = f"""
with {OWNED_SIZES},
collections as (
    select count(*) as shelf_total
    from canonical_edition e
    join sizes s on s.edition_id = e.id
    where e.is_collection and s.shelf_issue_count > 0
),
owned as (
    select count(*) as owned_total from user_edition_owned
)
select owned.owned_total, collections.shelf_total, (
    select count(*) from user_edition
)
from owned, collections
"""

# D135: "you already have this one" for a book's contents rows. The alias is `book`
# rather than another `ei`-style name because the custom variant below is built by
# replacing `from edition_issue ei` and `where ei.canonical_edition_id = %s`, and a
# subquery starting `from edition_issue ei2` would be rewritten by that replace too.
CONTENTS_OWNED_ELSEWHERE_DERIVED = """exists (
           select 1
           from edition_issue book
           join user_edition_owned owned_book
             on owned_book.canonical_edition_id = book.canonical_edition_id
           where book.canonical_issue_id = ci.id
             and book.canonical_edition_id <> %s
       )"""

# A custom book's contents are its own rows, so "another book" is another *custom*
# book there — and an issue that also sits in an owned derived edition counts, which
# is the case the owner hit: a list issue that is printed in a book they own.
CONTENTS_OWNED_ELSEWHERE_CUSTOM = """(
           exists (
               select 1
               from user_edition_issue book
               join user_edition owned_book on owned_book.id = book.user_edition_id
               where book.canonical_issue_id = ci.id
                 and book.user_edition_id <> %s
                 and owned_book.owned
           )
           or exists (
               select 1
               from edition_issue printed
               join user_edition_owned owned_printed
                 on owned_printed.canonical_edition_id = printed.canonical_edition_id
               where printed.canonical_issue_id = ci.id
           )
       )"""


# One book's contents, in reading order, grouped by the volume each issue came
# from. Both id spaces produce the same rows: the two id spaces are a fact about
# the table, not about the page.
CONTENTS_DERIVED_SQL = f"""
select ci.id,
       coalesce(nullif(cs.name, ''), nullif(cv.name, ''), 'Unknown series') as volume_name,
       coalesce(gi.number, '') as issue_number,
       coalesce(nullif(cvi.store_date, ''), nullif(gi.key_date, '')) as issue_date,
       (r.canonical_issue_id is not null) as read,
       cvi.cover_url,
       -- D19: the volume the group's label opens.
       cs.cv_volume_id,
       -- D135: the same issue is in another book the owner has marked Owned.
       {CONTENTS_OWNED_ELSEWHERE_DERIVED} as owned_elsewhere,
       -- D206: the issue's ComicVine id, and whether its CV page is not stored yet
       -- (`fetched_at` is the fetch queue's own marker; the left join's null — no
       -- `cv.issue` row at all — counts as unfetched).
       ci.cv_issue_id,
       (cvi.fetched_at is null) as needs_fetch
from edition_issue ei
join canonical_issue ci on ci.id = ei.canonical_issue_id
left join canonical_series cs on cs.id = ci.canonical_series_id
left join cv.volume cv on cv.cv_volume_id = cs.cv_volume_id
left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
left join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id
left join user_issue_read r on r.canonical_issue_id = ci.id
where ei.canonical_edition_id = %s
"""

CONTENTS_CUSTOM_SQL = (
    CONTENTS_DERIVED_SQL.replace(
        "from edition_issue ei", "from user_edition_issue ei"
    )
    .replace(
        "where ei.canonical_edition_id = %s",
        "where ei.user_edition_id = %s",
    )
    .replace(CONTENTS_OWNED_ELSEWHERE_DERIVED, CONTENTS_OWNED_ELSEWHERE_CUSTOM)
)

HISTORY_ROWS_SQL = """
-- The grouping is `v_read_group`'s answer, not a rule written again here: the
-- view holds the whole rule (explicit override, then the owned edition with the
-- most of that month's reads, then the volume) and this query only joins the
-- names a History row needs. Migration 0019 (C2).
--
-- D13: no crosswalk join. A read mark belongs to a canonical issue, and an issue
-- ComicVine knows but GCD does not (a release newer than the dump) has no
-- crosswalk row at all, because `issue_crosswalk.gcd_issue_id` cannot be null.
-- Inner-joining the crosswalk therefore dropped those reads out of the very page
-- that exists to list them; the GCD fields below are coalesced with ComicVine's
-- so the row still has a number and a cover.
--
-- D24: a read can also have no series at all — an issue imported from a library
-- file, from a volume the owner does not collect. Migration 0028 gives such a read
-- its own group keyed by that ComicVine volume, and the name comes from the same
-- volume, so the row reads the real series name instead of "Unknown series".
select date_trunc('month', r.read_at)::date as month,
       r.canonical_issue_id,
       r.read_at,
       ci.canonical_series_id,
       coalesce(
           nullif(cs.name, ''),
           nullif(cv.name, ''),
           'Unknown series'
       ) as series_name,
       coalesce(gi.number, cvi.issue_number, '') as issue_number,
       g.group_kind,
       g.group_id,
       v.display_title,
       v.subtitle,
       u.name as custom_name,
       u.format as custom_format,
       -- D37's chain, group-flavoured: a book group's row wears the book's own
       -- jacket when the owner set one (`edition_cover` / `user_edition.cover_url`),
       -- else the cover of the group's first issue in reading order. A volume
       -- group has no book, so it keeps the issue's cover.
       case
           when g.group_kind = 'edition' then coalesce(uc.cover_url, cvi.cover_url)
           when g.group_kind = 'custom' then coalesce(u.cover_url, cvi.cover_url)
           else cvi.cover_url
       end as cover_url,
       -- D23: whether the book this read is grouped under is one the owner has
       -- marked Owned. The row says "Owned" or "Read via" from this one flag, so
       -- the page never has to guess why a read sits under a book.
       (
           exists (select 1 from user_edition_owned o
                   where g.group_kind = 'edition' and o.canonical_edition_id = g.group_id)
           or coalesce(u.owned, false)
       ) as group_owned,
       -- D39: the page this group's row opens. A volume group is keyed by its
       -- canonical series but `#/volumes/<id>` is addressed by the ComicVine
       -- volume, so the row carries that id as well. D24's unlisted volume is keyed
       -- by the volume itself — its group id is that volume's, negated — so the same
       -- route answers it too: the page is addressed by the ComicVine id, which a
       -- volume with no catalogue row still has (D71, correcting D39). A book group
       -- opens `?ed=` instead and carries no volume.
       case
           when g.group_kind = 'volume' and g.group_id > 0 then cs.cv_volume_id
           when g.group_kind = 'volume' and g.group_id < 0 then -g.group_id
       end as group_cv_volume_id,
       -- D188: the same volume, per issue. A book group's body is one block per
       -- series, and each block's label links to that series' volume page, so the
       -- row has to carry the volume its own issue belongs to — not the group's,
       -- which a book does not have. The coalesce is the one the `cv` join above
       -- already uses: the series' volume, or the issue's own when nobody knows the
       -- series (D24's unlisted volume).
       coalesce(cs.cv_volume_id, cvi.cv_volume_id) as series_cv_volume_id
from user_issue_read r
join v_read_group g on g.canonical_issue_id = r.canonical_issue_id
join canonical_issue ci on ci.id = r.canonical_issue_id
left join canonical_series cs on cs.id = ci.canonical_series_id
left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
left join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id
-- The series' volume, or — when there is no series — the issue's own volume.
left join cv.volume cv
    on cv.cv_volume_id = coalesce(cs.cv_volume_id, cvi.cv_volume_id)
left join v_edition v on g.group_kind = 'edition' and v.edition_id = g.group_id
left join user_edition u on g.group_kind = 'custom' and u.id = g.group_id
left join edition_cover uc on g.group_kind = 'edition' and uc.canonical_edition_id = g.group_id
"""

HISTORY_SQL = (
    HISTORY_ROWS_SQL
    + "where r.read_at >= %s and r.read_at < %s "
    "order by r.read_at, series_name, issue_number, r.canonical_issue_id"
)

# Every month at once, newest first: D2's page is five accordions and a header
# that counts them, which one month at a time cannot answer.
HISTORY_MONTHS_SQL = (
    HISTORY_ROWS_SQL
    + "order by month desc, series_name, issue_number, r.canonical_issue_id"
)

MONTH_PATTERN = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")

#: D23: a History group's key, the same string the page uses — `volume-42`,
#: `edition-7`, `custom-3`. Parsed here so a client cannot name a group the view
#: would never produce.
#:
#: D24: a volume id may be negative. That is what `v_read_group` answers for a read
#: whose series nobody knows: minus its ComicVine volume, so each unlisted volume is
#: its own row and can never collide with a canonical series id.
GROUP_PATTERN = re.compile(r"^(volume|edition|custom)-(-?\d+)$")

#: D23: the books that hold any of one group's reads in one month, with how many
#: each holds. `edition_issue` and `user_edition_issue` are the two id spaces of
#: "this book contains this issue", which is the only reason a read can be
#: credited to a book at all.
READ_VIA_CANDIDATES_SQL = """
with grp as (
    select r.canonical_issue_id
    from user_issue_read r
    join v_read_group g on g.canonical_issue_id = r.canonical_issue_id
    where r.read_at >= %s and r.read_at < %s
      and g.group_kind = %s and g.group_id = %s
),
holds as (
    select 'edition'::text as kind,
           ei.canonical_edition_id as book_id,
           ei.canonical_issue_id
    from edition_issue ei
    join grp on grp.canonical_issue_id = ei.canonical_issue_id
    union all
    select 'custom', ui.user_edition_id, ui.canonical_issue_id
    from user_edition_issue ui
    join grp on grp.canonical_issue_id = ui.canonical_issue_id
)
select h.kind,
       h.book_id,
       count(*) as issues,
       coalesce(case when h.kind = 'edition' then v.display_title end,
                u.name,
                'Untitled book') as title,
       coalesce(u.format, '') as custom_format,
       (
           exists (select 1 from user_edition_owned o
                   where h.kind = 'edition' and o.canonical_edition_id = h.book_id)
           or coalesce(u.owned, false)
       ) as owned
from holds h
left join v_edition v on h.kind = 'edition' and v.edition_id = h.book_id
left join user_edition u on h.kind = 'custom' and u.id = h.book_id
group by h.kind, h.book_id, v.display_title, u.name, u.format, u.owned
order by owned desc, count(*) desc, title
"""

#: D23: how many reads the month's group holds. The write reports moved/kept
#: against this, so a book that holds three of ten says so instead of pretending.
GROUP_SIZE_SQL = """
select count(*)
from user_issue_read r
join v_read_group g on g.canonical_issue_id = r.canonical_issue_id
where r.read_at >= %s and r.read_at < %s
  and g.group_kind = %s and g.group_id = %s
"""

#: D23: how many of the group's reads the named book actually holds. This is the
#: most a read-via write can move, and it keeps the invariant the per-issue route
#: already enforces: an override only ever points at a book containing the issue.
BOOK_HOLDS_SQL = {
    "edition": """
        select count(distinct r.canonical_issue_id)
        from user_issue_read r
        join v_read_group g on g.canonical_issue_id = r.canonical_issue_id
        join edition_issue ei on ei.canonical_issue_id = r.canonical_issue_id
        where r.read_at >= %s and r.read_at < %s
          and g.group_kind = %s and g.group_id = %s
          and ei.canonical_edition_id = %s
    """,
    "custom": """
        select count(distinct r.canonical_issue_id)
        from user_issue_read r
        join v_read_group g on g.canonical_issue_id = r.canonical_issue_id
        join user_edition_issue ui on ui.canonical_issue_id = r.canonical_issue_id
        where r.read_at >= %s and r.read_at < %s
          and g.group_kind = %s and g.group_id = %s
          and ui.user_edition_id = %s
    """,
}

#: D23: the write. Scoped to the month's group, so "set this on the group" cannot
#: reach a read the reader was not looking at.
READ_VIA_SET_SQL = {
    "edition": """
        update user_issue_read r
        set read_via_edition_id = %s, read_via_kind = 'edition'
        from v_read_group g
        where g.canonical_issue_id = r.canonical_issue_id
          and r.read_at >= %s and r.read_at < %s
          and g.group_kind = %s and g.group_id = %s
          and exists (select 1 from edition_issue ei
                      where ei.canonical_issue_id = r.canonical_issue_id
                        and ei.canonical_edition_id = %s)
    """,
    "custom": """
        update user_issue_read r
        set read_via_edition_id = %s, read_via_kind = 'custom'
        from v_read_group g
        where g.canonical_issue_id = r.canonical_issue_id
          and r.read_at >= %s and r.read_at < %s
          and g.group_kind = %s and g.group_id = %s
          and exists (select 1 from user_edition_issue ui
                      where ui.canonical_issue_id = r.canonical_issue_id
                        and ui.user_edition_id = %s)
    """,
}

#: Clearing is the whole group: every read in it goes back to the rule.
READ_VIA_CLEAR_SQL = """
update user_issue_read r
set read_via_edition_id = null, read_via_kind = 'edition'
from v_read_group g
where g.canonical_issue_id = r.canonical_issue_id
  and r.read_at >= %s and r.read_at < %s
  and g.group_kind = %s and g.group_id = %s
"""


class EditionItem(BaseModel):
    canonical_edition_id: int
    name: str
    number: str | None
    year: int | None
    page_count: float | None
    is_collection: bool
    owned: bool
    shelf_issue_count: int
    # C2. `display_title` is unique across the table and is what a page prints;
    # `name`/`number` stay on the wire because a search and a test both want the
    # GCD name a title was built from.
    display_title: str
    subtitle: str
    # D8. Every issue the book contains, shelf or not: Browse prints both this
    # and the shelf count, because a book you own most of is a different fact
    # from a book the shelf holds all of.
    issue_count: int
    #: D21: the kind as a badge prints it ("Omnibus", "Trade", "Hardcover"). Derived
    #: in SQL and printed by `kind_label`, so Browse and the Owned panel agree.
    kind_label: str
    #: D37: the owner's jacket, else the book's first issue's cover, else `null` —
    #: the row draws a monogram for the last case.
    cover_url: str | None = None


class EditionsPage(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[EditionItem]


class OwnedState(BaseModel):
    canonical_edition_id: int
    owned: bool


class OwnedEdition(BaseModel):
    """One row of D8's Owned panel: a derived book, or a custom one."""

    kind: str
    edition_id: int
    display_title: str
    subtitle: str | None
    # A word, never a code: "Trade", "Hardcover", "Collection", "Custom".
    kind_label: str
    issue_count: int
    read_issues: int
    cover: str | None
    owned: bool


class OwnedEditions(BaseModel):
    """The Owned tab, plus the two numbers the page header states."""

    owned_total: int
    shelf_total: int
    custom_total: int
    items: list[OwnedEdition]


class EditionContentIssue(BaseModel):
    canonical_issue_id: int
    number: str
    issue_date: str | None
    read: bool
    cover: str | None
    #: D135: this issue is already in another book the owner has marked Owned, so the
    #: row says "Owned" and the owner can tell before buying this one that the issue
    #: is not new to them.
    owned_elsewhere: bool = False
    #: D206: the issue's ComicVine id, and whether its CV page is not stored yet —
    #: `cv.issue.fetched_at` is null, which for a left-joined row also means no
    #: `cv.issue` row exists at all.
    cv_issue_id: int | None = None
    needs_fetch: bool = False


class EditionContentGroup(BaseModel):
    """One volume's issues inside one book, in reading order."""

    volume_name: str
    #: D19: the catalogue volume this label opens, or `null` when the book reprints
    #: issues from a series with no volume page.
    cv_volume_id: int | None = None
    issues: list[EditionContentIssue]


class EditionContents(BaseModel):
    kind: str
    edition_id: int
    display_title: str
    subtitle: str | None
    kind_label: str
    #: D21: the word behind the label (`omnibus`, `hardcover`), so the picker can mark
    #: the one in force without comparing printed labels. `None` for a custom book.
    kind_word: str | None = None
    #: D21: the owner's word for this book, or `null` while it follows its own data
    #: (the derivation in migration 0024). The pane needs it to know whether
    #: "follow the book again" is an offer or a no-op.
    kind_override: str | None = None
    owned: bool
    issue_count: int
    read_issues: int
    #: D37: the cover the pane header draws, by the same chain as the rows.
    cover_url: str | None = None
    #: D206: how many of the book's issues have no stored CV page yet.
    missing_cv: int = 0
    groups: list[EditionContentGroup]


class EditionKindState(BaseModel):
    """One book's kind, as the table states it right now (D21)."""

    canonical_edition_id: int
    #: The kind in force: the override when there is one, else the derivation.
    kind: str
    kind_label: str
    #: The owner's word, or `null` while the book follows its own data.
    kind_override: str | None


class EditionKindWords(BaseModel):
    """The kind words this library already uses, for a form's suggestions."""

    kinds: list[str]


class EditionKindWrite(BaseModel):
    """The whole field: a word sets the kind, `null` hands the book back to its data."""

    kind: str | None = None


class HistoryIssue(BaseModel):
    canonical_issue_id: int
    series_name: str
    issue_number: str
    read_at: date
    #: D188: the ComicVine volume this issue's series is addressed by, so a book
    #: group's series block links to the volume page instead of printing a name that
    #: looks like every other label. Null only for a series nobody has a volume for.
    cv_volume_id: int | None = None


class HistoryGroup(BaseModel):
    kind: str
    id: int
    label: str
    issue_count: int
    # A custom edition (M24) is a different id space from `canonical_edition`, so
    # a group says which one it means rather than leaving the reader to guess.
    custom: bool = False
    # D23: for a book group, whether that book is one the owner marked Owned. A
    # read grouped under an owned book reads `Owned`; a read grouped under any other
    # book got there through `read_via`, and the row says `Read via`. Volume groups
    # are neither, so this is `null`.
    owned: bool | None = None
    # C2: an edition group carries the same name and mono line the edition has
    # everywhere else, so History and Editions cannot disagree about what a book
    # is called. A volume group has neither, and D2 prints the series name.
    display_title: str | None = None
    subtitle: str | None = None
    # D2's rows want a thumbnail. A book group wears the book's own jacket when the
    # owner set one (D37's chain, applied per group in the query), else the cover of
    # the group's first issue in reading order. A volume group is the issue's cover.
    cover: str | None = None
    # D39: the volume page this group's row opens, as the id the route carries.
    # `#/volumes/<id>` is addressed by the ComicVine volume (D19's `volumeHref`),
    # while a volume group is keyed by its canonical series, so the row needs both.
    # A book group needs none of this: it opens `#/editions?ed=<id>`. Null when
    # there is no page to open — D24's unlisted volume, or a series with no volume.
    cv_volume_id: int | None = None
    issues: list[HistoryIssue]


class HistoryMonth(BaseModel):
    """One month of the reading history, as D2's accordion needs it."""

    month: str
    issue_count: int
    group_count: int
    groups: list[HistoryGroup]


class HistoryMonthsResponse(BaseModel):
    """Every month the owner has read in, newest first, with the totals."""

    total_issues: int
    month_count: int
    months: list[HistoryMonth]


class HistoryResponse(BaseModel):
    month: str
    groups: list[HistoryGroup]


class ReadViaCandidate(BaseModel):
    """One book a group's reads could be credited to (D23).

    Owned books come first, then unowned ones, because the owner's two questions are
    "is this a book I own" and "is this a book I read through" — and a book may
    answer only the second (a library copy of an omnibus still holds the reads).
    """

    kind: str
    id: int
    #: The name the Books page prints, so the picker and the pane cannot disagree.
    title: str
    owned: bool
    #: How many of this group's reads the book actually holds. A book that holds
    #: three of ten moves three; the rest stay where they were.
    issues: int


class ReadViaOptions(BaseModel):
    group: str
    candidates: list[ReadViaCandidate]


class ReadViaWrite(BaseModel):
    """Set (or clear) the book a whole History group's reads went through."""

    month: str
    #: The group's own key: `volume-42`, `edition-7`, `custom-3`.
    group: str
    #: `edition:7469` / `custom:3`, or null to hand the reads back to the rule.
    book: str | None = None


class ReadViaResult(BaseModel):
    month: str
    group: str
    book: str | None
    #: Reads the write moved, and reads left where they were because the book does
    #: not hold them. Clearing always moves every read in the group.
    moved: int
    kept: int


def month_bounds(value: str) -> tuple[date, date]:
    """Turn `YYYY-MM` into [first day, first day of next month). Raises ValueError."""
    match = MONTH_PATTERN.match(value.strip())
    if not match:
        raise ValueError("month must be YYYY-MM")
    year, month = int(match.group(1)), int(match.group(2))
    start = date(year, month, 1)
    end = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return start, end


def load_editions(
    conn: psycopg.Connection,
    page: int,
    page_size: int,
    q: str = "",
    collection: str = "all",
    edition_id: int | None = None,
) -> EditionsPage:
    query = q.strip()
    offset = (page - 1) * page_size
    with conn.cursor() as cur:
        cur.execute(
            EDITIONS_TOTAL_SQL,
            (query, query, collection, collection, collection, edition_id, edition_id),
        )
        total = cur.fetchone()[0]
        cur.execute(
            EDITIONS_SQL,
            (
                query,
                query,
                collection,
                collection,
                collection,
                edition_id,
                edition_id,
                page_size,
                offset,
            ),
        )
        items = [
            EditionItem(
                canonical_edition_id=row[0],
                name=row[1],
                number=row[2],
                year=row[3],
                page_count=float(row[4]) if row[4] is not None else None,
                is_collection=row[5],
                owned=row[6],
                shelf_issue_count=row[7],
                display_title=row[8],
                subtitle=row[9],
                issue_count=row[10],
                kind_label=kind_label(row[11], row[12], row[5]),
                cover_url=row[13],
            )
            for row in cur.fetchall()
        ]
    return EditionsPage(total=total, page=page, page_size=page_size, items=items)


#: The eight words a kind usually is (migration 0024's derivation), in the order a
#: picker offers them (D21). D38 made the table accept any word of 1-40 characters,
#: so this is the suggestion base — the eight come first and in this order, and every
#: other word the library uses follows alphabetically. See `kind_words`.
KIND_WORDS = (
    "single",
    "trade",
    "omnibus",
    "compendium",
    "hardcover",
    "paperback",
    "squarebound",
    "stapled",
)

#: The three words a collection can carry after D12 (migration 0024).
KIND_LABELS = {"omnibus": "Omnibus", "compendium": "Compendium", "trade": "Trade"}

#: A single issue is still labelled by how it was bound: GCD knows the binding for
#: 7,747 of the 8,587 editions, and for one issue that word is the useful one.
BINDING_LABELS = (
    ("trade paperback", "Trade"),
    ("hardcover", "Hardcover"),
    ("paperback", "Paperback"),
    ("squarebound", "Squarebound"),
    ("stapled", "Stapled"),
)

#: An override may name a binding outright, which is how a book that is a collection
#: by content stays labelled Hardcover.
BINDING_KINDS = {"hardcover", "paperback", "squarebound", "stapled"}


def binding_label(fmt: str | None) -> str | None:
    """`hardcover` from GCD's binding string, or None when it says nothing we know."""
    words = (fmt or "").strip().lower()
    for needle, label in BINDING_LABELS:
        if needle in words:
            return label
    return None


def kind_label(
    kind: str | None,
    fmt: str | None = None,
    is_collection: bool | None = None,
    custom: bool = False,
) -> str:
    """What kind of book this is, in one word a reader already knows.

    ComicLib printed TRADE / OMNIBUS / CUSTOM because it had three buckets. D12
    derives the kind from the book itself (migration 0024): a title that says
    omnibus, then size, then the binding only for a single issue. The word arrives
    in `kind`, already decided by SQL, so this function prints rather than decides —
    which is why an override in `edition_kind_override` needs no change here.

    It is a label on the row, never a filter and never an id.
    """
    if custom:
        return "Custom"
    word = (kind or "").strip().lower()
    if word in KIND_LABELS:
        return KIND_LABELS[word]
    if word in BINDING_KINDS:
        return word.capitalize()
    # D38: a word the eight do not know is still a word the owner meant, so it is
    # printed rather than swallowed by the binding fallback below.
    if word and word not in KIND_WORDS:
        return word_label(word)
    return binding_label(fmt) or ("Collection" if is_collection else "Single issue")


def word_label(word: str) -> str:
    """A kind word nobody enumerated, printed as a name: `compact` -> `Compact`.

    D38 stores the word lowercased and trimmed (the column's own CHECK), so the badge
    has to put the capital back. Each word is capitalised rather than only the first,
    which is the difference between "Compact Comics" and "Compact comics".
    """
    return " ".join(part[:1].upper() + part[1:] for part in word.split())


#: One book's kind as the tables state it: `v.kind` already folds in the override,
#: and `o.kind` says whether there is one.
KIND_STATE_SQL = """
select e.id, v.kind, v.format, e.is_collection, o.kind
from canonical_edition e
join v_edition v on v.edition_id = e.id
left join edition_kind_override o on o.canonical_edition_id = e.id
where e.id = %s
"""


def _kind_state(row: tuple) -> EditionKindState:
    return EditionKindState(
        canonical_edition_id=row[0],
        kind=row[1],
        kind_label=kind_label(row[1], row[2], row[3]),
        kind_override=row[4],
    )


#: The longest kind word the column holds (migration 0030's CHECK). The route's only
#: 422, now that the eight are a suggestion and not a gate.
KIND_MAX_LENGTH = 40


def clean_kind(value: str | None) -> str | None:
    """The word, trimmed and lowercased; blank or `None` means "no override".

    D38: any word is a kind word. The owner's case is "Compact", which none of the
    eight derived words name, and a pen that only writes eight words is a menu. The
    column still wants a word rather than a sentence, so a word longer than
    `KIND_MAX_LENGTH` is refused here — with a sentence — instead of becoming a
    constraint violation the page has to guess at.
    """
    text = (value or "").strip().lower()
    if not text:
        return None
    if len(text) > KIND_MAX_LENGTH:
        raise ValueError(
            f"{value!r} is {len(text)} characters; a kind is at most"
            f" {KIND_MAX_LENGTH}"
        )
    return text


def load_edition_kind(
    conn: psycopg.Connection, edition_id: int
) -> EditionKindState | None:
    """One book's kind, or `None` when no such book exists."""
    with conn.cursor() as cur:
        cur.execute(KIND_STATE_SQL, (edition_id,))
        row = cur.fetchone()
    return None if row is None else _kind_state(row)


def store_edition_kind(
    conn: psycopg.Connection, edition_id: int, kind: str | None
) -> EditionKindState:
    """Write or delete the one row the derivation defers to (D21).

    `None` deletes it, which is not a different state from "no row": the book goes
    back to what its own title, size and binding say. Nothing is cached — `v_edition`
    reads the table, so the next read of any page already shows the new word.
    """
    with conn.cursor() as cur:
        if kind is None:
            cur.execute(
                "delete from edition_kind_override where canonical_edition_id = %s",
                (edition_id,),
            )
        else:
            cur.execute(
                "insert into edition_kind_override (canonical_edition_id, kind)"
                " values (%s, %s)"
                " on conflict (canonical_edition_id) do update set"
                " kind = excluded.kind, updated_at = now()",
                (edition_id, kind),
            )
    state = load_edition_kind(conn, edition_id)
    assert state is not None, "the book was required to exist before the write"
    return state


def kind_words(conn: psycopg.Connection) -> list[str]:
    """The kinds this library actually uses: the eight first, then the owner's words.

    Three sources are one answer here: the derivation's words (`v_edition.kind`), the
    owner's overrides, and the word a custom book was typed with (`user_edition.format`).
    A form that suggests them cannot invent a fourth spelling of "hardcover".

    D38: a word outside the eight is not dropped any more, it is appended — the eight
    in the vocabulary's order, then everything else alphabetically, so a word the owner
    writes once ("compact") is offered by every form from then on.
    """
    with conn.cursor() as cur:
        cur.execute(
            "select kind from v_edition"
            " union select kind from edition_kind_override"
            " union select btrim(lower(format)) from user_edition"
            " where btrim(coalesce(format, '')) <> ''"
        )
        present = {row[0] for row in cur.fetchall() if row[0]}
    known = [word for word in KIND_WORDS if word in present]
    return known + sorted(present - set(KIND_WORDS))


def load_owned_editions(conn: psycopg.Connection) -> OwnedEditions:
    """The Owned tab in one read: the rows, and the header's two numbers.

    A custom edition is listed whether or not it is owned, because the Owned tab
    is the only place it can be found: Browse is the derived catalogue, so a
    book the owner typed in and then un-owned would otherwise vanish. Its own
    Own toggle still decides whether History groups under it.
    """
    with conn.cursor() as cur:
        cur.execute(OWNED_TOTALS_SQL)
        owned_total, shelf_total, custom_total = cur.fetchone()
        cur.execute(ORDERED_OWNED_SQL)
        items = [
            OwnedEdition(
                kind=row[0],
                edition_id=row[1],
                display_title=row[2],
                subtitle=row[3],
                kind_label=kind_label(
                    row[10], row[4], row[5], custom=row[0] == "custom"
                ),
                issue_count=row[6],
                read_issues=row[7],
                cover=row[8],
                owned=row[9],
            )
            for row in cur.fetchall()
        ]
    return OwnedEditions(
        owned_total=owned_total,
        shelf_total=shelf_total,
        custom_total=custom_total,
        items=items,
    )


#: D168: how many books step 1's Editions group may carry. The shelf touches 9,954
#: editions, so the group is the biggest few rather than a catalogue: a search by name is
#: what finds the arc, and the row that says "8 volumes" is what tells the reader it spans
#: them. Twenty is D157's number for the catalogue group, kept for the same reason.
EDITIONS_LIMIT = 20

#: D168: the shelf's books, as the add flow's third group draws them — the book's own
#: name and kind, how many issues it reprints across how many volumes, and how many of
#: those this list already holds.
#:
#: "Shelf" is the same filter Browse uses (`shelf_issue_count > 0`): a book that reprints
#: nothing the shelf holds is not addable from here, because there is nothing in it the
#: page has ever drawn. `issue_count` is every issue the book contains, not the shelf
#: subset — the route appends all of them, so the number a row prints is the number the
#: button acts on.
EDITION_CANDIDATE_SQL = f"""
with shelf as (
    select ei.canonical_edition_id as edition_id,
           count(*) as issue_count,
           count(distinct ci.canonical_series_id) as volume_count,
           count(*) filter (
               where exists (
                   select 1 from issue_crosswalk ic
                   where ic.cv_issue_id = ci.cv_issue_id and ic.orphaned_at is null
               )
           ) as shelf_issue_count
    from edition_issue ei
    join canonical_issue ci on ci.id = ei.canonical_issue_id
    group by ei.canonical_edition_id
),
held as (
    select ei.canonical_edition_id as edition_id, count(*) as in_list
    from edition_issue ei
    join user_reading_list_issue li
      on li.canonical_issue_id = ei.canonical_issue_id
     and li.list_id = %s
    group by ei.canonical_edition_id
),
first_cover as (
    select distinct on (ei.canonical_edition_id)
           ei.canonical_edition_id as edition_id,
           i.cover_url
    from edition_issue ei
    join canonical_issue ci on ci.id = ei.canonical_issue_id
    join cv.issue i on i.cv_issue_id = ci.cv_issue_id
    where i.cover_url is not null
    order by ei.canonical_edition_id, {FIRST_ISSUE_ORDER}
)
select e.id,
       v.display_title,
       v.subtitle,
       v.format,
       e.is_collection,
       v.kind,
       s.issue_count,
       s.volume_count,
       coalesce(h.in_list, 0),
       coalesce(uc.cover_url, c.cover_url)
from shelf s
join canonical_edition e on e.id = s.edition_id
join v_edition v on v.edition_id = e.id
left join held h on h.edition_id = e.id
left join edition_cover uc on uc.canonical_edition_id = e.id
left join first_cover c on c.edition_id = e.id
where s.shelf_issue_count > 0
  and (%s = '' or v.display_title ilike '%%' || %s || '%%'
       or e.name ilike '%%' || %s || '%%')
order by s.shelf_issue_count desc, lower(v.display_title), e.id
limit %s
"""


class ListEditionCandidate(BaseModel):
    """D168: one book the shelf holds part of, as step 1's Editions group draws it.

    An edition is the only thing that answers the owner's arc: "Superman: Up, Up and
    Away" runs through Action Comics *and* Superman, so no volume row is the answer and
    adding it issue by issue is what he was complaining about. `volume_count` is what
    says the row spans volumes; `issue_count` is how many the Add button would append and
    `in_list` how many of those this list already holds — the same two facts a volume row
    carries, so the badge reads the same sentence.

    The id is `canonical_edition`'s, which is what `/lists/{id}/editions/{eid}/all`
    addresses. A custom book (`user_edition`) is a different id space and has no page on
    the derived shelf Browse draws, so it is not offered here.
    """

    edition_id: int
    name: str
    subtitle: str | None
    kind_label: str
    issue_count: int
    volume_count: int
    in_list: int
    cover_url: str | None = None


def load_edition_candidates(
    conn: psycopg.Connection,
    list_id: int,
    query: str = "",
    limit: int = EDITIONS_LIMIT,
) -> list[ListEditionCandidate]:
    """D168: step 1's Editions group — the shelf's books, biggest first.

    The name is the printed `display_title`, searched with the GCD name as well, because
    a reader searches for what the page shows and the page shows the title. No ComicVine
    call of any kind is made here: an edition is local data, crosswalked or not.
    """
    term = query.strip()
    with conn.cursor() as cur:
        cur.execute(EDITION_CANDIDATE_SQL, (list_id, term, term, term, limit))
        return [
            ListEditionCandidate(
                edition_id=row[0],
                name=row[1],
                subtitle=row[2],
                kind_label=kind_label(row[5], row[3], row[4]),
                issue_count=row[6],
                volume_count=row[7],
                in_list=row[8],
                cover_url=row[9],
            )
            for row in cur.fetchall()
        ]


def _contents_groups(rows: list[tuple]) -> list[EditionContentGroup]:
    """Fold issue rows into per-volume groups, each in reading order.

    Grouped by the volume's id where it has one, so two series that share a name
    (GCD has several "Unknown series") stay two groups rather than merging.
    """
    grouped: dict[tuple[int | None, str], list[EditionContentIssue]] = {}
    for row in rows:
        grouped.setdefault((row[6], row[1]), []).append(
            EditionContentIssue(
                canonical_issue_id=row[0],
                number=row[2],
                issue_date=row[3],
                read=row[4],
                cover=row[5],
                owned_elsewhere=bool(row[7]),
                cv_issue_id=int(row[8]) if row[8] is not None else None,
                needs_fetch=bool(row[9]),
            )
        )
    groups = [
        EditionContentGroup(
            volume_name=name,
            cv_volume_id=cv_volume_id,
            issues=sorted(issues, key=lambda issue: (number_order(issue.number), issue.number)),
        )
        for (cv_volume_id, name), issues in grouped.items()
    ]
    groups.sort(key=lambda group: (number_order(group.issues[0].number), group.volume_name.lower()))
    return groups


def load_edition_contents(
    conn: psycopg.Connection,
    edition_id: int,
    custom: bool = False,
) -> EditionContents | None:
    """One book's issues, grouped by volume. `None` means no such book.

    Both id spaces answer the same shape: D8's detail pane draws one list of
    rows whatever kind of book it is looking at.
    """
    with conn.cursor() as cur:
        if custom:
            cur.execute(
                "select u.name, u.format, u.owned, "
                "(select count(*) from user_edition_issue ui "
                " where ui.user_edition_id = u.id), "
                # D79: the jacket a fork copied, before the first-issue fallback.
                "coalesce(u.cover_url, (select i.cover_url "
                "  from user_edition_issue ei "
                "  join canonical_issue ci on ci.id = ei.canonical_issue_id "
                "  join cv.issue i on i.cv_issue_id = ci.cv_issue_id "
                "  where ei.user_edition_id = u.id and i.cover_url is not null "
                f"  order by {FIRST_ISSUE_ORDER} limit 1)) "
                "from user_edition u where u.id = %s",
                (edition_id,),
            )
        else:
            cur.execute(
                "select v.display_title, v.subtitle, v.owned, v.format, "
                "e.is_collection, v.kind, o.kind, "
                # D37: the same chain the rows use, so the pane's cover cannot
                # disagree with the row that opened it.
                "coalesce(uc.cover_url, (select i.cover_url "
                "  from edition_issue ei "
                "  join canonical_issue ci on ci.id = ei.canonical_issue_id "
                "  join cv.issue i on i.cv_issue_id = ci.cv_issue_id "
                "  where ei.canonical_edition_id = e.id and i.cover_url is not null "
                f"  order by {FIRST_ISSUE_ORDER} limit 1)) "
                "from canonical_edition e join v_edition v on v.edition_id = e.id "
                "left join edition_kind_override o "
                "  on o.canonical_edition_id = e.id "
                "left join edition_cover uc on uc.canonical_edition_id = e.id "
                "where e.id = %s",
                (edition_id,),
            )
        row = cur.fetchone()
        if row is None:
            return None
        if custom:
            name, fmt, owned, _count, cover_url = row
            title = custom_label(name, fmt)
            subtitle = None
            label = kind_label(None, fmt, custom=True)
            # A custom book's word is its own `format` field, never an override.
            override = None
            word = None
        else:
            (
                title,
                subtitle,
                owned,
                fmt,
                is_collection,
                kind,
                override,
                cover_url,
            ) = row
            label = kind_label(kind, fmt, is_collection)
            word = kind
        cur.execute(
            CONTENTS_CUSTOM_SQL if custom else CONTENTS_DERIVED_SQL,
            (edition_id, edition_id),
        )
        rows = cur.fetchall()

    groups = _contents_groups(rows)
    return EditionContents(
        kind="custom" if custom else "edition",
        edition_id=edition_id,
        display_title=title,
        subtitle=subtitle,
        kind_label=label,
        kind_word=word,
        kind_override=override,
        owned=owned,
        issue_count=len(rows),
        read_issues=sum(1 for issue_row in rows if issue_row[4]),
        cover_url=cover_url,
        # D206: the count of unfetched CV pages across every group.
        missing_cv=sum(1 for group in groups for issue in group.issues if issue.needs_fetch),
        groups=groups,
    )


def edition_label(name: str, number: str | None) -> str:
    """`Batman: Knightfall #1`, and just the name when GCD has no number.

    `[nn]` is GCD's marker for "no number", not a number to print.
    """
    if not number or number == "[nn]":
        return name
    return f"{name} #{number}"


def custom_label(name: str, fmt: str | None) -> str:
    """`My 52 reading order (custom hardcover)`, and just the name with no format.

    D79: a kind the name already says is not printed twice. A fork copies a book's
    title *and* its kind word, so "The 52 Omnibus" would otherwise read "The 52
    Omnibus (omnibus)". The same rule lives in `OWNED_SQL`, so a book's title cannot
    differ between the panel and the pane.
    """
    word = (fmt or "").strip()
    if word and word.lower() not in name.lower():
        return f"{name} ({word})"
    return name


def number_order(number: str) -> tuple[int, float, str]:
    """Reading order for an issue number, not reading order by date.

    `1` before `2.5` before `10`, and anything GCD files as a string (`[nn]`,
    `616a`, an empty cell) after the countable ones, alphabetically. History's
    pills are the book's order, so the run `#1–#52` means something.
    """
    text = number.strip()
    try:
        return (0, float(text), "")
    except ValueError:
        return (1, 0.0, text)


def _group_rows(
    rows: list[tuple],
) -> dict[tuple[str, bool, int], HistoryGroup]:
    """Fold query rows into groups, keeping the first cover seen per group."""
    grouped: dict[tuple[str, bool, int], HistoryGroup] = {}
    for row in rows:
        (
            _month,
            issue_id,
            read_at,
            _series_id,
            series_name,
            issue_number,
            group_kind,
            group_id,
            display_title,
            subtitle,
            custom_name,
            custom_format,
            cover_url,
            group_owned,
            group_cv_volume_id,
            series_cv_volume_id,
        ) = row
        if group_kind == "custom":
            key = ("edition", True, group_id)
            label = custom_label(custom_name or "Custom edition", custom_format)
            title, sub = label, None
        elif group_kind == "edition":
            key = ("edition", False, group_id)
            # `v_edition.display_title` is unique, so the label is too: two books
            # never share a History row.
            title = display_title or f"Edition {group_id}"
            label = title
            sub = subtitle
        else:
            # D24: a volume group's id is the view's answer, which is the series when
            # there is one and the negative ComicVine volume when there is not — so a
            # month read from three unlisted volumes is three rows, not one bucket.
            key = ("volume", False, group_id)
            label = series_name
            title, sub = None, None
        group = grouped.get(key)
        if group is None:
            group = HistoryGroup(
                kind=key[0],
                id=key[2],
                label=label,
                issue_count=0,
                custom=key[1],
                owned=None if key[0] == "volume" else bool(group_owned),
                display_title=title,
                subtitle=sub,
                cv_volume_id=group_cv_volume_id,
                issues=[],
            )
            grouped[key] = group
        group.issues.append(
            HistoryIssue(
                canonical_issue_id=issue_id,
                series_name=series_name,
                issue_number=issue_number,
                read_at=read_at,
                cv_volume_id=series_cv_volume_id,
            )
        )
        if group.cover is None and cover_url:
            # The query already wears the book's own jacket on every row of a book
            # group when the owner set one; the first issue in the order the month
            # lists them is the face otherwise.
            group.cover = cover_url
    return grouped


def load_history(conn: psycopg.Connection, month: str) -> HistoryResponse:
    start, end = month_bounds(month)
    with conn.cursor() as cur:
        cur.execute(HISTORY_SQL, (start, end))
        rows = cur.fetchall()

    grouped = _group_rows(rows)
    groups = sorted(
        grouped.values(), key=lambda item: (item.label.lower(), item.custom, item.id)
    )
    for group in groups:
        group.issues.sort(
            key=lambda issue: (
                issue.read_at,
                issue.series_name.lower(),
                issue.issue_number,
            )
        )
        group.issue_count = len(group.issues)
    return HistoryResponse(month=month.strip(), groups=groups)


def load_history_months(conn: psycopg.Connection) -> HistoryMonthsResponse:
    """Every month, newest first, each with its groups and a month's totals.

    D2's page is the whole history at once: the header counts the months and the
    busiest month sizes the progress tracks, and neither is answerable a month at
    a time. Groups are ordered by issue count descending, then by name, because a
    month exists to be looked through, not alphabetised; issues are ordered by
    number, because a pill run is the book's order and not the calendar's.
    """
    with conn.cursor() as cur:
        cur.execute(HISTORY_MONTHS_SQL)
        rows = cur.fetchall()

    by_month: dict[str, list[tuple]] = {}
    for row in rows:
        by_month.setdefault(row[0].strftime("%Y-%m"), []).append(row)

    months: list[HistoryMonth] = []
    for month in sorted(by_month, reverse=True):
        groups = list(_group_rows(by_month[month]).values())
        for group in groups:
            group.issues.sort(
                key=lambda issue: (
                    number_order(issue.issue_number),
                    issue.series_name.lower(),
                )
            )
            group.issue_count = len(group.issues)
        groups.sort(key=lambda item: (-item.issue_count, item.label.lower(), item.id))
        months.append(
            HistoryMonth(
                month=month,
                issue_count=sum(group.issue_count for group in groups),
                group_count=len(groups),
                groups=groups,
            )
        )
    return HistoryMonthsResponse(
        total_issues=sum(month.issue_count for month in months),
        month_count=len(months),
        months=months,
    )


READ_VIA_BOOK_EXISTS_SQL = {
    "edition": "select 1 from canonical_edition where id = %s",
    "custom": "select 1 from user_edition where id = %s",
}


def _parse_book(book: str | None) -> tuple[str | None, int | None]:
    """`edition:7469` / `custom:3` / `None`, or a sentence saying what is wrong."""
    if book is None or not book.strip():
        return None, None
    kind, _, number = book.strip().partition(":")
    if kind not in ("edition", "custom") or not number.isdigit():
        raise ValueError("book must look like edition:7469 or custom:3")
    return kind, int(number)


def _month_group(month: str, group: str) -> tuple[date, date, str, int]:
    start, end = month_bounds(month)
    match = GROUP_PATTERN.match(group.strip())
    if match is None:
        raise ValueError("group must look like volume-42, edition-7 or custom-3")
    return start, end, match.group(1), int(match.group(2))


def read_via_options(
    conn: psycopg.Connection, month: str, group: str
) -> ReadViaOptions:
    """The books a month's group could be credited to, best first (D23).

    "Best" is the owner's own order: books they own, then the book holding most of
    the reads. A book that holds none of them is not offered — it could not be the
    answer to "where did I read this".
    """
    start, end, group_kind, group_id = _month_group(month, group)
    with conn.cursor() as cur:
        cur.execute(READ_VIA_CANDIDATES_SQL, (start, end, group_kind, group_id))
        rows = cur.fetchall()
    return ReadViaOptions(
        group=group.strip(),
        candidates=[
            ReadViaCandidate(
                kind=row[0],
                id=row[1],
                title=custom_label(row[3], row[4]) if row[0] == "custom" else row[3],
                owned=row[5],
                issues=row[2],
            )
            for row in rows
        ],
    )


def set_group_read_via(
    conn: psycopg.Connection, month: str, group: str, book: str | None
) -> ReadViaResult:
    """Credit every read in one month's group to one book, or hand them back.

    The per-issue route (M20) sets one read and refuses a book that does not hold
    the issue. This is the same claim applied to a whole group, and it keeps the
    invariant: only reads whose issue the book actually contains are written. The
    rest are counted in `kept`, so a book holding three of ten says three and the
    page can say so.

    `None` clears the group: every read in it returns to `v_read_group`'s guess
    (the owned book holding most of that month, else the volume). Nothing else about
    the read mark changes.
    """
    start, end, group_kind, group_id = _month_group(month, group)
    book_kind, book_id = _parse_book(book)

    with conn.cursor() as cur:
        cur.execute(GROUP_SIZE_SQL, (start, end, group_kind, group_id))
        size = cur.fetchone()[0]

    if book_kind is None:
        with conn.cursor() as cur:
            cur.execute(READ_VIA_CLEAR_SQL, (start, end, group_kind, group_id))
            moved = cur.rowcount
        return ReadViaResult(
            month=month.strip(), group=group.strip(), book=None,
            moved=moved, kept=size - moved,
        )

    with conn.cursor() as cur:
        cur.execute(READ_VIA_BOOK_EXISTS_SQL[book_kind], (book_id,))
        if cur.fetchone() is None:
            raise LookupError("no such book")
        cur.execute(
            BOOK_HOLDS_SQL[book_kind], (start, end, group_kind, group_id, book_id)
        )
        holds = cur.fetchone()[0]
    if holds == 0:
        raise ValueError("that book holds none of these reads")

    with conn.cursor() as cur:
        cur.execute(
            READ_VIA_SET_SQL[book_kind],
            (book_id, start, end, group_kind, group_id, book_id),
        )
        moved = cur.rowcount
    return ReadViaResult(
        month=month.strip(),
        group=group.strip(),
        book=f"{book_kind}:{book_id}",
        moved=moved,
        kept=size - moved,
    )


def history_csv(conn: psycopg.Connection) -> str:
    """The whole history as CSV, in the order the page shows it.

    Plain words only: a month, the day it was read, the series, the issue number
    and the book it was read in. No ids, no sources — an export is read outside
    the app, where a database id is noise.
    """
    payload = load_history_months(conn)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["month", "read_on", "series", "issue", "read_in"])
    for month in payload.months:
        for group in month.groups:
            for issue in group.issues:
                writer.writerow(
                    [
                        month.month,
                        issue.read_at.isoformat(),
                        issue.series_name,
                        issue.issue_number,
                        group.display_title or group.label,
                    ]
                )
    return buffer.getvalue()
