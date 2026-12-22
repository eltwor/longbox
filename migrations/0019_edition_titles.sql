-- C2: what an edition is called, and which History group a read event belongs to.
--
-- Two problems, one migration.
--
-- 1. An edition has no name a person would say out loud. `canonical_edition` holds
--    `name` (the GCD series), `number` and `year`, so the app printed "52 #1 (2016)"
--    and "52 #1 (2007)" for two different books, and "The 52 Omnibus (2013)" for a
--    third. `v_edition` derives a display title from what GCD actually filled in:
--    the issue's own title when it has one (19.7% of collections), else the series
--    plus its volume label ("52 Vol. 1", 41.4%), else the series plus the issue
--    number for a single issue ("Batman #1"), else the series alone. `gcd_series.format`
--    is empty for all 234,352 series, so the format is read from `binding`
--    (98.8% populated) through a small keyword vocabulary — hardcover, trade
--    paperback, paperback, squarebound, stapled — and is null when nothing matches.
--
--    Titles collide, so `v_edition` escalates only the rows that collide, in this
--    order, appending the first thing that separates them: format, then year, then
--    page count, then the last four ISBN digits, then publisher. If two editions are
--    still identical after that — GCD sometimes records the same book several times
--    with every field equal — a numbered suffix "(2)", "(3)" is appended in edition
--    id order, so display_title is unique across the table and stable across runs.
--    The escalation order is the one the milestone asked for (format, page count,
--    ISBN) with the year and the publisher inserted, because without them 329 and
--    254 rows respectively stay tied: two books are told apart by the year they
--    came out more often than by their page count.
--
-- 2. History grouped by "the smallest owned edition containing the issue". That is
--    a guess about what the owner read, made from book size alone, and it is
--    wrong half the time once more than one edition is owned: 3,759 of the 4,343
--    collected shelf issues sit in two or more derived editions. `v_read_group`
--    replaces it with a statement about the month: a read issue belongs to the owned
--    edition (derived `canonical_edition` or custom `user_edition`) that contains
--    the most of that month's read issues, ties going to the edition owned longest,
--    then custom before derived, then the lowest id. `user_issue_read.read_via_edition_id`
--    is the explicit override: when it names an edition that contains the issue,
--    that edition wins outright. With no owned edition, the issue falls back to its
--    volume, which is the only answer the app had before M13.
--
--    `read_via_kind` exists because the two edition id spaces overlap: 'edition'
--    means `canonical_edition.id`, 'custom' means `user_edition.id`. There is no
--    foreign key, because a column cannot reference two tables; the view joins both
--    and a dangling id falls back to the derived rule instead of failing.
--
-- Revert, in this order:
--   drop view if exists v_read_group;
--   drop view if exists v_edition;
--   alter table user_issue_read drop column read_via_edition_id, drop column read_via_kind;

alter table user_issue_read
    add column read_via_edition_id bigint,
    add column read_via_kind text not null default 'edition'
        check (read_via_kind in ('edition', 'custom'));

-- A kind without an id would be a dangling label, so it is not storable.
alter table user_issue_read add constraint user_issue_read_via_pair
    check (read_via_edition_id is not null or read_via_kind = 'edition');

comment on column user_issue_read.read_via_edition_id is
    'The edition the owner says they read this issue in. Null means "work it out": '
    'v_read_group picks the owned edition with the most of that month''s reads.';
comment on column user_issue_read.read_via_kind is
    'Which id space read_via_edition_id points into: edition = canonical_edition, '
    'custom = user_edition.';

create index user_issue_read_via_idx on user_issue_read (read_via_edition_id)
    where read_via_edition_id is not null;


create view v_edition as
with parts as (
    select e.id as edition_id,
           e.year,
           e.page_count,
           e.isbn,
           e.is_collection,
           nullif(btrim(coalesce(gi.title, '')), '') as issue_title,
           nullif(btrim(coalesce(gi.volume, '')), '') as volume_label,
           nullif(btrim(coalesce(e.number, '')), '') as issue_number,
           nullif(btrim(coalesce(e.name, '')), '') as series_name,
           nullif(btrim(coalesce(gp.name, '')), '') as publisher,
           case
               when lower(btrim(coalesce(gs.binding, ''))) like '%trade paperback%'
                   then 'trade paperback'
               when lower(coalesce(gs.binding, '')) like any (array[
                       '%hardcover%', '%hardback%', '%tapa dura%', '%gebunden%',
                       '%carton%', '%relie%'])
                   then 'hardcover'
               when lower(coalesce(gs.binding, '')) like any (array[
                       '%paperback%', '%softcover%', '%broch%', '%brosch%',
                       '%brossura%', '%taschenbuch%', '%tapa blanda%'])
                   then 'paperback'
               when lower(coalesce(gs.binding, '')) like any (array[
                       '%squarebound%', '%quadrada%', '%dos carre%', '%dos carré%'])
                   then 'squarebound'
               when lower(coalesce(gs.binding, '')) like any (array[
                       '%saddle%', '%stapl%', '%heft%', '%stift%', '%gramp%',
                       '%grap%', '%agraf%', '%häft%', '%haft%', '%spillato%'])
                   then 'stapled'
           end as format,
           exists (
               select 1 from user_edition_owned o where o.canonical_edition_id = e.id
           ) as owned
    from canonical_edition e
    join gcd.gcd_issue gi on gi.id = e.gcd_issue_id
    left join gcd.gcd_series gs on gs.id = gi.series_id
    left join gcd.gcd_publisher gp on gp.id = gs.publisher_id
),
stage0 as (
    select p.*,
           case
               -- A single issue is cited by its series and number. The GCD title of
               -- an issue is a story title at best and "[none]" often, so it is only
               -- the fallback here — unlike a collection, where the title *is* the
               -- book ("The 52 Omnibus").
               when not p.is_collection
                    and p.issue_number is not null and p.issue_number <> '[nn]'
                   then coalesce(p.series_name, 'Untitled edition') || ' #' || p.issue_number
               -- The book's own title is the best name a collection has.
               when p.issue_title is not null
                    and lower(p.issue_title) not in ('[none]', 'none')
                   then p.issue_title
               -- A collection is a volume, never "52 #1".
               when p.volume_label is not null
                   then coalesce(p.series_name, 'Untitled edition') || ' Vol. ' || p.volume_label
               else coalesce(p.series_name, 'Untitled edition')
           end as s0,
           case when p.page_count is not null
                then round(p.page_count)::bigint::text || ' pp' end as pages_label,
           case when p.year is not null then p.year::text end as year_label,
           case when btrim(coalesce(p.isbn, '')) <> ''
                then right(regexp_replace(p.isbn, '[^0-9Xx]', '', 'g'), 4) end as isbn4
    from parts p
),
-- One rung per differentiator. A rung appends its token to the rows whose current
-- title is shared with another row, and leaves the rest alone, so 76% of the table
-- keeps the plain name it already had.
rung1 as (
    select s.*,
           case when count(*) over (partition by lower(s0)) > 1
                then s0 || coalesce(' · ' || s.format, '') else s0 end as t1
    from stage0 s
),
rung2 as (
    select r.*,
           case when count(*) over (partition by lower(t1)) > 1
                then t1 || coalesce(' · ' || r.year_label, '') else t1 end as t2
    from rung1 r
),
rung3 as (
    select r.*,
           case when count(*) over (partition by lower(t2)) > 1
                then t2 || coalesce(' · ' || r.pages_label, '') else t2 end as t3
    from rung2 r
),
rung4 as (
    select r.*,
           case when count(*) over (partition by lower(t3)) > 1
                then t3 || coalesce(' · ISBN ' || r.isbn4, '') else t3 end as t4
    from rung3 r
),
rung5 as (
    select r.*,
           case when count(*) over (partition by lower(t4)) > 1
                then t4 || coalesce(' · ' || r.publisher, '') else t4 end as t5
    from rung4 r
),
numbered as (
    select r.*, row_number() over (partition by lower(t5) order by edition_id) as n
    from rung5 r
)
select edition_id,
       case when n = 1 then t5 else t5 || ' (' || n || ')' end as display_title,
       concat_ws(' · ',
                 case when is_collection then 'Collection' else 'Single issue' end,
                 pages_label,
                 publisher,
                 year_label) as subtitle,
       year,
       format,
       round(page_count)::bigint as pages,
       publisher,
       owned
from numbered;

comment on view v_edition is
    'Every derived edition with the name a person would say: display_title is unique '
    'across the table (format, year, pages, ISBN, publisher, then a number separate '
    'the rows that collide) and subtitle is the mono line "Collection · 588 pp · DC · '
    '2016". Built by migration 0019 (C2).';


create view v_read_group as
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
       -- 0 is the honest id for a read issue whose series is unknown.
       coalesce(o.edition_id, p.edition_id, ci.canonical_series_id, 0) as group_id
from reads r
join canonical_issue ci on ci.id = r.canonical_issue_id
left join override o on o.canonical_issue_id = r.canonical_issue_id
left join pick p on p.canonical_issue_id = r.canonical_issue_id;

comment on view v_read_group is
    'Where a read event belongs in History: the owned edition containing it (an '
    'explicit read_via_edition_id wins, otherwise the one holding the most of that '
    'month''s reads), else its volume. One row per read event. Built by migration '
    '0019 (C2).';
