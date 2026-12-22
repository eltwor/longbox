-- D53: the counts a character page shows, kept as a table instead of a view scan.
--
-- `v_character_issue` (0017, folded once per pair by 0021) is one row per
-- (canonical character, issue) — 1,193,359 of them. It is the right definition and
-- the wrong thing to aggregate per request: `GET /characters` answered in 13.0s
-- because it ran three `count(*)` subqueries over it for every candidate row, and
-- `/characters/most-read` in 2.4s for one grouped pass. Neither number is the data's
-- fault; both are the cost of asking the same three questions 60,989 times.
--
-- So the answers live here. `catalog_issues` is the block's third column beyond the
-- two it named — the picker prints "N in the catalogue" and without it the search
-- would still have to touch the view for the one number it shows.
--
-- `persona_shelf_issues` is the fourth, and it belongs to a different question. D46
-- orders a person's family portraits by *how many shelf issues that persona itself
-- appears in*, which the view cannot answer: it has already folded the personas into
-- their person. So this column is filled for every `canonical_character` row,
-- survivors and folded personas alike, while the first three are filled only for the
-- rows the view emits (a folded row has no appearances of its own to count).
--
-- The table is derived data with a single definition (`longbox.character_stats`):
-- `recompute()` rebuilds it from the view, `refresh_reads()` moves only the rows one
-- read mark can touch, and the CLI's dry run reports drift instead of fixing it.

create table if not exists character_stats (
    canonical_id bigint primary key
        references canonical_character (id) on delete cascade,
    catalog_issues int not null default 0,
    owned_issues int not null default 0,
    read_issues int not null default 0,
    persona_shelf_issues int not null default 0,
    updated_at timestamptz not null default now()
);

comment on table character_stats is
    'D53: per-character appearance counts, materialized from v_character_issue. '
    'catalog/owned/read are the view''s own counts for the rows it emits; '
    'persona_shelf_issues is D46''s per-persona shelf count for every character row. '
    'Read paths read this table; writes refresh it through longbox.character_stats.';

-- The backfill: one pass over the view, exactly the counts the endpoints used to
-- compute per row. The view's own rule is the definition, so there is nothing to
-- re-derive here.
insert into character_stats (canonical_id, catalog_issues, owned_issues, read_issues)
select vi.canonical_id,
       count(*),
       count(*) filter (where vi.on_shelf),
       count(*) filter (where vi.read)
from v_character_issue vi
group by vi.canonical_id
on conflict (canonical_id) do update
    set catalog_issues = excluded.catalog_issues,
        owned_issues = excluded.owned_issues,
        read_issues = excluded.read_issues,
        updated_at = now();

-- D46's ordering source: how many shelf issues each persona appears in, counted one
-- level below the view, from the persona's own credit rows through the live
-- crosswalk. This also covers the folded rows, which the backfill above cannot.
insert into character_stats (canonical_id, persona_shelf_issues)
select p.id,
       count(*)
from canonical_character p
join character_issue ci on ci.canonical_character_id = p.id
where exists (
    select 1 from issue_crosswalk ic
    where ic.gcd_issue_id = ci.gcd_issue_id and ic.orphaned_at is null
)
group by p.id
on conflict (canonical_id) do update
    set persona_shelf_issues = excluded.persona_shelf_issues,
        updated_at = now();
