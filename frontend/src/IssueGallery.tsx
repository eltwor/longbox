import { useEffect, useMemo, useRef, useState } from "react";
import { IoSearchOutline } from "react-icons/io5";
import {
  fetchLibrary, fetchLibraryGallery, markIssueRead, unmarkIssueRead, type ReadState,
} from "./api";
import { EmptyState } from "./components/ui/EmptyState";
import { issueHref } from "./components/ui/EntityLink";
import { GridSkeleton } from "./components/ui/GridSkeleton";
import { IssueGridCard } from "./components/ui/IssueScroller";
import { Pagination } from "./components/ui/Pagination";
import { filterSelect, input, pageTitle, volumeGrid } from "./components/ui/kit";
import { firstScreenPriority } from "./lib/covers";
import { errorMessage } from "./lib/errors";
import { pageCount, pageSlice } from "./lib/library";
import { displayNumber } from "./lib/pills";
import { pluralise } from "./lib/text";
import { currentParams, syncParams } from "./router";
import type { LibraryIssue } from "./types";

const SIZE = 48;

export function IssueGallery({ onOpen, onReadChange }: {
  onOpen: (id: number) => void;
  onReadChange: (state: ReadState) => void;
}) {
  const [issues, setIssues] = useState<LibraryIssue[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(new Set<number>());
  const results = useRef<HTMLUListElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const params = currentParams();
  const query = params.q ?? "";
  const filter = params.state === "read" || params.state === "unread" ? params.state : "all";

  useEffect(() => {
    let live = true;
    // The full library also contains hidden runs and issues without a series.
    // The gallery is the authority for which series belong on the visible shelf.
    Promise.all([fetchLibrary(), fetchLibraryGallery()]).then(([library, gallery]) => {
      if (!live) return;
      const visible = new Set(gallery.volumes.map((volume) => volume.canonical_series_id));
      setIssues(library.issues.filter((issue) =>
        issue.canonical_series_id !== null && visible.has(issue.canonical_series_id),
      ));
    }).catch((reason) => { if (live) setError(errorMessage(reason)); });
    return () => { live = false; };
  }, []);

  const matches = useMemo(() => {
    const words = query.toLowerCase().trim().split(/\s+/);
    return (issues ?? []).filter((issue) => {
      const text = `${issue.series_name} #${displayNumber(issue.issue_number)} ${issue.title}`.toLowerCase();
      return words.every((word) => text.includes(word));
    });
  }, [issues, query]);
  const read = matches.filter((issue) => issue.read).length;
  const shown = filter === "all" ? matches : matches.filter((issue) => issue.read === (filter === "read"));
  const pages = pageCount(shown.length, SIZE);
  const page = Math.min(pages, Math.max(1, Math.trunc(Number(params.page)) || 1));

  async function toggle(id: number, next: boolean) {
    if (busy.has(id)) return;
    const mark = document.activeElement;
    setBusy((old) => new Set(old).add(id));
    setError(null);
    try {
      const state = await (next ? markIssueRead(id) : unmarkIssueRead(id));
      onReadChange(state);
      setIssues((old) => old?.map((row) => row.canonical_issue_id === id ? { ...row, ...state } : row) ?? null);
      // A filtered-out card takes its button with it. Restore focus near that position.
      const host = results.current;
      if (host && mark && host.contains(mark)) {
        const index = Array.from(host.querySelectorAll("[data-read-toggle]")).indexOf(mark);
        if (index < 0) return;
        requestAnimationFrame(() => {
          if (mark.isConnected || document.activeElement !== document.body) return;
          const remaining = results.current?.querySelectorAll<HTMLButtonElement>("[data-read-toggle]");
          const replacement = remaining?.[Math.min(index, remaining.length - 1)];
          (replacement ?? search.current)?.focus();
        });
      }
    } catch (reason) {
      setError(errorMessage(reason));
    } finally {
      setBusy((old) => {
        const ids = new Set(old);
        ids.delete(id);
        return ids;
      });
    }
  }

  return (
    <section data-view-panel="issues">
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <h1 className={pageTitle}>Issues</h1>
        <div className="flex w-full min-w-0 items-center gap-2 @min-[38rem]:w-auto">
          <label className="relative min-w-0 flex-1 @min-[38rem]:w-64 @min-[38rem]:flex-none">
            <IoSearchOutline aria-hidden="true" className="absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted" />
            <input ref={search} type="search" aria-label="Search issues" placeholder="Series, title or #"
              className={`${input} w-full pl-9`} value={query}
              onChange={(event) => syncParams({ q: event.target.value, page: "" }, "/issues")} />
          </label>
          <select aria-label="Read status" className={`${filterSelect} max-w-[48%]`} value={filter}
            onChange={(event) => syncParams({ state: event.target.value, page: "" }, "/issues")}>
            <option value="all">All ({matches.length})</option>
            <option value="unread">Unread ({matches.length - read})</option>
            <option value="read">Read ({read})</option>
          </select>
        </div>
      </div>
      {error && <p role="alert" className="mb-4 text-sm text-rose-400">{error}</p>}
      {!issues && !error && <GridSkeleton count={12} className={volumeGrid} />}
      {issues && <span role="status" className="sr-only">{pluralise(shown.length, "issue")}</span>}
      {issues && !shown.length && <EmptyState>No issues match this view.</EmptyState>}
      <ul ref={results} data-issue-grid className={volumeGrid} aria-label={pluralise(shown.length, "issue")}>
        {pageSlice(shown, page, SIZE).map((issue, index) => {
          const id = issue.canonical_issue_id;
          return (
            <li key={id} data-gallery-issue={id}>
              <IssueGridCard
                volumeName={issue.series_name}
                number={issue.issue_number}
                title={issue.title}
                cover={issue.cover_url}
                coverPriority={firstScreenPriority(index)}
                read={issue.read}
                busy={busy.has(id)}
                onToggleRead={(next) => void toggle(id, next)}
                href={issueHref(id)}
                onOpen={() => onOpen(id)}
              />
            </li>
          );
        })}
      </ul>
      {pages > 1 && <Pagination page={page} pageCount={pages}
        onPage={(value) => syncParams({ page: String(value) }, "/issues")} />}
    </section>
  );
}
