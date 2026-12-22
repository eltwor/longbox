-- D75: GCD's own relations join the reasons a membership row can exist.
--
-- `longbox.character_merge` now reads `gcd.gcd_character_relation`: two rows GCD
-- files as `alias of` and `republished as` one another are one person, and the fold
-- it writes is not a name match (`exact`, `fuzzy`) nor a reading of the identity a
-- disambiguation names (`person`) nor the owner's pen (`manual`). It is the dump's
-- own statement about the character, so it gets its own word and its own confidence
-- (0.880, below `exact` and `person` and above `fuzzy`).
--
-- The check is extended rather than replaced, exactly as 0018 did for `person`:
-- every earlier method keeps its meaning, and a row that says `relation` can be
-- found, counted and taken back by `db/character_overrides.yaml` like the rest.

alter table character_member drop constraint character_member_method_check;
alter table character_member add constraint character_member_method_check
    check (method in ('backfill', 'exact', 'fuzzy', 'manual', 'person', 'relation'));
