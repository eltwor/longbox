-- ComicVine character credits: raw storage, a crosswalk to GCD characters, and
-- the merge of both sources into the character index built in M14.
--
-- The read rule this schema enables: for an owned issue, a row with source
-- 'comicvine' wins; the 'gcd' row for the same pair is kept beside it rather than
-- overwritten, so a disagreement stays visible and either source can be corrected
-- later. Nothing here deletes a GCD row.
--
-- `cv.credit_fetch` is the queue's memory: one row per volume or issue whose
-- credits were actually fetched, so a later run resumes instead of re-spending
-- budget. A resource is never marked before its page is stored.

create table cv.character (
    cv_character_id bigint primary key,
    name text not null,
    -- Filled by a later character-detail milestone; credits alone carry a name.
    real_name text,
    aliases text,
    publisher_id bigint,
    publisher_name text,
    count_of_issue_appearances int,
    image_url text,
    fetched_at timestamptz
);

create table cv.issue_character (
    cv_issue_id bigint not null,
    cv_character_id bigint not null,
    primary key (cv_issue_id, cv_character_id)
);

create table cv.volume_character (
    cv_volume_id bigint not null,
    cv_character_id bigint not null,
    appearance_count int not null,
    primary key (cv_volume_id, cv_character_id)
);

-- person_credits arrive in the same /issue/ response as character_credits, so
-- they are stored at the same time: fetching creators later would cost the whole
-- budget again. Raw only; no canonical creator merge here.
create table cv.person (
    cv_person_id bigint primary key,
    name text not null,
    fetched_at timestamptz
);

create table cv.issue_person (
    cv_issue_id bigint not null,
    cv_person_id bigint not null,
    role text,
    primary key (cv_issue_id, cv_person_id)
);

create table cv.credit_fetch (
    kind text not null check (kind in ('volume', 'issue')),
    target_id bigint not null,
    credits int,
    fetched_at timestamptz not null default now(),
    primary key (kind, target_id)
);

-- Shaped exactly like issue_crosswalk, including the orphaned_at convention:
-- a row survives a rebuild of the derived GCD index and is marked, never deleted.
create table character_crosswalk (
    cv_character_id bigint primary key,
    gcd_character_id bigint not null,
    method text not null check (method in ('exact', 'fuzzy', 'manual')),
    confidence numeric(4, 3) not null check (confidence >= 0 and confidence <= 1),
    notes text not null default '',
    created_at timestamptz not null default now(),
    orphaned_at timestamptz
);

create index character_crosswalk_gcd_idx on character_crosswalk (gcd_character_id);
create index character_crosswalk_orphan_idx on character_crosswalk (cv_character_id)
    where orphaned_at is not null;

-- M14's tables gain a source, and ids do not move. gcd_character_id becomes
-- nullable so a ComicVine character with no GCD match can have its own row;
-- character_issue's key gains the source so both sources coexist for one pair.
alter table canonical_character alter column gcd_character_id drop not null;
alter table canonical_character add column cv_character_id bigint unique;

alter table character_issue add column source text not null default 'gcd';
alter table character_issue
    add constraint character_issue_source_check check (source in ('gcd', 'comicvine'));
alter table character_issue alter column story_count drop not null;
alter table character_issue drop constraint character_issue_pkey;
alter table character_issue
    add primary key (canonical_character_id, gcd_issue_id, source);
