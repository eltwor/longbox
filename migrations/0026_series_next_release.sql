-- D15: the one release fact a reader can state that nothing else can.
--
-- The next-release date is an *estimate* — last released issue plus 28 days, rolled
-- forward to today or later — and an estimate is a derived value, so it is never
-- stored: a row holding it would be a second source of truth that goes stale the
-- day after it is written. What is stored is the owner's correction, which nothing
-- can derive, and its absence is what makes the estimate the effective date.
--
-- `canonical_series`, not `cv.volume`: the flag that says a series is still running
-- is GCD's, reached through the series, and a volume with no series link has no
-- estimate to overrule either.

create table if not exists user_series_next_release (
    canonical_series_id bigint primary key
        references canonical_series (id) on delete cascade,
    next_release date not null,
    updated_at timestamptz not null default now()
);
