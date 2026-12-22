-- Reading lists: user state, the only data in Longbox that cannot be
-- regenerated. Both tables key on our own canonical ids; no source refresh and
-- no rebuild deletes from them.
--
-- `position` is the display order inside one list, not a global order. Adding
-- appends to the end (`max(position) + 1`). Nothing reorders yet, so nothing
-- normalises the numbers and a gap left by a removal is harmless.
--
-- `name` is unique on the whole table: two lists with one name are one list the
-- reader cannot tell apart. The API answers 409 before the constraint fires; the
-- unique index is the backstop, not the check.

create table user_reading_list (
    id bigserial primary key,
    name text not null unique,
    created_at timestamptz not null default now()
);

create table user_reading_list_issue (
    list_id bigint not null
        references user_reading_list (id) on delete cascade,
    canonical_issue_id bigint not null
        references canonical_issue (id) on delete cascade,
    position int not null,
    added_at timestamptz not null default now(),
    primary key (list_id, canonical_issue_id)
);

create index user_reading_list_issue_issue_idx
    on user_reading_list_issue (canonical_issue_id);
