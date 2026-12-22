-- D98: the colour a cover is, kept beside the cover it came from.
--
-- Part B's premise is that an entity page can be lit by the thing it is about: the
-- cover's dominant colour becomes one contextual `--tint`, and a wash, a glow, a
-- border and a progress bar read from it. Extracting that colour in the browser is a
-- dead end — the ComicVine host sends no CORS header, so a canvas drawn from a cover
-- is tainted and `getImageData()` throws — which leaves the server, and a server-side
-- answer is worth storing: decoding a JPEG to average it is the expensive half, and a
-- tint is a fact about bytes that never change.
--
-- Nullable on purpose. A row with no tint is a volume whose cover has never been
-- looked at, not a volume with no colour; the volume payload computes and writes it on
-- the first read that needs it, and `python -m longbox.tints --shelf` fills the shelf
-- ahead of time. Nothing else reads this column yet: the prototype is the kitchen's,
-- and no real page shows a tint until the rollout milestone the owner asks for.
alter table cv.catalog_volume
    add column if not exists tint text;

comment on column cv.catalog_volume.tint is
    'D98: the cover''s dominant colour as "H S% L%" (H 0-360, S and L 0-100, integers), '
    'computed server-side from the cover bytes by longbox.tints. Null means never '
    'computed; the volume payload fills it lazily and the kitchen prototype reads it.';
