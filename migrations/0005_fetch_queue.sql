-- Volume-level baseline for the fetch queue. date_last_updated and
-- count_of_issues are recorded when a volume is first seen; the publisher
-- cursor tracks the last completed volume-level check.

create table cv.volume (
    cv_volume_id bigint primary key,
    name text not null,
    cv_publisher_id bigint not null,
    publisher_name text not null,
    count_of_issues integer not null,
    last_issue_id bigint,
    date_last_updated timestamptz,
    first_seen_at timestamptz not null default now()
);

create index cv_volume_publisher_idx on cv.volume (cv_publisher_id);

create table cv.publisher_state (
    cv_publisher_id bigint primary key,
    publisher_name text not null,
    last_checked_at timestamptz
);
