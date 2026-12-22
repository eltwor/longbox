-- D44: the long description the catalogue holds, and the owner's own words over it.
--
-- A volume's short copy is `deck` (36 of 9,735 catalogue rows have one), and D18's
-- "Fetch volume details" call stores it. What the call did *not* store is the
-- volume's `description` — the long HTML ComicVine sends with the same document, one
-- <p> per sentence group — so a volume page could never print more than a deck it
-- mostly does not have. The column goes on `cv.catalog_volume`, beside the deck it
-- belongs with, because it is a fact about the source's record and not the owner's.
--
-- `user_series_description` is the other half: when the catalogue's copy is wrong,
-- missing, or written for a different run than the one on the shelf, the owner can
-- say so. One row per series, hung off `canonical_series` exactly as the cover and
-- the Reading flag are, and `text` is NOT NULL because a row exists to hold words —
-- clearing the override deletes the row, so "no row" and "no description" cannot
-- disagree.

alter table cv.catalog_volume add column if not exists description text;

create table if not exists user_series_description (
    canonical_series_id bigint primary key
        references canonical_series (id) on delete cascade,
    text text not null,
    updated_at timestamptz not null default now()
);
