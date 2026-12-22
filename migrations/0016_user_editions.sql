-- Custom editions: the books the reprint graph does not know about.
--
-- The derived catalogue (M13) is built from GCD's story-level reprint links, so
-- it can only describe a book GCD indexed, and it cannot describe a reading unit
-- that spans volumes. A row here is the owner's own statement: this book exists,
-- it contains these issues, in this order.
--
-- `owned` defaults to true because the only reason to type a book in is that it
-- is in my hands. Un-owning keeps the book and its issue list and only takes it
-- out of the history grouping, which is why it is a column and not a delete.
--
-- Nothing here touches the derived tables: `canonical_edition` gains no column,
-- `edition_issue` is never written, and a user edition id lives in a different
-- id space from a canonical edition id. The API always says which kind it means.

create table user_edition (
    id bigserial primary key,
    name text not null,
    format text,
    owned boolean not null default true,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table user_edition_issue (
    user_edition_id bigint not null
        references user_edition (id) on delete cascade,
    canonical_issue_id bigint not null
        references canonical_issue (id) on delete cascade,
    position int not null,
    primary key (user_edition_id, canonical_issue_id)
);

create index user_edition_issue_issue_idx
    on user_edition_issue (canonical_issue_id);
