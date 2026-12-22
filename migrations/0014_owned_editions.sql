-- Owning an edition. The one user table this milestone writes.
--
-- `canonical_edition.id` is an upsert key that survives a rebuild of the edition
-- catalogue (M13 upserts on `gcd_issue_id`), so a GCD refresh keeps this row
-- pointing at the same book. If a later rebuild genuinely drops an edition —
-- nothing supports its reprint links any more — the cascade takes the ownership
-- with it, which is the honest outcome: owning a row that no longer describes a
-- book is not ownership.
--
-- Presence is the flag. There is no boolean, because "owned since when" is worth
-- keeping and a boolean cannot say it.

create table user_edition_owned (
    canonical_edition_id bigint primary key
        references canonical_edition (id) on delete cascade,
    owned_at timestamptz not null default now()
);
