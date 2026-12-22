-- C3c: `v_character_issue` emitted a folded row twice.
--
-- 0017 built the view from two branches: the folded GCD members (starting from
-- `character_member`, which is what makes the filter use the index) and the
-- ComicVine-only characters, "which have no membership row to start from". C3b's
-- deep fetch changed the second half of that sentence. A ComicVine-only character
-- can now be the survivor a GCD row folds into — Hank Hall and Detective Chimp,
-- among others — so it has member rows, branch one emits its members' issues, and
-- branch two emitted the character's own ComicVine rows as well: the same
-- (canonical_id, issue_id) pair came back twice for character 13092272 on issue
-- 2,797,709. The API counts view rows as distinct issues, so that is a wrong
-- number on a character page, not just a redundant row.
--
-- The fix is not a predicate on branch two. Narrowing it to "no member rows"
-- dropped the ComicVine-only character's own credit rows, which are real
-- appearances (two of them on Absolute Power #2), so the dedupe belongs over the
-- union: one row per pair, ComicVine winning the source, shelf and read
-- OR-ed. The branches keep their shapes, and a filtered query still pushes the
-- predicate down — 11 ms for one issue, which is what 0017 was protecting.

create or replace view v_character_issue as
select canonical_id,
       issue_id,
       case when bool_or(source = 'comicvine') then 'comicvine' else 'gcd' end
           as source,
       bool_or(on_shelf) as on_shelf,
       bool_or(read) as read
from (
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
    group by cc.id, ci.gcd_issue_id
) parts
group by canonical_id, issue_id;

comment on view v_character_issue is
    'Character appearances with GCD rows folded into their canonical character: '
    'one row per (canonical_id, issue_id), ComicVine winning the source, shelf and '
    'read derived. Built by migration 0017, merged by python -m longbox.character_merge, '
    'folded once per pair by 0021.';
