-- D47: the portrait the owner chose for a person.
--
-- A character's picture already has two sources: the ComicVine image on its own
-- `cv.character` row (D40) and, for a merged person, the best portrait in the family
-- (D46). Neither is the owner's to fix — a persona's art can be a variant cover, a
-- bad scan, or simply not the person they picture — so this is the third, outermost
-- source: what the reader pasted.
--
-- One row per canonical character, hung off `canonical_character` exactly as the
-- series and edition overrides hang off theirs, and `cover_url` is NOT NULL because a
-- row exists to hold a URL: clearing the override deletes the row, so "no row" and
-- "no portrait of my own" cannot disagree.

create table if not exists character_cover (
    canonical_character_id bigint primary key
        references canonical_character (id) on delete cascade,
    cover_url text not null,
    updated_at timestamptz not null default now()
);
