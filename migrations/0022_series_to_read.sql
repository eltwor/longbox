-- D3: "To read" is a mark the owner makes, not a fact derived from counts.
--
-- C0 §8 found no `to_read` anywhere: Reading and Favourite are stored, and
-- `Caught up` / `Partial` / `Finished` are derived from read counts and must
-- never be stored as a third fact. "To read" is the third *stored* state the
-- Library's tabs need — the books the owner means to get to — so it gets the
-- table its siblings already have. One row per series, nothing else: no
-- timestamp the page shows, no ordering it depends on.

create table user_series_to_read (
    canonical_series_id bigint primary key
        references canonical_series (id) on delete restrict,
    created_at timestamptz not null default now()
);
