import { useEffect, useRef, useState } from "react";
import { IoArrowBackOutline, IoStar, IoStarOutline } from "react-icons/io5";

import {
  fetchCreator,
  fetchCreatorVolumes,
  setCreatorFavourite,
  type CreatorDetail,
  type CreatorVolumes,
} from "./api";
import { IssuePillList, type PillIssue } from "./components/ui/IssuePillList";
import { issueHref, plainClick, volumeHref } from "./components/ui/EntityLink";
import { VolumeGroupRow } from "./components/ui/VolumeGroupRow";
import {
  backLink,
  heroTitleFor,
  label as labelClass,
  mono,
  sectionTitle,
} from "./components/ui/kit";
import {
  aliasesLine,
  countsLine,
  emptyCopy,
  roleLine,
  runLabel,
  volumeMeta,
  type CreatorTab,
} from "./lib/creators";
import { errorMessage } from "./lib/errors";
import { Toast, useToast } from "./Toast";

/**
 * The creator detail pane (D7), the right-hand side of the master–detail.
 *
 * Pattern 6's text cell without a cover — a person has no portrait here — then
 * pattern 4: one volume group row per series, each expanding into labelled runs of
 * issue pills. The labels are the roles, in pattern 7's fixed order, and an issue
 * appears in exactly one run so no chip is counted twice.
 *
 * D132: a person chosen while another is on screen does not blank the pane. The previous
 * payload stays mounted (and the panel dims it after 150ms) until both of this one's
 * fetches — the person and their issues — have answered, then both land in one commit
 * and `onReady` tells the master–detail to play its slide over the new content.
 */
export function CreatorPage({
  creatorId,
  group = "all",
  readOnly = true,
  creativeOnly = true,
  onBack,
  backWhen = "always",
  backHref = "#/creators",
  onOpenIssue,
  onOpenVolume,
  onReady,
}: {
  creatorId: number;
  group?: CreatorTab;
  readOnly?: boolean;
  /** The page's toggle: what the roles line and the runs are allowed to show. */
  creativeOnly?: boolean;
  onBack: () => void;
  /**
   * D149: "always" (the standalone page, which has to offer a way back at every width)
   * or "wide" (inside the Creators pane, whose own Back is the phone's only one).
   */
  backWhen?: "always" | "wide";
  /** D70: where Back goes when the app has no history — the address it names. */
  backHref?: string;
  onOpenIssue?: (issueId: number) => void;
  /** D19: the volume a row's name opens. */
  onOpenVolume?: (cvVolumeId: number) => void;
  /**
   * D132: this person's pane is on screen, so the master–detail may animate it. Called
   * with the settled key, which is why it is an id and not a boolean — the pane animates
   * when the *content* lands, not when the reader clicks.
   */
  onReady?: (key: string) => void;
}) {
  const [detail, setDetail] = useState<CreatorDetail | null>(null);
  const [volumes, setVolumes] = useState<CreatorVolumes | null>(null);
  // D132: which person the two payloads on screen belong to. They are separate fetches,
  // so the pane counts as arrived only when both agree — otherwise the header would be
  // the new person above the previous one's issues.
  const [detailFor, setDetailFor] = useState<number | null>(null);
  const [volumesFor, setVolumesFor] = useState<number | null>(null);
  const [openSeries, setOpenSeries] = useState<Set<number>>(new Set());
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { toast, show } = useToast();
  // The first volume opens once per creator, not once per fetch: a reader who
  // collapses it should not find it open again after changing a tab.
  const openedFor = useRef<number | null>(null);

  useEffect(() => {
    let cancelled = false;
    // D132: no `setDetail(null)` — the previous person stays mounted, dimmed, until this
    // one answers. Only the first open has nothing to show, and that is `!detail` below.
    fetchCreator(creatorId)
      .then((payload) => {
        if (cancelled) return;
        setDetail(payload);
        setDetailFor(creatorId);
      })
      .catch((reason: unknown) => {
        if (!cancelled) setError(errorMessage(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [creatorId]);

  useEffect(() => {
    let cancelled = false;
    fetchCreatorVolumes(creatorId, group, readOnly)
      .then((payload) => {
        if (cancelled) return;
        setVolumes(payload);
        setVolumesFor(creatorId);
        setError(null);
        // The most-read volume opens itself, so the pane always lands on issue
        // chips rather than a list of collapsed titles — on a first visit and on
        // every fetch that follows, because a closed pane answers nothing.
        const first = payload.groups[0];
        if (openedFor.current !== creatorId) {
          openedFor.current = creatorId;
          setOpenSeries(first ? new Set([first.series_id]) : new Set());
        } else {
          setOpenSeries((previous) =>
            previous.size === 0 && first ? new Set([first.series_id]) : previous,
          );
        }
      })
      .catch((reason: unknown) => {
        if (!cancelled) setError(errorMessage(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [creatorId, group, readOnly]);

  // D132: the pane is on screen when both payloads belong to the person the panel has
  // selected, and only then does the master–detail animate it — arrival is the moment
  // there is something to see.
  useEffect(() => {
    if (detailFor === null || detailFor !== volumesFor) return;
    onReady?.(String(detailFor));
  }, [detailFor, volumesFor, onReady]);

  async function toggleFavourite(id: number, favourite: boolean) {
    setBusy(true);
    try {
      await setCreatorFavourite(id, favourite);
      setDetail(await fetchCreator(creatorId));
      // The same person's page, re-read: this is not an arrival, so the key does not
      // move and the pane stays bright.
      setDetailFor(creatorId);
      show("success", favourite ? "Added favourite" : "Removed favourite");
    } catch (reason: unknown) {
      show("error", errorMessage(reason));
    } finally {
      setBusy(false);
    }
  }

  if (error && !detail) {
    return (
      <p role="alert" className="text-sm text-rose-400">
        {error}
      </p>
    );
  }

  if (!detail) {
    return <p className={mono}>Loading…</p>;
  }

  return (
    // D132: the attribute names whose page is on screen, not who was clicked — while
    // the next person is on the wire this pane is still showing the previous one, so a
    // reader (or a test) asking "whose panel is this" gets the content's answer.
    <section data-view-panel="creator" data-creator-panel={detailFor ?? creatorId}>
      <a
        href={backHref}
        data-creator-back="true"
        onClick={(event) => plainClick(event, onBack)}
        className={`${backLink} mb-3 ${
          backWhen === "wide" ? "hidden md:inline-flex" : "inline-flex"
        }`}
      >
        <span className="inline-flex items-center gap-1.5">
          <IoArrowBackOutline className="h-3.5 w-3.5" />
          Creators
        </span>
      </a>

      <header data-creator-header>
        <h2
          title={detail.name || "Unnamed creator"}
          className={heroTitleFor(detail.name || "Unnamed creator", false)}
        >
          {detail.name || "Unnamed creator"}
        </h2>
        <p data-creator-roles className="mt-1 text-sm text-muted">
          {roleLine(detail.roles, creativeOnly) || "No role recorded"}
        </p>
        <p data-counts className={`mt-1 ${mono}`}>
          {countsLine(
            volumes ? volumes.total_read : detail.read_issues,
            volumes ? volumes.total_volumes : null,
          )}
        </p>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <button
            type="button"
            data-favourite-toggle={creatorId}
            data-favourite={detail.favourite ? "true" : "false"}
            aria-pressed={detail.favourite}
            aria-label={detail.favourite ? "Remove favourite" : "Add favourite"}
            disabled={busy}
            onClick={() => void toggleFavourite(creatorId, !detail.favourite)}
            className={`inline-flex min-h-10 items-center gap-1.5 rounded-md px-2 py-1 text-sm transition-colors disabled:opacity-40 ${
              detail.favourite
                ? "bg-accent/10 text-accent-soft"
                : "text-muted hover:bg-raised hover:text-body"
            }`}
          >
            {detail.favourite ? (
              <IoStar className="h-3.5 w-3.5" />
            ) : (
              <IoStarOutline className="h-3.5 w-3.5" />
            )}
            Favourite
          </button>
        </div>
      </header>

      <section className="mt-8" data-creator-issues>
        <h3 className={sectionTitle}>Issues</h3>
        {!volumes ? (
          <p className={mono}>Loading issues…</p>
        ) : volumes.groups.length === 0 ? (
          <p className="text-sm text-muted">{emptyCopy(group)}</p>
        ) : (
          <ul className="list-none p-0">
            {volumes.groups.map((volume) => (
              <VolumeGroupRow
                key={volume.series_id}
                attrs={{ "data-creator-volume": String(volume.series_id) }}
                name={volume.name}
                meta={volumeMeta(volume)}
                count={volume.issue_count}
                cover={volume.cover_url}
                link={
                  volume.cv_volume_id == null || !onOpenVolume
                    ? undefined
                    : {
                        href: volumeHref(volume.cv_volume_id),
                        onOpen: () => onOpenVolume(volume.cv_volume_id as number),
                      }
                }
                open={openSeries.has(volume.series_id)}
                onToggle={() =>
                  setOpenSeries((previous) => {
                    const next = new Set(previous);
                    if (next.has(volume.series_id)) next.delete(volume.series_id);
                    else next.add(volume.series_id);
                    return next;
                  })
                }
              >
                <div className="space-y-1.5">
                  {volume.runs.map((run) => (
                    <div
                      key={run.role}
                      data-creator-run={run.role}
                      className="grid grid-cols-[62px_minmax(0,1fr)] items-start gap-2"
                    >
                      <span className={`${labelClass} leading-6`}>
                        {runLabel(run)}
                      </span>
                      <IssuePillList
                        issues={run.issues.map(
                          (issue): PillIssue => ({
                            number: issue.number,
                            read: issue.read,
                            onShelf: issue.on_shelf,
                            link:
                              issue.canonical_issue_id == null || !onOpenIssue
                                ? undefined
                                : {
                                    href: issueHref(issue.canonical_issue_id),
                                    onOpen: () =>
                                      onOpenIssue(issue.canonical_issue_id as number),
                                  },
                            attrs:
                              issue.canonical_issue_id === null
                                ? undefined
                                : {
                                    "data-pill-issue": String(issue.canonical_issue_id),
                                  },
                            title: `#${issue.number} · ${runLabel(run)}${
                              issue.read ? " · read" : ""
                            }`,
                          }),
                        )}
                      />
                    </div>
                  ))}
                </div>
              </VolumeGroupRow>
            ))}
          </ul>
        )}
      </section>
      {detail.aliases.length > 0 ? (
        <p data-aliases className="mt-5 text-xs text-dim">
          {aliasesLine(detail.aliases)}
        </p>
      ) : null}

      <Toast toast={toast} />
    </section>
  );
}
