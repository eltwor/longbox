-- D4b: "Remove from library" hides a volume; it does not delete anything.
--
-- `questions/D4.md` asked where the action should write, and the owner answered:
-- hide it. The three candidates were a stored flag, a real delete of the
-- `canonical_series` row (which would take the 794 read marks hanging off its
-- issues with it, and cannot be undone), or clearing the user's marks (which is
-- "forget my marks", not removal). This is the first one.
--
-- A row here hides a volume from the Library only: `GET /library/gallery` filters
-- them out, so the card disappears and the To read / Favourites / Caught up counts
-- follow. The volume page still answers for it, `GET /library` still carries its
-- issues, and Discover still lists it — browsing the catalogue is not owning the
-- library. Nothing else is touched: read marks, tags, Reading, To read and
-- Favourite stay exactly as they were, which is what makes the action reversible.
--
-- One row per series, nothing else: no timestamp the page shows and no ordering it
-- depends on, exactly like its siblings in 0022.

create table user_series_hidden (
    canonical_series_id bigint primary key
        references canonical_series (id) on delete restrict,
    created_at timestamptz not null default now()
);
