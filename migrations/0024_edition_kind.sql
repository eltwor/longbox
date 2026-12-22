-- D12: a collection's kind is derived from the book itself, not from its binding.
--
-- The badge on an Editions row said "Hardcover" for The 52 Omnibus and for a 700-page
-- deluxe, and "Trade" for a 6-issue volume, because the only fact it read was GCD's
-- `binding`. Measured on 2026-11-25 (spec/REDESIGN-MILESTONES.md, D12): of 1,796
-- collections, 361 hold one issue, 862 hold two to six, and only 16 hold more than
-- forty; 88 display titles say "omnibus" and 87 of those are hardcovers of 344 to
-- 1,616 pages. So the useful signal is the book's own shape — a title keyword, then
-- size — and the binding is only a decent label for a single issue.
--
-- The rule, in this order, for a row of v_edition:
--
--   1. an `edition_kind_override` row, when the owner has said what the book is;
--   2. the display title containing "omnibus" -> 'omnibus'. Only omnibus is
--      trustworthy in a title: '%compendium%' matches 5 rows, one of them a 100-page
--      squarebound false positive, and '%trade%' matches 169, mostly series names;
--   3. not a collection -> 'single' (a single issue is labelled by its binding, as
--      it always was: kind_label keeps printing Hardcover / Paperback / ...);
--   4. a collection holding 25 or more issues, or 800 pages or more -> 'compendium';
--   5. any other collection -> 'trade'.
--
-- `canonical_edition.page_count` is GCD's own page count (null for 868 editions);
-- `edition_issue` is what we actually know the book holds. Both are used because
-- either one can be missing: a 40-issue volume with no page count is still a
-- compendium, and an 800-page book whose contents GCD lists one by one is too.
--
-- Custom editions never appear here: `user_edition` is a different id space and the
-- API labels those "Custom" at its own level, unchanged.
--
-- The override table is the owner's pen, like `character_overrides.yaml` is for
-- character merges: `db/edition_kind_overrides.yaml`, applied by
-- `python -m longbox.edition_kind --apply`. A row here beats the derivation, which
-- is how a mislabelled binding or a genuinely unusual book gets fixed without a
-- migration.
--
-- Revert, in this order:
--   drop view if exists v_edition;
--   drop table if exists edition_kind_override;
--   then re-run migrations/0019_edition_titles.sql's `create view v_edition` block.

create table edition_kind_override (
    -- The derived id, not the GCD one: the yaml names a GCD issue id and the CLI
    -- resolves it, so a rebuild that keeps the edition row keeps the override.
    canonical_edition_id bigint primary key
        references canonical_edition (id) on delete cascade,
    kind text not null
        check (kind in ('omnibus', 'compendium', 'trade', 'single',
                        'hardcover', 'paperback', 'squarebound', 'stapled')),
    -- Why the owner overruled the derivation. Never shown in the UI: it is a note to
    -- the next reader of this file.
    note text not null default '',
    updated_at timestamptz not null default now()
);

comment on table edition_kind_override is
    'D12: a hand-made correction to a collection''s derived kind. Loaded from '
    'db/edition_kind_overrides.yaml by python -m longbox.edition_kind --apply; an '
    'override row wins over the derivation in v_edition.';


drop view if exists v_edition;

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
),
-- D12: how much the book actually holds, which is a fact about `edition_issue` and
-- not about GCD's page count or its idea of the series.
issue_counts as (
    select canonical_edition_id as edition_id, count(*) as issue_count
    from edition_issue
    group by 1
),
classified as (
    select n.*,
           coalesce(o.kind,
                    case
                        -- The one reliable keyword: 88 titles say omnibus and 87 of
                        -- them are hardcovers of 344 to 1,616 pages. `t5` is the
                        -- title before the "(2)" collision suffix, which is where
                        -- the word actually is. A collection is required: five
                        -- single issues sit in series whose *name* says omnibus, and
                        -- calling a 32-page issue an omnibus would be the badge
                        -- telling a lie the reader can see.
                        when n.is_collection and n.t5 ilike '%omnibus%' then 'omnibus'
                        when not n.is_collection then 'single'
                        when coalesce(ic.issue_count, 0) >= 25
                             or coalesce(n.page_count, 0) >= 800 then 'compendium'
                        else 'trade'
                    end) as kind
    from numbered n
    left join issue_counts ic on ic.edition_id = n.edition_id
    left join edition_kind_override o on o.canonical_edition_id = n.edition_id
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
       owned,
       -- D12, last column so no existing reader moves: whether this book is an
       -- omnibus, a compendium, a trade, or a single issue labelled by its binding.
       kind
from classified;

comment on view v_edition is
    'Every derived edition with the name a person would say: display_title is unique '
    'across the table (format, year, pages, ISBN, publisher, then a number separate '
    'the rows that collide) and subtitle is the mono line "Collection · 588 pp · DC · '
    '2016". Built by migration 0019 (C2); 0024 (D12) adds `kind`: omnibus by title '
    'keyword, then single, then compendium by size (25 issues or 800 pages), then '
    'trade, with an edition_kind_override row winning over all of it.';
