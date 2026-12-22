-- One row per shelf row the matcher could not resolve. The reason vocabulary
-- is fixed by DOMAIN.md; the note carries the detail for a human review.

create table issue_unmatched (
    cv_issue_id bigint primary key,
    reason text not null check (reason in ('not_in_gcd', 'not_yet', 'ambiguous')),
    notes text not null default '',
    created_at timestamptz not null default now()
);
