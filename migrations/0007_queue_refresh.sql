-- The queue refreshes owned volumes by id, not by publisher. ComicVine's
-- /volumes endpoint silently ignores filter=publisher, so the publisher cursor
-- was never a valid tier-1 signal. One singleton row holds the staleness clock.

create table cv.queue_state (
    singleton boolean primary key default true check (singleton),
    last_checked_at timestamptz
);

insert into cv.queue_state (singleton) values (true)
on conflict (singleton) do nothing;
