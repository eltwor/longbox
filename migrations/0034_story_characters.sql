-- D68: the issue's cast is GCD's own story text, not the story's over-tagged rows.
--
-- Batman #428 is the case. Its main story (gcd_story 250292, "A Death in the
-- Family, Chapter 5") carries 11 `gcd_story_character` rows — Batwoman and Wong
-- featured, Uncle Sam supporting, three cameos — while the story's OWN `characters`
-- text says "Ayatollah Khomeini of Iran (cameo, unnamed); Bahrām (named Abdul by
-- Joker) (villain)". comics.org renders the text, so it shows two names where this
-- app showed twenty-odd; and ComicVine's credit list for that issue agrees with the
-- text (Khomeini, Jason Todd, Sheila Haywood, Batman, Joker), which is how we know
-- the structured rows are the part that is wrong.
--
-- So for a shelf issue the story text is the authority. Two things have to be
-- stored that were not:
--
-- 1. `character_issue` rows gain what the text said: the role it gave the character
--    (`cameo`…`villain`), which story supplied it, that story's GCD type, and the
--    `basis` — `text` when the story's own `characters` field named the character,
--    `rows` when the story had no text and its structured rows were used instead.
--    `source` keeps its old meaning (`gcd` vs `comicvine`), so every existing query
--    that says `source = 'gcd'` still means "the GCD side of this pair".
-- 2. `issue_story_character` holds the parsed text itself, one row per naming, with
--    the character it resolves to (nullable). The page reads this, so a name the
--    index cannot resolve — "Bahrām" has no `gcd_character` row at all — is still
--    printed. The counts read `character_issue`, so an unresolved name is shown but
--    not counted: it is the issue's cast, not a character we can attribute.

alter table character_issue
    add column if not exists basis text not null default 'rows',
    add column if not exists role text,
    add column if not exists story_id bigint,
    add column if not exists story_type integer;

alter table character_issue
    drop constraint if exists character_issue_basis_check;

alter table character_issue
    add constraint character_issue_basis_check
    check (basis in ('text', 'rows'));

comment on column character_issue.basis is
    'D68: text = the story''s own characters field named this character; '
    'rows = its structured gcd_story_character rows did.';
comment on column character_issue.role is
    'D68: the role the story text gave (cameo, villain, featured, guest, '
    'supporting, antagonist), or the GCD role name from a structured fallback row.';

create table if not exists issue_story_character (
    story_id bigint not null,
    position integer not null,
    gcd_issue_id bigint not null,
    story_type integer,
    story_title text,
    name text not null,
    role text,
    qualifiers text,
    -- Null when the index has no character row for the name; the row still prints.
    canonical_character_id bigint references canonical_character (id) on delete cascade,
    primary key (story_id, position)
);

create index if not exists issue_story_character_issue_idx
    on issue_story_character (gcd_issue_id);
create index if not exists issue_story_character_character_idx
    on issue_story_character (canonical_character_id);

comment on table issue_story_character is
    'D68: one row per character named in a shelf issue''s GCD story text, parsed '
    'and resolved where possible. Display only — appearance counts read '
    'character_issue, which holds the resolved subset.';
