-- C1: many GCD character rows under one canonical character.
--
-- GCD keeps one character row per persona, per locale and per editorial context:
-- 59 rows are named "Batman", 34 of them reached the index. M14 stored them
-- one-for-one because a merge had nowhere to live — `canonical_character`
-- enforces UNIQUE on both id columns and `character_crosswalk` is keyed on
-- `cv_character_id` — so the app shows 34 Batmen and the true read count (17)
-- sits on whichever row happens to be the ComicVine-linked one.
--
-- `character_member` is the missing place to say it. One row per GCD character:
-- `gcd_character_id` is the primary key, which is what makes a merge
-- unambiguous — a GCD row belongs to exactly one canonical character. The
-- canonical side is deliberately not unique, because one "Batman" claims many
-- GCD rows, and that is the entire point of the table.
--
-- method:
--   backfill  the row's own canonical character, or the M14b crosswalk pairing
--   exact     same normalised name (or an alias) and the same identity token
--   fuzzy     an "unspecified" row on the shelf, folded into the named identity
--             of its name group
--   manual    a decision from db/character_overrides.yaml, which wins over both
--
-- Nothing here writes `canonical_character`, `character_issue`, a crosswalk row
-- or any user table. A derived rebuild keeps ids (`python -m longbox.characters`
-- upserts on `gcd_character_id`), so membership survives a refresh; when a
-- character row goes, its memberships cascade away with it.
--
-- Revert, in this order:
--   drop view if exists v_character_issue;
--   drop table if exists character_member;

create table character_member (
    gcd_character_id bigint primary key,
    canonical_id bigint not null
        references canonical_character (id) on delete cascade,
    method text not null check (method in ('backfill', 'exact', 'fuzzy', 'manual')),
    confidence numeric(4, 3) not null check (confidence >= 0 and confidence <= 1),
    notes text not null default '',
    created_at timestamptz not null default now()
);

create index character_member_canonical_idx on character_member (canonical_id);

-- Backfill 1: every character that has a GCD row owns it, so the table is total
-- before any merge exists and the view below is a no-op until the merge script
-- says otherwise.
insert into character_member (gcd_character_id, canonical_id, method, confidence, notes)
select cc.gcd_character_id, cc.id, 'backfill', 1.000, 'self'
from canonical_character cc
where cc.gcd_character_id is not null
on conflict (gcd_character_id) do nothing;

-- Backfill 2: every live crosswalk pairing agrees with that self-mapping. The
-- join is an inner one on purpose — 170 crosswalk rows name a ComicVine
-- character with no canonical row, and there is nothing to attach them to.
insert into character_member (gcd_character_id, canonical_id, method, confidence, notes)
select cw.gcd_character_id, cc.id, 'backfill', cw.confidence, 'crosswalk ' || cw.method
from character_crosswalk cw
join canonical_character cc on cc.cv_character_id = cw.cv_character_id
where cw.orphaned_at is null
on conflict (gcd_character_id) do nothing;

-- The read side: every appearance, attributed through membership, one row per
-- (canonical character, issue), the two sources deduplicated with ComicVine
-- winning — the same rule the pages used to apply by hand. `on_shelf` and `read`
-- are derived, never stored, so a read mark set anywhere shows up here without a
-- second table and a character page adds no row to `cv.request_log`.
--
-- Two branches rather than one coalesced join, for a reason that is measured and
-- not stylistic: `where canonical_id = ?` on a single coalesced join made the
-- planner scan all 66,601 character and membership rows before it could answer
-- (43 ms per character, 1.9 s for a page of fifty). Starting the first branch
-- from `character_member` lets the filter drive `character_member_canonical_idx`
-- (3 ms per character, 0.1 s for a page). The second branch exists only for the
-- 146 ComicVine-only characters, which have no membership row to start from; it
-- groups the same way, because one of those characters can carry both sources for
-- one issue and the view must show it once.
create view v_character_issue as
select m.canonical_id,
       ci.gcd_issue_id as issue_id,
       case when bool_or(ci.source = 'comicvine') then 'comicvine' else 'gcd' end
           as source,
       exists (
           select 1 from issue_crosswalk ic
           where ic.gcd_issue_id = ci.gcd_issue_id and ic.orphaned_at is null
       ) as on_shelf,
       exists (
           select 1
           from canonical_issue can
           join user_issue_read r on r.canonical_issue_id = can.id
           where can.gcd_issue_id = ci.gcd_issue_id
       ) as read
from character_member m
join canonical_character cc on cc.gcd_character_id = m.gcd_character_id
join character_issue ci on ci.canonical_character_id = cc.id
group by m.canonical_id, ci.gcd_issue_id
union all
select cc.id,
       ci.gcd_issue_id,
       case when bool_or(ci.source = 'comicvine') then 'comicvine' else 'gcd' end,
       exists (
           select 1 from issue_crosswalk ic
           where ic.gcd_issue_id = ci.gcd_issue_id and ic.orphaned_at is null
       ),
       exists (
           select 1
           from canonical_issue can
           join user_issue_read r on r.canonical_issue_id = can.id
           where can.gcd_issue_id = ci.gcd_issue_id
       )
from canonical_character cc
join character_issue ci on ci.canonical_character_id = cc.id
where cc.gcd_character_id is null
group by cc.id, ci.gcd_issue_id;

comment on view v_character_issue is
    'Character appearances with GCD rows folded into their canonical character: '
    'one row per (canonical_id, issue_id), ComicVine winning the source, shelf and '
    'read derived. Built by migration 0017, merged by python -m longbox.character_merge.';
