-- D24: a read with no series still has a volume, so give it its own History row.
--
-- `v_read_group` (0019) answered `0` — "the honest id for a read issue whose series
-- is unknown" — and History folded every such read into one bucket labelled from the
-- first row it saw. That was right when the only unknowns were five ComicVine-only
-- releases whose volumes were on the shelf and would be fetched the next time; it is
-- wrong for a read imported from a library file, which can name an issue from a
-- volume the owner does not collect at all. Ten of those arrived on 2026-11-25, from
-- three different volumes, and they shared one row.
--
-- The volume is knowable once the issue's own page is stored (`cv.issue`): it is
-- `cv_volume_id`. So the fallback becomes that volume, negated, for two reasons: it
-- cannot be confused with a `canonical_series` id (which is what a group id means
-- otherwise), and two unlisted volumes stay two rows. `0` remains the last resort —
-- an issue with no `cv.issue` row at all, which D24's identify run exists to prevent.
--
-- Nothing else about the rule changes: an explicit `read_via_edition_id` still wins,
-- then the owned book holding most of that month's reads, then the volume. No
-- crosswalk is touched and `issue_crosswalk.gcd_issue_id` stays `not null`.

create or replace view v_read_group as
with reads as (
    select r.canonical_issue_id,
           r.read_at,
           date_trunc('month', r.read_at)::date as month,
           r.read_via_edition_id,
           r.read_via_kind
    from user_issue_read r
),
-- The two id spaces, flattened to one shape: which issues a book contains.
contents as (
    select 'edition'::text as kind,
           ei.canonical_edition_id as edition_id,
           ei.canonical_issue_id
    from edition_issue ei
    union all
    select 'custom',
           ui.user_edition_id,
           ui.canonical_issue_id
    from user_edition_issue ui
),
-- The books the owner has said they own, and since when (which is the tie-break).
owned as (
    select 'edition'::text as kind,
           o.canonical_edition_id as edition_id,
           o.owned_at as since
    from user_edition_owned o
    union all
    select 'custom', u.id, u.created_at
    from user_edition u
    where u.owned
),
candidates as (
    select r.canonical_issue_id, r.month, ow.kind, ow.edition_id, ow.since
    from reads r
    join contents c on c.canonical_issue_id = r.canonical_issue_id
    join owned ow on ow.kind = c.kind and ow.edition_id = c.edition_id
),
-- How much of that month's reading each candidate book accounts for.
scored as (
    select c.canonical_issue_id, c.month, c.kind, c.edition_id, c.since,
           count(*) as month_hits
    from candidates c
    join reads r2 on r2.month = c.month
    join contents c2 on c2.kind = c.kind
                    and c2.edition_id = c.edition_id
                    and c2.canonical_issue_id = r2.canonical_issue_id
    group by c.canonical_issue_id, c.month, c.kind, c.edition_id, c.since
),
pick as (
    select distinct on (canonical_issue_id)
           canonical_issue_id, kind, edition_id
    from scored
    -- Most of the month first, then the book owned longest, then custom before
    -- derived, then the lowest id: a stable answer every time.
    order by canonical_issue_id, month_hits desc, since asc, kind, edition_id
),
-- Every edition id that exists, so an override can be checked for meaning.
every_edition as (
    select 'edition'::text as kind, id as edition_id from canonical_edition
    union all
    select 'custom', id from user_edition
),
override as (
    select r.canonical_issue_id, x.kind, x.edition_id
    from reads r
    join every_edition x
        on x.edition_id = r.read_via_edition_id and x.kind = r.read_via_kind
    join contents c on c.kind = x.kind
                   and c.edition_id = x.edition_id
                   and c.canonical_issue_id = r.canonical_issue_id
    where r.read_via_edition_id is not null
)
select r.canonical_issue_id,
       r.read_at,
       coalesce(o.kind, p.kind, 'volume') as group_kind,
       -- D24: the series, else minus the issue's own ComicVine volume, else 0.
       coalesce(
           o.edition_id,
           p.edition_id,
           ci.canonical_series_id,
           case when cvi.cv_volume_id is null then 0 else -cvi.cv_volume_id end
       ) as group_id
from reads r
join canonical_issue ci on ci.id = r.canonical_issue_id
left join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id
left join override o on o.canonical_issue_id = r.canonical_issue_id
left join pick p on p.canonical_issue_id = r.canonical_issue_id;

comment on view v_read_group is
    'Where a read event belongs in History: the owned edition containing it (an '
    'explicit read_via_edition_id wins, otherwise the one holding the most of that '
    'month''s reads), else its volume. A read with no series is grouped under its own '
    'ComicVine volume, negated, so an unlisted volume never shares a row with '
    'another (D24). One row per read event.';
