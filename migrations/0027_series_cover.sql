-- D18: the cover the owner chose, for the volumes no source illustrates.
--
-- Covers arrive from two places already: the catalogue's own `cover_url` (one call
-- per volume, when it was enriched) and the first fetched issue's cover. Some
-- volumes have neither — 166619 "Batman" was never enriched, and the catalogue can
-- only be enriched by a live ComicVine call — so the owner needs a way to put a
-- picture on a volume without waiting for one.
--
-- One row per series, and a series is the thing a reader picks: the table hangs off
-- `canonical_series` for the same reason the Reading flag does, and `cover_url` is
-- NOT NULL because a row exists to hold a URL — clearing the cover deletes the row
-- rather than storing null, so "no row" and "no cover" cannot disagree.

create table if not exists user_series_cover (
    canonical_series_id bigint primary key
        references canonical_series (id) on delete cascade,
    cover_url text not null,
    updated_at timestamptz not null default now()
);
