-- M21: creators as an index of their own.
--
-- Same shape as M14/M14b for characters: two source id spaces on one canonical
-- table, a crosswalk that records how they were joined, and a credit index keyed
-- by role. Nothing here is hand-written; every row is derived from GCD credits or
-- ComicVine issue credits.

-- A creator known to only one source has its own row with the other id null, so
-- the ComicVine key stops being mandatory. Existing ids do not move.
alter table canonical_creator alter column cv_creator_id drop not null;
alter table canonical_creator add column gcd_creator_id bigint unique;

create table creator_crosswalk (
    cv_person_id bigint primary key,
    gcd_creator_id bigint not null,
    method text not null check (method in ('exact', 'fuzzy', 'manual')),
    confidence numeric(4, 3) not null check (confidence >= 0 and confidence <= 1),
    notes text not null default '',
    created_at timestamptz not null default now(),
    orphaned_at timestamptz
);

-- One GCD creator cannot be claimed by two ComicVine people at once. Ambiguous
-- names are left unjoined and counted instead of being merged silently.
create unique index creator_crosswalk_gcd_idx
    on creator_crosswalk (gcd_creator_id) where orphaned_at is null;
create index creator_crosswalk_orphan_idx
    on creator_crosswalk (cv_person_id) where orphaned_at is not null;

create table creator_issue (
    canonical_creator_id bigint not null
        references canonical_creator (id) on delete cascade,
    gcd_issue_id bigint not null,
    role text not null,
    source text not null default 'gcd'
        check (source in ('gcd', 'comicvine')),
    primary key (canonical_creator_id, gcd_issue_id, role, source)
);

create index creator_issue_creator_idx on creator_issue (canonical_creator_id);
create index creator_issue_issue_idx on creator_issue (gcd_issue_id);
