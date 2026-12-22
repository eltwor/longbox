-- Discovery: the DC catalogue, loaded once and enriched lazily.
--
-- `cv.catalog_volume` holds a stub per publisher volume, from one
-- `/publisher/4010-10/?field_list=id,name,volumes` call, plus whatever the
-- later per-batch `/volumes/?filter=id:...` calls have filled in. A stub is
-- useful before it is enriched — a name is enough to find a volume — so
-- `enriched` is a flag on the row, not a filter that hides it.
--
-- Ownership is never stored here. It is `exists (select 1 from cv.volume ...)`,
-- derived at read time, because the shelf can change without the catalogue
-- being refetched, and a catalogue row must not claim to know the shelf.
--
-- `date_last_updated` is kept as the text ComicVine returns: nothing in Longbox
-- orders by it yet, and turning it into a timestamp would invent a timezone.

create table cv.catalog_volume (
    cv_volume_id bigint primary key,
    name text not null,
    api_detail_url text,
    site_detail_url text,
    enriched boolean not null default false,
    count_of_issues int,
    start_year int,
    date_last_updated text,
    first_issue_id bigint,
    last_issue_id bigint,
    cover_url text,
    deck text,
    publisher_id bigint,
    publisher_name text,
    fetched_at timestamptz,
    enriched_at timestamptz
);

-- The enrichment queue reads the unenriched rows in name order, so the index
-- leads with the flag it filters on.
create index cv_catalog_volume_pending_idx
    on cv.catalog_volume (enriched, cv_volume_id);

create index cv_catalog_volume_name_idx
    on cv.catalog_volume (lower(name), cv_volume_id);
