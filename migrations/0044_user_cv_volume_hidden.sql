-- D218: a wrong ComicVine pull is ignored as a *volume*, not as a series.
--
-- The owner's report (2026-12-09): four "52" paperbacks — canonical_issue 3343442,
-- 3343443, 3343444 and 3343445, cv_issue 235426/235696/235932/236001, all from
-- cv_volume 35601 — sit on Pending under "Issues without a GCD match" and cannot be
-- dismissed. They are not singular issues at all; ComicVine files them under a
-- collected volume the pull should never have taken. "Remove from shelf" did nothing,
-- and the reason is migration 0023: `user_series_hidden` keys on `canonical_series_id`,
-- and every one of those four rows has it NULL. A hide keyed on a column they do not
-- fill can never name them.
--
-- So this table keys on the ComicVine volume instead. One row drops every issue of
-- that volume out of the surfaces that *offer* or *pull* it — Pending's two CV lists,
-- the Library gallery and its reading-list candidates, and Discover's catalogue — and
-- the volume page still answers so the reader can put it back. Same shape of action as
-- 0023's: a stored flag, reversible, nothing deleted. Read marks, tags and history are
-- untouched, because hiding a series never erased what had already been read (D4b,
-- D205) and this is the same rule one level down.
--
-- No foreign key, deliberately. The volume a wrong pull creates is not guaranteed to
-- be in `cv.volume` (the shelf's own table) or even in `cv.catalog_volume`, and a flag
-- that refuses to be written for the very row it is meant to hide is not a flag.

create table user_cv_volume_hidden (
    cv_volume_id bigint primary key,
    hidden_at timestamptz not null default now()
);
