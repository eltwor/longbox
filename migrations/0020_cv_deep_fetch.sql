-- C3: the deep fetch remembers what failed, so a later run can retry it.
--
-- `cv.credit_fetch` already marks what *succeeded*: one row per issue whose
-- `/issue/4000-Y/` page was stored, written in the same transaction as the rows
-- it describes. A run that is killed therefore loses nothing and repeats nothing.
--
-- What it could not say is why an issue did not arrive. A 404 for an issue
-- ComicVine deleted, a 500, a page that came back as an API error, all looked the
-- same from inside the queue: absent, so planned again next time — and a queue of
-- 4,501 would spend the same hours on the same broken pages for ever.
--
-- `cv.deep_failure` is that memory. One row per issue that failed, with the
-- attempt count and the message, and a `retry_after` moment so failures are
-- retried *later* rather than immediately hammered. A success deletes the row, so
-- the table only ever holds what is still broken, and an empty table means the
-- last run left nothing behind.
--
-- Keyed on `cv_issue_id` with no foreign key: an issue is deep-fetched by its
-- ComicVine id even when `cv.issue` has no row for it yet (242 shelf issues are
-- in that state), so there is nothing to reference.
--
-- Revert: drop table if exists cv.deep_failure;

create table cv.deep_failure (
    cv_issue_id bigint primary key,
    attempts int not null default 1 check (attempts > 0),
    reason text not null,
    first_failed_at timestamptz not null default now(),
    last_failed_at timestamptz not null default now(),
    retry_after timestamptz not null
);

create index cv_deep_failure_retry_idx on cv.deep_failure (retry_after);

comment on table cv.deep_failure is
    'Issues whose deep (credit) fetch failed, with the reason and when to try '
    'again. Written and cleared by python -m longbox.comicvine.deep.';
