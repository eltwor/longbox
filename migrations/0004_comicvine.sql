-- ComicVine is a separate source. Nothing here may live in gcd.*: a later GCD
-- refresh deletes keys its dump lacks and would erase it. Decision 0001.

create schema if not exists cv;

create table cv.issue (
    cv_issue_id bigint primary key,
    cv_volume_id bigint not null,
    issue_number text not null,
    cover_date text,
    store_date text,
    issue_name text,
    fetched_at timestamptz not null default now()
);

create index cv_issue_volume_idx on cv.issue (cv_volume_id);

create table cv.issue_status (
    cv_issue_id bigint primary key,
    cv_volume_id bigint not null,
    gcd_issue_id bigint,
    state text not null check (state in ('in_gcd', 'missing', 'ambiguous')),
    checked_at timestamptz not null default now()
);

create index cv_issue_status_volume_idx on cv.issue_status (cv_volume_id);
create index cv_issue_status_state_idx on cv.issue_status (state);

create table cv.request_log (
    id bigserial primary key,
    requested_at timestamptz not null default now(),
    endpoint text not null,
    status integer
);

create index cv_request_log_time_idx on cv.request_log (requested_at);
