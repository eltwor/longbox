-- D82: what the runtime matcher made of a volume, after its fetch finished.
--
-- D72 and D81 pair volumes from the command line, and the driver reads the
-- candidates file before `--apply` writes anything. A volume fetched at runtime has
-- no such reader: `run_volume_details` stored its issue pages and stopped, so the
-- volume kept no crosswalk row, its issues kept no canonical row, and the volume
-- page drew cards with no href (the #/volumes/4564 case). The pairing now runs
-- after that pass, and this table is the record of what it decided:
--
--   * `decision` is the verdict in the page's own words — `auto` when it paired,
--     `paired` when the volume was already paired and nothing was touched, and
--     otherwise why it left the volume alone (`no_candidate`, `ambiguous`,
--     `series_taken`, `review`, `no_issues`).
--   * `candidates` is the evidence the decision was made against, shaped like the
--     candidates file: every GCD series the name, publisher and year gate offered,
--     with the score and tier it was offered at. "unpaired, N candidates" is then a
--     fact the page can print instead of a silence over dead cards.
--
-- No foreign key: a volume lives in `cv.catalog_volume` or `cv.volume` and either
-- side can be rebuilt, so the decision about it must survive both.
create table volume_pairing (
    cv_volume_id bigint primary key,
    checked_at timestamptz not null default now(),
    decision text not null,
    paired boolean not null default false,
    candidates jsonb not null default '[]'::jsonb
);
