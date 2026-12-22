-- User state is the only data in Longbox that cannot be regenerated. It keys
-- on our own canonical ids, never on source ids, and no source refresh deletes
-- from these tables.
--
-- Read state is a row with a real read date; the flag is read_at is not null.
-- There is deliberately no separate boolean.

create table canonical_series (
    id bigserial primary key,
    cv_volume_id bigint not null unique,
    gcd_series_id bigint,
    name text not null default '',
    created_at timestamptz not null default now()
);

create table canonical_issue (
    id bigserial primary key,
    cv_issue_id bigint not null unique,
    gcd_issue_id bigint,
    canonical_series_id bigint references canonical_series (id) on delete restrict,
    created_at timestamptz not null default now()
);

create index canonical_issue_series_idx on canonical_issue (canonical_series_id);
create index canonical_issue_gcd_idx on canonical_issue (gcd_issue_id);

create table canonical_creator (
    id bigserial primary key,
    cv_creator_id bigint not null unique,
    name text not null default '',
    created_at timestamptz not null default now()
);

create table user_issue_read (
    canonical_issue_id bigint primary key
        references canonical_issue (id) on delete restrict,
    read_at date not null,
    created_at timestamptz not null default now()
);

create table user_series_reading (
    canonical_series_id bigint primary key
        references canonical_series (id) on delete restrict,
    created_at timestamptz not null default now()
);

create table user_series_favourite (
    canonical_series_id bigint primary key
        references canonical_series (id) on delete restrict,
    created_at timestamptz not null default now()
);

create table user_creator_favourite (
    canonical_creator_id bigint primary key
        references canonical_creator (id) on delete restrict,
    created_at timestamptz not null default now()
);

create table user_series_tag (
    canonical_series_id bigint not null
        references canonical_series (id) on delete restrict,
    tag text not null,
    created_at timestamptz not null default now(),
    primary key (canonical_series_id, tag)
);
