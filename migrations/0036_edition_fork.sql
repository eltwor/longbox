-- D79: the first edit of a derived book makes it the owner's own book.
--
-- `edition_issue` is derived: it is what GCD says a printed book reprints, and a
-- rebuild rewrites it. So the owner cannot edit a derived book's issue list — there
-- is nowhere to put the edit that a rebuild would not undo. The answer is a fork:
-- copy the book into `user_edition` (name, kind, cover, every issue, in one
-- transaction) and let the edit land on the copy. `user_edition` is user state, no
-- rebuild touches it, and deleting the fork removes only user rows, so the GCD
-- book is exactly as it was.
--
-- Two columns make the copy honest:
--
--   * `forked_from_edition_id` records which derived book this is a copy of. It is
--     how the Owned panel knows to draw one row for the book instead of two (the
--     derived row steps aside while its fork exists, and comes back if the fork is
--     deleted), and it is the provenance a reader needs to understand why a
--     "Custom" row is sitting where a printed book used to be. `on delete set
--     null`, because a rebuild that drops the derived book must not take the
--     owner's book with it — the fork outlives what it was copied from.
--   * `cover_url` is the jacket the copy carries. D37 gave a derived book a cover
--     (`edition_cover`, keyed on `canonical_edition.id`); a custom book had none,
--     because it had no canonical row to key. A fork is the first custom book that
--     starts life with a picture, so the picture needs a home in the custom row.
--     Null still means "no cover the owner chose", and the derived chain (first
--     issue of the contents) stays the fallback the panel already draws.

alter table user_edition
    add column forked_from_edition_id bigint
        references canonical_edition (id) on delete set null,
    add column cover_url text;

create index user_edition_forked_from_idx
    on user_edition (forked_from_edition_id);

comment on column user_edition.forked_from_edition_id is
    'The derived book this custom book was copied from on its first edit (D79). '
    'Null for a book the owner typed in. The derived row steps aside while its '
    'fork exists and returns unchanged if the fork is deleted.';

comment on column user_edition.cover_url is
    'The jacket this custom book carries, copied from the derived book on a fork '
    '(D79). Null falls back to the first issue of its contents.';
