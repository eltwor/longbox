-- D214: a reading-list group made from a book knows which book it was made from.
--
-- D210's group is a name over a stretch of a list's order. The block that
-- `POST /lists/{id}/editions/{eid}/all` creates was named after the book and recorded
-- nothing else, so the pane could print the name and no more: no address to click, no
-- address to copy. This column is that reference. With it the row's title is a link to
-- `#/editions?ed=<id>` — the address the Editions pane already answers (D36, D77) — and
-- the row's thumbnail is the jacket the owner set for the book, because the list's own
-- query can now reach `edition_cover` the way History and the Editions page do.
--
-- `on delete set null` matches the group's rule about its entries: a book that leaves the
-- catalogue leaves the reader's block alone, and a group that no longer names a book draws
-- as plain text rather than as a link to nothing. Deleting the group still keeps every
-- entry it held (migration 0042's `user_reading_list_issue.group_id` rule).
--
-- Derived books only. The lists add flow addresses `canonical_edition` — step 1's
-- Editions group is the derived shelf, and a custom book (`user_edition`) is a separate
-- id space no list route can add from (D168's refusal) — so a second column would be a
-- reference nothing could ever fill.

alter table user_reading_list_group
    add column edition_id bigint
        references canonical_edition (id) on delete set null;
