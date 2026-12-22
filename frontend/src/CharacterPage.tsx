import { useEffect, useState, type CSSProperties } from "react";
import { IoArrowBackOutline, IoOpenOutline, IoPeopleOutline } from "react-icons/io5";

import {
  fetchCharacter,
  fetchCharacterImage,
  fetchCharacterVolumes,
  type CharacterDetail,
  type CharacterVolumes,
  type FetchJobState,
} from "./api";
import { Chip } from "./components/ui/Chip";
import { ChipOverflow } from "./components/ui/ChipOverflow";
import { EmptyState } from "./components/ui/EmptyState";
import { CoverEditor } from "./components/ui/CoverEditor";
import { EntityHeader, entityTint } from "./components/ui/EntityHeader";
import { FigureStrip } from "./components/ui/FigureStrip";
import { IssuePillList } from "./components/ui/IssuePillList";
import { TabSelect } from "./components/ui/Tabs";
import { characterHref, issueHref, plainClick, volumeHref } from "./components/ui/EntityLink";
import { FetchProgress } from "./components/ui/FetchProgress";
import { VolumeGroupRow } from "./components/ui/VolumeGroupRow";
import { errorMessage } from "./lib/errors";
import { watchFetch } from "./lib/fetches";
import { Toast, useToast } from "./Toast";
import { backLink, buttonSecondary, monoMuted } from "./components/ui/kit";
import {
  comicVineUrl,
  coverageLine,
  defaultOpen,
  filterReadGroups,
  groupMeta,
  openGroupFor,
  pairLine,
  pillIssues,
  shownTotals,
} from "./lib/characters";

type Scope = "shelf" | "all";

/** A pressed/unpressed filter, in the Creators view's FilterToggle pattern. */
function FilterToggle({
  label,
  pressed,
  onChange,
}: {
  label: string;
  pressed: boolean;
  onChange: (pressed: boolean) => void;
}) {
  return (
    <button
      type="button"
      data-filter={label}
      aria-pressed={pressed}
      onClick={() => onChange(!pressed)}
      className={`inline-flex min-h-10 items-center gap-1.5 rounded-md px-2.5 text-xs transition-colors ${
        pressed ? "bg-accent/10 text-accent-soft" : "bg-surface text-muted hover:text-body"
      }`}
    >
      {label}
    </button>
  );
}

/**
 * DESIGN pattern 6 with a portrait: one character, what they cost you, and the
 * volumes they appear in as pattern 4 rows — never the 49-row table this page
 * used to be.
 *
 * "Find with another character" is the pair picker with this character already in
 * its first slot, so the page's own question ("who else is in these") is one click
 * away rather than a second form.
 */
export function CharacterPage({
  characterId,
  onBack,
  backHref = "#/characters",
  onFindPair,
  onOpenVolume,
  onOpenIssue,
}: {
  characterId: number;
  onBack: () => void;
  /** D70: where Back goes when the app has no history — the address it names. */
  backHref?: string;
  onFindPair?: (characterId: number) => void;
  /** D19: the volume a row's name opens, and the issue a pill opens. */
  onOpenVolume?: (cvVolumeId: number) => void;
  onOpenIssue?: (canonicalIssueId: number) => void;
}) {
  const [detail, setDetail] = useState<CharacterDetail | null>(null);
  const [scope, setScope] = useState<Scope>("shelf");
  // C5: the read-only issue filter. Off by default; it narrows the payload the
  // page already holds, so toggling it costs no request.
  const [readOnly, setReadOnly] = useState(false);
  const [volumes, setVolumes] = useState<CharacterVolumes | null>(null);
  const [openGroup, setOpenGroup] = useState<number | null>(null);
  // D19: a pill opens the shelf's issue. A catalogue-only appearance has no page,
  // and its chip stays text rather than opening somebody else's issue.
  const issueLink = (canonicalIssueId: number) =>
    onOpenIssue
      ? {
          href: issueHref(canonicalIssueId),
          onOpen: () => onOpenIssue(canonicalIssueId),
        }
      : null;
  const [error, setError] = useState<string | null>(null);
  // D41: the portrait button. `fetching` is its busy state, `reload` re-runs the
  // detail read so the new image_url arrives without a page reload.
  const [fetching, setFetching] = useState(false);
  // D43: the one call runs on the server, so the button follows its counter.
  const [fetchJob, setFetchJob] = useState<FetchJobState | null>(null);
  const [reload, setReload] = useState(0);
  const { toast, show } = useToast();

  useEffect(() => {
    let cancelled = false;
    fetchCharacter(characterId)
      .then((payload) => {
        if (!cancelled) setDetail(payload);
      })
      .catch((reason: unknown) => {
        if (!cancelled) setError(errorMessage(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [characterId, reload]);

  useEffect(() => {
    let cancelled = false;
    fetchCharacterVolumes(characterId, scope)
      .then((payload) => {
        if (cancelled) return;
        setVolumes(payload);
        setOpenGroup(defaultOpen(payload.groups));
      })
      .catch((reason: unknown) => {
        if (!cancelled) setError(errorMessage(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [characterId, scope]);

  /** D41: one ComicVine call for the portrait this page has no picture for. */
  async function fetchPortrait() {
    setFetching(true);
    setFetchJob(null);
    try {
      const plan = await fetchCharacterImage(characterId);
      if (!plan.queued) {
        show("error", plan.reason ?? "The portrait could not be fetched now");
        return;
      }
      // D43: the POST only claimed the slot. Wait for the job, then read the row.
      const job = await watchFetch(setFetchJob);
      if (job && (job.state === "failed" || job.reason)) {
        show("error", job.reason ?? "The portrait could not be fetched now");
      } else {
        show("success", "Portrait fetched");
      }
      setReload((count) => count + 1);
    } catch (reason) {
      show("error", errorMessage(reason));
    } finally {
      setFetching(false);
      setFetchJob(null);
    }
  }

  if (error) {
    return (
      <section data-view-panel="character">
        <button type="button" onClick={onBack} className={buttonSecondary}>
          Back to Characters
        </button>
        <p role="alert" className="mt-4 text-sm text-rose-400">
          {error}
        </p>
      </section>
    );
  }

  if (!detail) {
    return (
      <section data-view-panel="character">
        <p className={monoMuted}>Loading…</p>
      </section>
    );
  }

  // C5a: the rows on screen. The scope tabs always count the scope itself —
  // their totals are the truthful unfiltered scope counts, with the read filter
  // on or off; the filtered result line below is separate and matches the rows
  // on screen (the DESIGN/Library filtered-totals pattern).
  const scopes = volumes
    ? [
        {
          value: "shelf" as Scope,
          label: "On the shelf",
          count: volumes.shelf.issues,
        },
        {
          value: "all" as Scope,
          label: "All appearances",
          count: volumes.appearances.issues,
        },
      ]
    : [];
  const shown = volumes ? filterReadGroups(volumes.groups, readOnly) : [];
  const totals = shownTotals(shown);
  const openId = openGroupFor(shown, openGroup, readOnly);

  return (
    <section
      data-view-panel="character"
      data-character-panel={characterId}
      // D103: the portrait's own colour, computed once on the server from the bytes
      // the page is showing. No portrait is no colour, and the accent stands in.
      className="entity-page"
      style={{ "--tint": entityTint(detail.tint ?? null) } as CSSProperties}
    >
      <div className="mb-6">
        <a
          href={backHref}
          data-character-back="true"
          onClick={(event) => plainClick(event, onBack)}
          className={backLink}
        >
          <span className="inline-flex items-center gap-1.5">
            <IoArrowBackOutline className="h-3.5 w-3.5" />
            Back to Characters
          </span>
        </a>
      </div>

      <EntityHeader
        kind="Character"
        shape="portrait"
        // D63: the portrait a card crosses to.
        morphTo={characterHref(characterId)}
        title={detail.name}
        name={detail.disambiguation ?? undefined}
        cover={detail.cover_url ?? null}
        lightboxName={detail.name}
        monogram={detail.name}
        // D47: the portrait's own editor, in the cover's corner like every other
        // cover in the app. It is here whether or not a picture exists, which is
        // the case it was built for — a person the sources picture badly.
        coverAction={
          <CoverEditor
            target="character"
            id={characterId}
            label={detail.name}
            onSaved={() => setReload((count) => count + 1)}
          />
        }
        actions={
          <>
            <button
              type="button"
              data-find-pair
              onClick={() => onFindPair?.(characterId)}
              className={`${buttonSecondary} inline-flex items-center gap-1.5`}
            >
              <IoPeopleOutline aria-hidden="true" />
              Find with another character
            </button>
            {detail.cv_character_id === null ? null : (
              <a
                data-open-comicvine
                href={comicVineUrl(detail.cv_character_id, detail.name)}
                target="_blank"
                rel="noreferrer"
                className={`${backLink} gap-1.5 px-2`}
              >
                <IoOpenOutline className="h-3.5 w-3.5" />
                Open on ComicVine
              </a>
            )}
            {/* D41: one call for the portrait, offered only where there is
                something to ask for and nothing to ask about yet. */}
            {detail.cv_character_id === null || detail.cover_url ? null : (
              <button
                type="button"
                data-fetch-portrait
                disabled={fetching}
                onClick={() => void fetchPortrait()}
                className={buttonSecondary}
              >
                {fetching ? "Fetching…" : "Fetch from ComicVine"}
              </button>
            )}
          </>
        }
      />

      <FetchProgress job={fetchJob} />

      <div className="flex flex-wrap items-center justify-between gap-4">
        <div data-character-figures>
          <FigureStrip
            items={[
              { value: detail.read_issues.toLocaleString("en-GB"), label: "Read" },
              { value: detail.owned_issues.toLocaleString("en-GB"), label: "Shelf" },
            ]}
          />
        </div>
        <div className="flex w-fit max-w-full flex-wrap items-center gap-2">
          <TabSelect
            tabs={scopes}
            value={scope}
            onChange={(next) => setScope(next)}
            ariaLabel="Issue scope"
          />
          {volumes === null ? null : (
            <FilterToggle
              label="Read issues only"
              pressed={readOnly}
              onChange={setReadOnly}
            />
          )}
        </div>
      </div>

      {/* DESIGN pattern 12: a coverage caveat is one dim mono line — under the tabs,
          because it qualifies what the tabs count. */}
      <p data-coverage className="mt-2 mb-4 font-mono text-xs tabular-nums text-dim">
        {coverageLine(
          detail.shelf_coverage.indexed_shelf_issues,
          detail.shelf_coverage.total_shelf_issues,
        )}
      </p>

      {volumes === null ? (
        <p className={`${monoMuted} mt-4`}>Loading…</p>
      ) : shown.length === 0 ? (
        <EmptyState>
          {readOnly && volumes.groups.length > 0
            ? `No ${scope === "shelf" ? "shelf " : ""}issue marked read carries this character yet.`
            : `No ${scope === "shelf" ? "shelf " : ""}issue carries this character yet.`}
        </EmptyState>
      ) : (
        <>
          <p data-result-counts className={`${monoMuted} mt-2`}>
            {readOnly
              ? pairLine(totals.issues, totals.volumes)
              : pairLine(volumes.total_issues, volumes.total_volumes)}
          </p>
          <ul>
            {shown.map((group) => (
              <VolumeGroupRow
                key={group.series_id}
                name={group.name}
                cover={group.cover_url}
                meta={groupMeta(group)}
                count={group.issue_count}
                link={
                  group.cv_volume_id == null || !onOpenVolume
                    ? undefined
                    : {
                        href: volumeHref(group.cv_volume_id),
                        onOpen: () => onOpenVolume(group.cv_volume_id as number),
                      }
                }
                open={openId === group.series_id}
                onToggle={() =>
                  setOpenGroup(openId === group.series_id ? null : group.series_id)
                }
                attrs={{ "data-volume-group": String(group.series_id) }}
              >
                <IssuePillList issues={pillIssues(group.issues, issueLink)} />
              </VolumeGroupRow>
            ))}
          </ul>
        </>
      )}

      {/* D57a: the aliases sit *below* the volumes. They are reference, not the
          page: a twelve-name list above the first row pushed every grouped volume off
          the fold, and a reader here came to read the issues. D31's recipe stands —
          capped at 6, and the button keeps the exact total, because "Robin" is four
          people and the count is the useful half. */}
      {detail.aliases.length > 0 ? (
        <div data-aliases className="mt-8">
          <ChipOverflow
            items={detail.aliases.map((alias) => (
              <Chip key={alias}>{alias}</Chip>
            ))}
            cap={6}
            noun="name"
          />
        </div>
      ) : null}

      {toast ? <Toast toast={toast} /> : null}
    </section>
  );
}
