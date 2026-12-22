/**
 * D8's Browse tab: the derived catalogue, search-first.
 *
 * Each row carries the facts the five-column table used to: the title C2
 * derives, the year, how many issues the book has, how many of those the shelf
 * holds, and the Own toggle. D78 splits the row into two lines — the facts on
 * the first, the whole title wrapping on the second — because a long title in
 * the table's first column was unreadable at the panel's width. The toggle is
 * the second place ownership can be changed, which is exactly what the
 * milestone's done-check asks for.
 *
 * It never dumps the list: on arrival there is no query and no filter, so the
 * page says what it needs instead of paging 8,587 rows at a reader who has not
 * asked for any of them.
 */
import { useEffect, useRef, useState } from "react";

import {
  fetchEditions,
  type EditionItem,
  type EditionsPage,
} from "./api";
import { EmptyState } from "./components/ui/EmptyState";
import { KindBadge } from "./components/ui/KindBadge";
import { Pagination } from "./components/ui/Pagination";
import { OwnedToggle } from "./OwnedToggle";
import {
  initials,
  input,
  monoMuted,
} from "./components/ui/kit";
import { intent } from "./lib/cache";
import { warmCovers } from "./lib/covers";
import { browseReady } from "./lib/editions";
import { errorMessage } from "./lib/errors";
import { displayNumber } from "./lib/pills";
import { buttonSecondary } from "./components/ui/kit";
import { FadeImage } from "./components/ui/FadeImage";
import { GridSkeleton } from "./components/ui/GridSkeleton";
import { ResultsSwap } from "./components/ui/ResultsSwap";
import { EditionPane } from "./components/ui/EditionPane";
import type { LibraryIssue } from "./types";

const PAGE_SIZE = 50;

export type BrowseKind = "collections" | "singles" | "all";

const COLLECTION_PARAM: Record<BrowseKind, "all" | "only" | "exclude"> = {
  collections: "only",
  singles: "exclude",
  all: "all",
};


export function BrowseEditions({
  query,
  onQuery,
  kind,
  onKind,
  page,
  onPage,
  onToggleOwned,
  showToast,
  revision,
  selected,
  onSelect,
  issues,
  onNeedShelf,
  shelfError,
  kindWords,
  onOpenVolume,
  onOpenIssue,
  onChanged,
  onKindChanged,
  onForked,
}: {
  query: string;
  onQuery: (value: string) => void;
  kind: BrowseKind;
  onKind: (value: BrowseKind) => void;
  page: number;
  onPage: (value: number) => void;
  onToggleOwned: (
    kind: "edition" | "custom",
    id: number,
    owned: boolean,
  ) => Promise<boolean>;
  showToast: (kind: "success" | "error", message: string) => void;
  /** Bumped by the page when a write elsewhere changed an Own flag. */
  revision: number;
  /**
   * D36: the book a `?ed=` link named. Browse narrows the list to exactly that
   * book and marks the row selected.
   */
  selected: { kind: "edition" | "custom"; id: number } | null;
  /**
   * D204: what the row's title button calls — the same selection the Owned tab's
   * rows make, so `ed=<id>` lands in the URL and the book's full pane opens
   * under the narrowed list. `null` closes the pane.
   */
  onSelect?: (value: { kind: "edition" | "custom"; id: number } | null) => void;
  /** The pane's picker needs the shelf and the openers; `null` while it loads (P1). */
  issues: LibraryIssue[] | null;
  /** P1: ask the page for the shelf when the picker's filter needs it. */
  onNeedShelf?: () => void;
  /** P1: what the shelf read failed with, so the picker can say so. */
  shelfError?: string | null;
  kindWords: string[];
  onOpenVolume?: (cvVolumeId: number) => void;
  onOpenIssue?: (canonicalIssueId: number) => void;
  onChanged: () => Promise<void> | void;
  onKindChanged?: () => void;
  /** A fork is a custom book: the page moves to the Owned tab to show it. */
  onForked?: (customId: number) => void;
}) {
  const [data, setData] = useState<EditionsPage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [pending, setPending] = useState(false);
  const [applied, setApplied] = useState(query.trim());
  const appliedRef = useRef(query.trim());

  // Typing is a server-side substring match, so one request per keystroke is
  // waste: 250ms of quiet, then back to page one.
  useEffect(() => {
    const timer = setTimeout(() => {
      const next = query.trim();
      if (next === appliedRef.current) return;
      appliedRef.current = next;
      setApplied(next);
      onPage(1);
    }, 250);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query]);

  // A selection names one book, so the search and the kind filter step aside.
  const onlyId = selected !== null && selected.kind === "edition" ? selected.id : null;
  const ready = browseReady(applied, kind) || onlyId !== null;

  useEffect(() => {
    if (!ready) {
      setData(null);
      setPending(false);
      return;
    }
    let cancelled = false;
    // D59: the list below stays mounted while this runs; the wrapper dims it once the
    // wait has lasted longer than a flicker.
    setPending(true);
    fetchEditions(page, PAGE_SIZE, applied, COLLECTION_PARAM[kind], onlyId)
      .then((payload) => {
        if (!cancelled) {
          setData(payload);
          setError(null);
          // D52: page N+1 is one click away, so ask for it behind this page's paint.
          if (page * PAGE_SIZE < payload.total) {
            // D199: the data AND the covers of page N+1, so a click finds both on
            // disk. `warmCovers` dedupes, so a second rest costs nothing.
            intent(() =>
              fetchEditions(page + 1, PAGE_SIZE, applied, COLLECTION_PARAM[kind], onlyId)
                .then((next) => {
                  warmCovers(next.items.map((item) => item.cover_url));
                })
                .catch(() => undefined),
            );
          }
        }
      })
      .catch((reason: unknown) => {
        if (!cancelled) setError(errorMessage(reason));
      })
      .finally(() => {
        if (!cancelled) setPending(false);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [applied, kind, page, ready, revision, onlyId]);

  async function toggle(item: EditionItem) {
    setBusyId(item.canonical_edition_id);
    try {
      // The write is the page's business: it owns the header's owned count too.
      const ok = await onToggleOwned(
        "edition",
        item.canonical_edition_id,
        !item.owned,
      );
      if (!ok) return;
      setData((previous) =>
        previous === null
          ? previous
          : {
              ...previous,
              items: previous.items.map((row) =>
                row.canonical_edition_id === item.canonical_edition_id
                  ? { ...row, owned: !item.owned }
                  : row,
              ),
            },
      );
      showToast(
        "success",
        !item.owned ? "Edition marked owned" : "Edition unmarked",
      );
    } finally {
      setBusyId(null);
    }
  }

  const total = data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  /**
   * D199: page N+1's data *and* covers, for a rest or a focus on Next.
   *
   * D52 already asks for the next page behind this one's paint; this is the same read
   * put in front of the reader's own click, with the covers warmed beside it so the
   * page that arrives does not arrive in pieces either. The store dedupes, so a rest, a
   * focus and the post-paint warm cost one read between them.
   */
  const warmNextPage = (): void => {
    if (!ready || page >= pages) return;
    intent(() =>
      fetchEditions(page + 1, PAGE_SIZE, applied, COLLECTION_PARAM[kind], onlyId)
        .then((next) => {
          warmCovers(next.items.map((item) => item.cover_url));
        })
        .catch(() => undefined),
    );
  };

  return (
    <div data-browse-editions>
      <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-center">
        <label htmlFor="edition-search" className="sr-only">
          Search editions
        </label>
        <input
          id="edition-search"
          type="text"
          value={query}
          onChange={(event) => {
            // A keystroke is the reader searching again, so a chosen book steps
            // aside on the first character typed — not after the debounce. Without
            // this the selection outlived the query: `onlyId` still narrowed the
            // read, so the box typed into a one-row list and "Back to results" was
            // the only way back.
            if (selected !== null) onSelect?.(null);
            onQuery(event.target.value);
          }}
          placeholder="Search editions…"
          className={`${input} w-full sm:w-96`}
        />
        <label htmlFor="edition-kind" className="sr-only">
          Kind of edition
        </label>
        <select
          id="edition-kind"
          value={kind}
          onChange={(event) => {
            onKind(event.target.value as BrowseKind);
            onPage(1);
          }}
          className={`${input}`}
        >
          <option value="collections">Collections</option>
          <option value="singles">Single issues</option>
          <option value="all">All kinds</option>
        </select>
      </div>

      {error ? (
        <p role="alert" className="mb-4 text-sm text-rose-400">
          {error}
        </p>
      ) : null}

      {!ready ? (
        <div data-browse-empty>
          <EmptyState>
            Search editions by name, or change the kind, to browse the catalogue.
          </EmptyState>
        </div>
      ) : !data ? (
        <GridSkeleton
          count={8}
          ratio="16 / 3"
          className="grid grid-cols-1 gap-2"
          label="Loading editions"
        />
      ) : data.items.length === 0 ? (
        <EmptyState>No edition matches.</EmptyState>
      ) : (
        <ResultsSwap pending={pending} shown surface="editions">
          <>
            <div className="overflow-hidden rounded-xl border border-line">
              {/* D78: two lines per row — the thumb, the kind word and the
                  counts on the first, the whole title wrapping on the second.
                  A five-column table cannot give the title a line of its own,
                  and a long one ("Robin: Tim Drake Compendium Vol. 1") came out
                  unreadable at the panel's width. */}
              <ul>
                {data.items.map((item) => (
                  <li
                    key={item.canonical_edition_id}
                    data-edition-row={item.canonical_edition_id}
                    data-selected={item.canonical_edition_id === onlyId}
                    aria-selected={item.canonical_edition_id === onlyId}
                    aria-current={
                      item.canonical_edition_id === onlyId ? "true" : undefined
                    }
                    className={`border-t border-line px-3 py-2 first:border-t-0 ${
                      item.canonical_edition_id === onlyId ? "bg-raised" : ""
                    }`}
                  >
                    <div className="flex items-center gap-2.5">
                      {/* D37: the cover sits here, with the pattern-11 monogram
                          when the book has no picture. */}
                      {item.cover_url ? (
                        <FadeImage
                          src={item.cover_url}
                          imageAttrs={{ "data-edition-cover": "true" }}
                          className="h-[39px] w-[26px] shrink-0 rounded"
                        />
                      ) : (
                        <span
                          aria-hidden="true"
                          data-cover-monogram="true"
                          className="flex h-[39px] w-[26px] shrink-0 items-end justify-center rounded bg-raised pb-0.5 text-[0.5rem] font-semibold leading-none tracking-wide text-muted"
                        >
                          {initials(item.display_title)}
                        </span>
                      )}
                      <KindBadge label={item.kind_label} />
                      <span className={`min-w-0 flex-1 ${monoMuted}`}>
                        {item.year ?? "—"} · {item.issue_count} issues · {item.shelf_issue_count} on
                        shelf
                      </span>
                      <OwnedToggle
                        editionId={item.canonical_edition_id}
                        owned={item.owned}
                        busy={busyId === item.canonical_edition_id}
                        onToggle={() => void toggle(item)}
                      />
                    </div>
                    {/* D204: the title is the navigation control — a button
                        styled as the title text, so clicking it sets
                        `ed=<id>` and opens the book's full pane under
                        the narrowed list. The Own toggle beside it is
                        untouched and never navigates. */}
                    <button
                      type="button"
                      data-edition-title="true"
                      onClick={() =>
                        onSelect?.({
                          kind: "edition",
                          id: item.canonical_edition_id,
                        })
                      }
                      className="mt-1.5 block w-full break-words text-left text-sm text-body transition-colors hover:text-accent hover:underline hover:underline-offset-4"
                      title={item.subtitle}
                    >
                      {item.display_title}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
            <Pagination
              page={data.page}
              pageCount={pages}
              onPage={onPage}
              // D199: the same read D52 already runs after the paint, now also
              // triggered by a rest or a focus on Next — and it warms the covers too.
              prefetchNext={warmNextPage}
            />
            {/* A selected book opens its full pane — the same EditionPane the
                Owned tab and a shared `?ed=` link open — under the narrowed list,
                so a Browse click lands on the book's page, not a read-only
                snippet. A `?ed=` deep link arrives here open. */}
            {onlyId !== null ? (
              <section
                data-browse-pane={onlyId}
                className="mt-4"
                aria-label="The selected edition"
              >
                <div className="mb-2">
                  <button
                    type="button"
                    data-browse-pane-close="true"
                    onClick={() => onSelect?.(null)}
                    className={buttonSecondary}
                  >
                    Back to results
                  </button>
                </div>
                <EditionPane
                  selected={{ kind: "edition", id: onlyId }}
                  onOpenVolume={onOpenVolume}
                  onOpenIssue={onOpenIssue}
                  issues={issues}
                  onNeedShelf={onNeedShelf}
                  shelfError={shelfError}
                  kindWords={kindWords}
                  onToggleOwned={onToggleOwned}
                  onChanged={onChanged}
                  onKindChanged={onKindChanged}
                  showToast={showToast}
                  onForked={onForked}
                />
              </section>
            ) : null}
          </>
        </ResultsSwap>
      )}
    </div>
  );
}
