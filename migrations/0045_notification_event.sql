-- R2: the new-issue notification stream.
--
-- One row is one event: a volume's issue-list fetch inserted new `cv.issue`
-- rows. A no-op re-pull, a metadata-only volume refresh, or a single-issue
-- detail store inserts nothing and therefore records no event. The row is
-- written inside `store_issues`' own transaction, using the exact set of new
-- issue ids, so the issue upsert and the event commit or roll back together.
--
-- The event is shared by the later bell, Discord, Web Push, and Android
-- surfaces; Pending stays separate. `payload` carries the new issue
-- ids/numbers and volume context, shaped by `longbox.notifications` at write
-- time and stored as JSONB so later delivery channels read one record.
--
-- `kind` names the event kind (currently `new_issues`). The unique key is
-- `(kind, cv_volume_id, newest_cv_issue_id)`: one event per volume per
-- fetch-run, and a repeated insert for the same newest new issue is a no-op.
--
-- Events start unread (`read_at` and `dismissed_at` both null). Opening marks
-- `read_at` and leaves the event visible; dismissing sets `dismissed_at` and
-- hides it. Single-owner timestamps need no user dimension.
--
-- No foreign key, deliberately: an off-shelf volume may have no
-- `canonical_series` row (or even a `cv.volume` row), and the event must still
-- record what the fetch added.

create table notification_event (
    id bigserial primary key,
    kind text not null,
    cv_volume_id bigint not null,
    canonical_series_id bigint,
    newest_cv_issue_id bigint not null,
    payload jsonb not null,
    created_at timestamptz not null default now(),
    read_at timestamptz,
    dismissed_at timestamptz,
    unique (kind, cv_volume_id, newest_cv_issue_id)
);

create index notification_event_visible_idx
    on notification_event (created_at desc, id desc)
    where dismissed_at is null;
