-- D14: the issue's own short copy, straight from the ComicVine issue page.
--
-- `deck` is ComicVine's one-line subtitle and is preferred; `description` is the
-- long HTML blurb and is the fallback. Both are nullable and both are filled by
-- the deep fetch (`cv.credit_fetch` records the page, these columns record what it
-- said), so an issue nobody deep-fetched reads as "no copy" rather than "".
--
-- `cv.catalog_volume` already carries a volume's `deck` (migration 0013); nothing
-- new is needed for the volume page.

alter table cv.issue add column if not exists deck text;
alter table cv.issue add column if not exists description text;
