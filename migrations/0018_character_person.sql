-- C1b: the merge is keyed on the person, and the person has a name.
--
-- 0017 grouped GCD rows by the name they were filed under, which is the wrong
-- key: GCD files a *persona* under a name and the person in the disambiguation
-- ("Robin" with disambiguation "Dick Grayson"). Keyed on the name, the 26 rows
-- that are Dick Grayson landed in five groups — the ones named "Robin", the ones
-- named "Dick Grayson", the ones named "Nightwing" — and the app listed five
-- Dick Graysons. Keyed on the person, they land in one.
--
-- That leaves one thing 0017 could not say: what the entry is *called*. The
-- survivor of a person's family is whichever of its rows carries the most
-- appearances, and that row is usually a persona ("Batman" for Bruce Wayne,
-- "Red Hood" for Jason Todd). `character_person` is where the person's own name
-- lives, one row per person, and it is what the search results and the character
-- page print. The personas themselves are not lost: every family row's name and
-- every `canonical_character_name` alias of the family is an alias of the person,
-- so a search for "Robin" finds the people who were Robin.
--
-- One row per canonical character: `canonical_id` is UNIQUE, because a survivor
-- row *is* the person's entry — `character_member` already maps every GCD row to
-- exactly one survivor, and this table names that survivor. `person_key` is the
-- normalised person name the merge script derived ("dick grayson"), so a rerun
-- rewrites the same rows instead of inventing new ones.
--
-- Revert, in this order:
--   drop table if exists character_person;
--   -- and 0017's revert for the view and the membership table.

create table character_person (
    person_key text primary key,
    display_name text not null check (btrim(display_name) <> ''),
    canonical_id bigint not null unique
        references canonical_character (id) on delete cascade,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create index character_person_display_idx on character_person (lower(display_name));

comment on table character_person is
    'The person behind a character entry: display_name is what the app calls it, '
    'canonical_id is the row that holds its appearances. Written by '
    'python -m longbox.character_merge, one row per person.';

-- `person` joins the reasons a membership row can exist. The check is extended
-- rather than replaced so 0017's four methods keep their meaning.
alter table character_member drop constraint character_member_method_check;
alter table character_member add constraint character_member_method_check
    check (method in ('backfill', 'exact', 'fuzzy', 'manual', 'person'));
