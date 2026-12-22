-- D37: the cover the owner chose for a book, for the thousands no issue illustrates.
--
-- D18 gave a volume a cover of its own (user_series_cover). A book had none of that:
-- its picture came from the first issue of its contents that ComicVine had fetched,
-- and where no issue was fetched there was nothing at all — 1,796 collections and not
-- one way to put a jacket on any of them. Unlike a volume, a book is never waiting on
-- the catalogue: every derived edition has a canonical_edition row, and every custom
-- one has a user_edition row, so the only gap was this table.
--
-- One row per book, and clearing the cover deletes the row rather than storing null,
-- for D18's reason: "no row" and "no cover" must not be two different states.

create table if not exists edition_cover (
    canonical_edition_id bigint primary key
        references canonical_edition (id) on delete cascade,
    cover_url text not null,
    updated_at timestamptz not null default now()
);
