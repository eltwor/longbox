-- D103: a character page's colour, kept beside the portrait it came from.
--
-- D98 put the cover's dominant colour in `cv.catalog_volume.tint` and proved the
-- model on a prototype. The owner approved the look, and the rollout's scope is every
-- entity page — volume, issue, character — so the character page needs a colour of its
-- own. Its subject is the portrait rather than a cover, which is a different image, so
-- it is a different column rather than a lookup through the volume: a character has no
-- volume, and a person's portrait is theirs.
--
-- Nullable on purpose, like the volume's: null is "the portrait has never been looked
-- at", not "this character has no colour". The character payload computes it on the
-- first read that needs it, from bytes the D92 cache already holds or one plain
-- `urllib` GET — never the ComicVine client, so `cv.request_log` does not move for a
-- colour. A character with no portrait at all stays null and the page falls back to
-- `var(--color-accent)`, exactly as a volume with no cover does.
alter table canonical_character
    add column if not exists tint text;

comment on column canonical_character.tint is
    'D103: the portrait''s dominant colour as "H S% L%" (H 0-360, S and L 0-100, '
    'integers), computed server-side from the portrait bytes by longbox.tints. Null '
    'means never computed, or no portrait; the character payload fills it lazily and a '
    'null tint falls back to var(--color-accent) on the page.';
