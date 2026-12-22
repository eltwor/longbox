-- R7: Web Push subscriptions, server side.
--
-- One row is one browser's push subscription: the endpoint the push service
-- gave the phone, plus the two keys Web Push encrypts to (p256dh, auth), in
-- the exact shape `PushSubscription.toJSON()` produces and `pywebpush`
-- consumes. The endpoint is the identity: it is unique, a re-subscribe with
-- rotated keys updates the row in place, and unsubscribe deletes by endpoint,
-- so exactly one row is ever removed.
--
-- The table is written by the API's subscribe route and read by the dispatch
-- hook that `store_issues` runs after a new-issue `notification_event`
-- commits (R2's stream): one push is sent per row, and a 404/410 answer from
-- the push service prunes the row, because that endpoint will never deliver
-- again.
--
-- No foreign key and no user dimension, deliberately: single owner, and a
-- subscription row must survive independently of any volume or series row.

create table push_subscription (
    id bigserial primary key,
    endpoint text not null,
    p256dh text not null,
    auth text not null,
    created_at timestamptz not null default now(),
    unique (endpoint)
);
