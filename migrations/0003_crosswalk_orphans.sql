-- A crosswalk row survives a dump refresh even if its target disappears.
-- orphaned_at marks that state; scoring ignores orphaned rows, and the loader
-- records the shelf row as unmatched. Nothing is deleted here.

alter table issue_crosswalk add column orphaned_at timestamptz;

alter table volume_crosswalk add column orphaned_at timestamptz;

create index issue_crosswalk_orphan_idx on issue_crosswalk (cv_issue_id)
    where orphaned_at is not null;
