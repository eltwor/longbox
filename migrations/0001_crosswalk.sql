-- The crosswalk: the written-down connection between ComicVine and GCD.
-- Both levels carry method and confidence so weak rows can be reviewed.
-- Manual rows live in the same tables and are never overwritten by a run.

create table issue_crosswalk (
    cv_issue_id bigint primary key,
    gcd_issue_id bigint not null,
    method text not null check (method in ('upc', 'exact', 'fuzzy', 'manual')),
    confidence numeric(4, 3) not null check (confidence >= 0 and confidence <= 1),
    notes text not null default '',
    created_at timestamptz not null default now()
);

create index issue_crosswalk_gcd_issue_idx on issue_crosswalk (gcd_issue_id);

create table volume_crosswalk (
    cv_volume_id bigint not null,
    gcd_series_id bigint not null,
    method text not null check (method in ('upc', 'exact', 'fuzzy', 'manual')),
    confidence numeric(4, 3) not null check (confidence >= 0 and confidence <= 1),
    notes text not null default '',
    created_at timestamptz not null default now(),
    primary key (cv_volume_id, gcd_series_id)
);

create index volume_crosswalk_gcd_series_idx on volume_crosswalk (gcd_series_id);
