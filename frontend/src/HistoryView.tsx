import { useEffect, useMemo, useRef, useState } from "react";
import { IoDownloadOutline } from "react-icons/io5";

import {
  fetchHistoryMonths,
  fetchMissingCv,
  historyExportUrl,
  type HistoryGroup,
  type HistoryMonthsData,
  type MissingCvPage,
} from "./api";
import { useEverOpened } from "./components/ui/Collapse";
import { EmptyState } from "./components/ui/EmptyState";
import { EntityLink, issueHref, type LinkTo } from "./components/ui/EntityLink";
import { FetchProgress } from "./components/ui/FetchProgress";
import { FigureStrip } from "./components/ui/FigureStrip";
import { IssuePillList, type PillIssue } from "./components/ui/IssuePillList";
import { JobTrack } from "./components/ui/JobTrack";
import { MonthAccordion } from "./components/ui/MonthAccordion";
import { OverflowMenu } from "./components/ui/OverflowMenu";
import { errorMessage } from "./lib/errors";
import { watchFetch } from "./lib/fetches";
import { WIDE_QUERY, useMediaQuery } from "./lib/media";
import { PageHeader } from "./components/ui/PageHeader";
import { VolumeGroupRow } from "./components/ui/VolumeGroupRow";
import { buttonSecondary, label as uppercaseLabel } from "./components/ui/kit";
import {
  defaultMonth,
  groupHref,
  seriesBlockHref,
  type SeriesBlock,
  groupKey,
  groupKindLabel,
  monthParam,
  monthTitle,
  orderGroups,
  parseMonths,
  readTitle,
  seriesBlocks,
  monthDays,
  toggleMonth,
} from "./lib/history";
import { pluralise } from "./lib/text";
import { currentParams, syncParams } from "./router";
import { Toast, useToast } from "./Toast";
import { GridSkeleton } from "./components/ui/GridSkeleton";
import { MissingCvSection } from "./components/ui/MissingCvSection";
import { ReadViaMenu } from "./components/ui/ReadViaMenu";

/** A group's issues as pills: read, with the date on the chip's hover. */
function pills(group: HistoryGroup, onOpenIssue?: (issueId: number) => void): PillIssue[] {
  return group.issues.map((issue) => ({
    number: issue.issue_number,
    read: true,
    title: readTitle(issue.read_at),
    attrs: { "data-history-issue": String(issue.canonical_issue_id) },
    link: onOpenIssue
      ? {
          href: issueHref(issue.canonical_issue_id),
          onOpen: () => onOpenIssue(issue.canonical_issue_id),
        }
      : undefined,
  }));
}



export function HistoryView({
  onOpenIssue,
  onOpenVolume,
  onOpenEditions,
}: {
  onOpenIssue?: (issueId: number) => void;
  /** D39: the volume page a series group's name opens. */
  onOpenVolume?: (cvVolumeId: number) => void;
  /** D39: the book page a book group's name opens, in whichever id space. */
  onOpenEditions?: (edition: { kind: "edition" | "custom"; id: number }) => void;
}) {

  // D149: History's per-row `⋯` column goes away below md — the row is the name and
  // the mono count on one line, and the read-via menu lives in the expanded body
  // (DESIGN.md, Mobile density, History). One menu is built either way.
  const wide = useMediaQuery(WIDE_QUERY);
  const { toast, show } = useToast();
  // D22: every month folds on its own, and the open ones are the URL:
  // `#/history?month=2026-11,2026-10` is a bookmarkable screen of two open months,
  // and Back after closing one returns to the two that were open before it.
  const [data, setData] = useState<HistoryMonthsData | null>(null);
  const [error, setError] = useState<string | null>(null);
  // D201: the missing-cv list is its own read — auxiliary to the months, so a failed
  // read leaves it null and the section simply does not appear.
  const [missingCv, setMissingCv] = useState<MissingCvPage | null>(null);
  const [openMonths, setOpenMonths] = useState<string[]>(() =>
    parseMonths(currentParams().month),
  );
  const [openGroups, setOpenGroups] = useState<ReadonlySet<string>>(() => new Set());
  // The newest month opens once, and only for a screen the URL did not describe:
  // a reader who closes every month gets to keep them closed.
  const seeded = useRef(false);

  useEffect(() => {
    let live = true;
    fetchHistoryMonths()
      .then((payload) => {
        if (!live) return;
        setData(payload);
        setError(null);
      })
      .catch((reason: unknown) => {
        if (live) setError(errorMessage(reason));
      });
    // D201: the missing-cv list loads with the page, so the section's count is there
    // before the reader wonders whether anything is missing.
    fetchMissingCv()
      .then((payload) => {
        if (live) setMissingCv(payload);
      })
      .catch(() => {
        // Auxiliary: the months above still answer.
      });
    return () => {
      live = false;
    };
  }, []);

  /** Re-read the page after a read-via write: the grouping itself has moved. */
  async function reload() {
    try {
      setData(await fetchHistoryMonths());
      setError(null);
    } catch (reason) {
      setError(errorMessage(reason));
    }
  }

  /** D201: re-read the missing-cv list after a re-check: its count may have moved. */
  async function reloadMissingCv() {
    try {
      setMissingCv(await fetchMissingCv());
    } catch {
      // Auxiliary: the months above still answer.
    }
  }

  // On load the newest month is open, unless the URL named its own months.
  useEffect(() => {
    if (seeded.current || data === null) return;
    seeded.current = true;
    if (openMonths.length > 0) return;
    const newest = defaultMonth(data.months);
    if (newest !== null) setOpenMonths([newest]);
  }, [data, openMonths]);

  // Pattern 15's History recipe: read, months, busiest month. The busiest month is
  // derived from the months the payload already carries — a fourth fetch for one
  // number would be a smaller page and a slower one.
  const busiest = useMemo(() => {
    const all = data?.months ?? [];
    if (all.length === 0) return null;
    return all.reduce((best, month) =>
      month.issue_count > best.issue_count ? month : best,
    );
  }, [data]);

  const months = useMemo(
    () =>
      (data?.months ?? []).map((month) => ({
        ...month,
        groups: orderGroups(month.groups),
      })),
    [data],
  );

  function chooseMonth(month: string) {
    const order = months.map((entry) => entry.month);
    const next = toggleMonth(openMonths, month, order);
    setOpenMonths(next);
    syncParams({ month: monthParam(next, order) }, "/history");
  }

  function toggleGroup(key: string) {
    setOpenGroups((previous) => {
      const next = new Set(previous);
      if (next.has(key)) {
        next.delete(key);
      } else {
        next.add(key);
      }
      return next;
    });
  }

  /**
   * D39: what this group's name opens, or nothing when there is no page for it.
   *
   * The href is the same one a bookmark would carry (`groupHref`), and the click
   * goes through the app's own navigation so Back returns to this month. A row
   * with no page keeps a plain name rather than a link that would 404.
   *
   * D71: every volume group has a page — D24's unlisted volume is addressed by the
   * ComicVine id its negative key holds — so the row is a link whenever the server
   * named a volume, whether or not a navigation callback came with it.
   */
  /**
   * D188: what a series block's label opens. A block is a series, so its page is the
   * volume's — the same `#/volumes/<id>` a volume group's row opens — and the click
   * goes through the app's own navigation so Back returns to this month.
   */
  function seriesLink(block: SeriesBlock): LinkTo | undefined {
    const href = seriesBlockHref(block);
    if (href === null) return undefined;
    const volumeId = block.cvVolumeId as number;
    return {
      href,
      ...(onOpenVolume ? { onOpen: () => onOpenVolume(volumeId) } : {}),
    };
  }

  function linkFor(group: HistoryGroup): LinkTo | undefined {
    const href = groupHref(group);
    if (href === null) return undefined;
    if (group.kind === "volume") {
      const volumeId = group.cv_volume_id;
      if (volumeId == null) return undefined;
      return {
        href,
        ...(onOpenVolume ? { onOpen: () => onOpenVolume(volumeId) } : {}),
      };
    }
    if (!onOpenEditions) return undefined;
    return {
      href,
      onOpen: () =>
        onOpenEditions({
          kind: group.custom ? "custom" : "edition",
          id: group.id,
        }),
    };
  }

  return (
    <section data-view-panel="history">
      <PageHeader
        title="History"
        // D57a: no counts row — the figure strip states the same numbers. The strip's
        // first figure says *all time*, which is what this page counts: every mark,
        // including the ones on issues outside the shelf (Library's `Read on the
        // shelf` counts only those inside it).
        actions={
          // D45: the app's own glyph, and the label only where there is room for it.
          // The accessible name is the label's words either way, so a phone reader
          // hears "Export CSV" and not "link".
          <a
            href={historyExportUrl()}
            download
            aria-label="Export CSV"
            className={`${buttonSecondary} inline-flex shrink-0 items-center gap-1.5`}
          >
            <IoDownloadOutline aria-hidden="true" className="h-4 w-4" />
            <span className="hidden md:inline">Export CSV</span>
          </a>
        }
      />

      {data ? (
        <div className="mb-6">
          <FigureStrip
            items={[
              {
                value: data.total_issues.toLocaleString("en-GB"),
                label: "Read",
                title: "Read all time",
              },
              { value: String(data.month_count), label: "Months" },
              {
                value: busiest ? busiest.issue_count.toLocaleString("en-GB") : "—",
                label: "Busiest",
                // D163b: the month the one-word label had to drop, as the tooltip.
                title: busiest
                  ? `Busiest month, ${monthTitle(busiest.month)}`
                  : "Busiest month",
              },
            ]}
          />
        </div>
      ) : null}

      {/* D201: the missing-cv section sits above the months and hides entirely at
          zero — nothing missing, nothing to say, nothing to remember. */}
      {missingCv && missingCv.count > 0 ? (
        <MissingCvSection
          data={missingCv}
          onOpenIssue={onOpenIssue}
          onChanged={reloadMissingCv}
          show={show}
        />
      ) : null}

      {error ? (
        <p role="alert" className="mb-4 text-sm text-rose-400">
          {error}
        </p>
      ) : null}

      {/* D59: the master list's first paint is rows of the shape the months take. */}
      {!data && !error ? (
        <GridSkeleton
          count={5}
          ratio="22 / 3"
          className="mb-4 grid grid-cols-1 gap-2"
          label="Loading history"
        />
      ) : null}

      {data && months.length === 0 && !error ? (
        <EmptyState>
          Nothing read yet — mark an issue read and its month appears here.
        </EmptyState>
      ) : null}

      {months.map((month) => {
        const open = openMonths.includes(month.month);
        return (
          <MonthAccordion
            key={month.month}
            title={monthTitle(month.month)}
            issueCount={month.issue_count}
            groupCount={month.group_count}
            days={monthDays(month)}
            open={open}
            onToggle={() => chooseMonth(month.month)}
          >
            <ul className="list-none p-0">
              {month.groups.map((group) => {
                const key = `${month.month}:${groupKey(group)}`;
                const name = group.display_title ?? group.label;
                const blocks = seriesBlocks(group);
                return (
                  <VolumeGroupRow
                    key={key}
                    name={name}
                    meta={
                      group.kind === "edition"
                        ? [group.subtitle, pluralise(group.issue_count, "issue")]
                            .filter(Boolean)
                            .join(" · ")
                        : pluralise(group.issue_count, "issue")
                    }
                    cover={group.cover}
                    label={groupKindLabel(group)}
                    count={group.issue_count}
                    link={linkFor(group)}
                    open={openGroups.has(key)}
                    onToggle={() => toggleGroup(key)}
                    action={
                      wide ? (
                        <ReadViaMenu
                          month={month.month}
                          group={groupKey(group)}
                          canClear={group.kind === "edition"}
                          onChanged={reload}
                          show={show}
                          // D212d: the desktop row clips too. This menu sits in the row's
                          // head, which is inside `Collapse`'s `overflow-hidden` body — so
                          // the picker under the last group of a month was cut off at the
                          // month's own box and the Set button could not be clicked. D162
                          // fixed exactly this below `md`; the wide branch was simply left
                          // unported. A body portal is the one placement no ancestor clips.
                          portal
                        />
                      ) : undefined
                    }
                    attrs={{
                      "data-history-group": groupKey(group),
                      "data-history-custom": group.custom ? "true" : "false",
                      "data-history-label": name,
                    }}
                  >
                    {wide ? null : (
                      <div className="mb-2 flex" data-row-action-body>
                        <ReadViaMenu
                          month={month.month}
                          group={groupKey(group)}
                          canClear={group.kind === "edition"}
                          onChanged={reload}
                          show={show}
                          portal
                        />
                      </div>
                    )}
                    {blocks.length > 1 ? (
                      blocks.map((block) => (
                        <div key={block.series} className="mb-2 last:mb-0">
                          {/* D188: the series name is a link to its volume page — the
                              same address a volume group's row opens (D39/D71) — so a
                              block names something a reader can go and read. */}
                          {seriesLink(block) === undefined ? (
                            <div className={uppercaseLabel}>{block.series}</div>
                          ) : (
                            <EntityLink
                              link={seriesLink(block)!}
                              data-history-series={block.series}
                              className={`${uppercaseLabel} transition-colors hover:text-body hover:underline hover:underline-offset-4`}
                            >
                              {block.series}
                            </EntityLink>
                          )}
                          <IssuePillList
                            issues={block.issues.map((issue) => ({
                              number: issue.issue_number,
                              read: true,
                              title: readTitle(issue.read_at),
                              attrs: {
                                "data-history-issue": String(issue.canonical_issue_id),
                              },
                              link: onOpenIssue
                                ? {
                                    href: issueHref(issue.canonical_issue_id),
                                    onOpen: () => onOpenIssue(issue.canonical_issue_id),
                                  }
                                : undefined,
                            }))}
                          />
                        </div>
                      ))
                    ) : (
                      <IssuePillList issues={pills(group, onOpenIssue)} />
                    )}
                  </VolumeGroupRow>
                );
              })}
            </ul>
          </MonthAccordion>
        );
      })}

      <Toast toast={toast} />
    </section>
  );
}
