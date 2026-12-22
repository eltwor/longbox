-- Named groups inside a reading list.
--
-- A list is an ordered set of issues (`user_reading_list_issue.position`), and the
-- pane already draws *runs*: consecutive entries of one volume. A group is the
-- reader's own block over that order — a book that reprints several volumes ("Green
-- Lantern Omnibus"), or one half of an omnibus read now and the rest read later. The
-- two halves are two groups with the same name, which is why a group is a block and
-- not a fact about a book.
--
-- The group holds no order of its own. Its place in the list is the place of its
-- entries, so `position` stays the single source of order and the existing reorder
-- route keeps rewriting nothing but `position`. A group whose entries a reorder
-- separates draws as two rows with one name, honestly, rather than being moved back
-- behind the reader's back.
--
-- `on delete set null` is deliberate: dropping a group may never drop an entry. An
-- entry that loses its group is an ordinary list entry again, and the reader's issue
-- is still on the list. The route prunes a group once its last entry is removed, so
-- a row with no entries does not linger.

create table user_reading_list_group (
    id bigserial primary key,
    list_id bigint not null
        references user_reading_list (id) on delete cascade,
    name text not null,
    created_at timestamptz not null default now()
);

create index user_reading_list_group_list_idx
    on user_reading_list_group (list_id);

alter table user_reading_list_issue
    add column group_id bigint
        references user_reading_list_group (id) on delete set null;

-- The detail reads one list's entries and folds consecutive `group_id`s into a row,
-- so the index is on the column the fold reads.
create index user_reading_list_issue_group_idx
    on user_reading_list_issue (group_id);
