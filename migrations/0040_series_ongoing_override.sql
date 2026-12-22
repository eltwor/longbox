-- D113: the owner's own "is this run still going", because the computed one is not a
-- fact about the book.
--
-- Until now `ongoing` was GCD's editorial flag reached through the series link. That
-- is the best answer the data holds, and it is wrong in exactly the cases the owner
-- hit: a renumbered run whose GCD series was closed years ago, a one-shot typed as
-- current, a series whose link points at the wrong row. None of those is fixable by
-- reading the catalogue again, so the correction is the owner's, and it is the only
-- thing stored.
--
-- Two properties, both borrowed from the siblings in 0006/0022/0023:
--
-- - **The computed value is never stored.** Only an override is a row, and its
--   absence is what makes GCD's flag the effective answer. Nothing goes stale here:
--   deleting the row gives the page its computed state back, verbatim.
-- - **It is the series' flag, not the volume's.** `ongoing` is a statement about a run,
--   and a run is a `canonical_series` row; a volume with no series link has no row to
--   hang it on, which is why the page still prints nothing for it.
--
-- `boolean not null`: this table has no tri-state. "No opinion" is the missing row,
-- not a third value, so a client cannot write "unknown" over the catalogue's answer.

create table if not exists user_series_ongoing (
    canonical_series_id bigint primary key
        references canonical_series (id) on delete cascade,
    ongoing boolean not null,
    updated_at timestamptz not null default now()
);
