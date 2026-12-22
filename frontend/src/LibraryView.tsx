import { useEffect, useMemo, useRef, useState } from "react";
import {
  IoSearchOutline,
  IoLayersOutline,
  IoRefreshOutline,
} from "react-icons/io5";

import {
  createList,
  createListGroup,
  deleteList,
  deleteListGroup,
  deepFetchReads,
  fetchLibraryGallery,
  fetchList,
  fetchQueuedIssueLists,
  forgetLibrary,
  markIssueRead,
  moveListGroupMembers,
  refreshVolumes,
  removeIssueFromList,
  removeIssuesFromList,
  renameList,
  renameListGroup,
  reorderList,
  setSeriesFavourite,
  unmarkIssueRead,
  type GalleryData,
  type GalleryVolume,
  type GalleryList,
  type ListDetail,
  type FetchJobState,
  type QueuedVolume,
} from "./api";
import { Chip } from "./components/ui/Chip";
import { ChipOverflow } from "./components/ui/ChipOverflow";
import { CoverEditor } from "./components/ui/CoverEditor";
import { EmptyState } from "./components/ui/EmptyState";
import { volumeHref } from "./components/ui/EntityLink";
import { FavouriteStar } from "./components/ui/FavouriteStar";
import { FetchProgress } from "./components/ui/FetchProgress";
import { ActionsMenu } from "./components/ui/ActionsMenu";
import { JobTrack, jobFailureClass } from "./components/ui/JobTrack";
import { Pagination } from "./components/ui/Pagination";
import { LibrarySections } from "./AppNavigation";
import { TabPanel } from "./components/ui/Tabs";
import { VolumeCard } from "./components/ui/VolumeCard";
import { NextReleasePill } from "./components/ui/NextReleasePill";
import { errorMessage } from "./lib/errors";
import { useLastDefined } from "./lib/presence";
import { Toast as ToastBanner } from "./Toast";
import {
  buttonSecondary,
  filterSelect,
  volumeGrid,
  pageTitle,
  input as inputClass,
  mono,
  stateBadge,
} from "./components/ui/kit";
import { firstScreenPriority, warmCovers } from "./lib/covers";
import { changedFigures, watchFetch } from "./lib/fetches";
import { durationMs } from "./lib/motion";
import {
  PAGE_SIZE,
  TABS,
  TAB_LABELS,
  cardFooter,
  deepFetchMessage,
  filterVolumes,
  newOnComicVine,
  nextReleasePill,
  orderForTab,
  orderVolumes,
  pageCount,
  pageSlice,
  queueFetchMessage,
  refreshMessage,
  statsLine,
  tabCounts,
  type Tab,
  volumeYear,
} from "./lib/library";
import { pluralise, thousands } from "./lib/text";
import { ListAddFlow } from "./components/ui/ListAddFlow";
import { ListsPane } from "./ListsPane";
import { Modal, ConfirmModal } from "./Modal";
import { currentParams, syncParams, type RouteParams } from "./router";

function isTab(value: string | undefined): value is Tab {
  return value !== undefined && (TABS as readonly string[]).includes(value);
}

/**
 * The Library (D3): a gallery of volumes, not a table of issues.
 *
 * Nothing here decides a status. `finished`, `caught_up` and `partial` arrive
 * already decided from `/library/gallery`, which derives them in SQL from the
 * read counts and GCD's currency flag; the tabs only ask each volume whether its
 * flag is set, which is what `lib/library.ts` holds and tests. The page keeps the
 * tab, the tag and the page number in the URL, so a filtered shelf is a bookmark.
 */
export function LibraryView({
  onOpenVolume, go,
}: {
  go: (path: string, params?: RouteParams) => void;
  onOpenVolume: (cvVolumeId: number) => void;
}) {
  const params = currentParams();
  const [data, setData] = useState<GalleryData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>(() => (isTab(params.tab) ? params.tab : "all"));
  const [tag, setTag] = useState<string | null>(() => params.tag ?? null);
  const [query, setQuery] = useState("");
  const search = useRef<HTMLInputElement>(null);
  const [page, setPage] = useState(() => Number(params.page ?? "1") || 1);
  const [busy, setBusy] = useState<number | null>(null);
  const [listName, setListName] = useState("");
  const [listBusy, setListBusy] = useState(false);
  //: D150: the refusal the inline "New list" input shows (a 409, in the server's words).
  const [createError, setCreateError] = useState<string | null>(null);
  //: D150: the open list is the address's — `#/library?tab=lists&list=<id>` — so a
  //: reload and a phone's Back both land on the pane the reader left.
  const [openListId, setOpenListId] = useState<number | null>(() =>
    Number(params.list ?? "") || null,
  );
  const [detail, setDetail] = useState<ListDetail | null>(null);
  const [detailBusy, setDetailBusy] = useState(false);
  //: D150: the D139 add pane, behind the one dialog the Lists tab opens (D151 replaces it).
  const [addOpen, setAddOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState<GalleryList | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [fetchingReads, setFetchingReads] = useState(false);
  // D43: the pass runs on the server now, so the button follows its counters.
  const [readJob, setReadJob] = useState<FetchJobState | null>(null);
  // D62: the Refresh button gets the same live track, so both jobs say how far along
  // they are instead of only that they are happening.
  const [refreshJob, setRefreshJob] = useState<FetchJobState | null>(null);
  // D123: the plan the refresh answered, kept on screen. The refresh finds the
  // volumes whose lists differ and cannot fetch them; this is what it found, and the
  // button under it is how a reader carries it out.
  const [queued, setQueued] = useState<QueuedVolume[]>([]);
  const [draining, setDraining] = useState(false);
  const [queueJob, setQueueJob] = useState<FetchJobState | null>(null);
  // D62: a finished job pulses the figures it moved, and a failed one keeps the rose.
  const [pulseLabels, setPulseLabels] = useState<string[]>([]);
  const [jobFailed, setJobFailed] = useState<"reads" | "refresh" | "queue" | null>(
    null,
  );
  const pulseTimer = useRef<number | null>(null);
  /** D62: one `slow` beat for the pulse and for the rose, from the same token. */
  const SLOW_MS = durationMs("slow");
  const [toast, setToast] = useState<string | null>(null);
  // D60: a modal leaving renders its own content one last time, so the exit is not a
  // blank panel. The held value is the last non-null one the state had.
  const shownDetail = useLastDefined(detail);
  const shownDelete = useLastDefined(confirmDelete);
  const toastState = useMemo(
    () => (toast ? { kind: "success" as const, message: toast } : null),
    [toast],
  );

  function load(): Promise<GalleryData> {
    return fetchLibraryGallery().then((payload) => {
      setData(payload);
      setError(null);
      return payload;
    });
  }

  /**
   * D166: reload the gallery the pass just changed, not the one cached before it.
   *
   * `load()` reads through the client cache, which serves the body it already has and
   * revalidates behind — right for a navigation, wrong here: the answer a pass deserves
   * is the one from after it, and the stale one carries the old count and the status
   * word ("Caught up") the owner reported still standing after a fetched volume had
   * grown. Forgetting the Library's bodies first makes this read the pass's own.
   */
  function reload(): Promise<GalleryData> {
    forgetLibrary();
    return load();
  }

  useEffect(() => {
    let live = true;
    fetchLibraryGallery()
      .then((payload) => {
        if (!live) return;
        setData(payload);
        setError(null);
      })
      .catch((reason: unknown) => {
        if (live) setError(errorMessage(reason));
      });
    return () => {
      live = false;
    };
  }, []);

  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(null), 2000);
    return () => clearTimeout(timer);
  }, [toast]);

  // D150: an address can name a list, and a reload has no other way to open it.
  useEffect(() => {
    if (openListId === null || detail?.id === openListId) return;
    let live = true;
    setDetailBusy(true);
    fetchList(openListId)
      .then((payload) => {
        if (live) setDetail(payload);
      })
      .catch((reason: unknown) => {
        if (!live) return;
        setError(errorMessage(reason));
        setOpenListId(null);
      })
      .finally(() => {
        if (live) setDetailBusy(false);
      });
    return () => {
      live = false;
    };
  }, [openListId, detail?.id]);

  const volumes = useMemo(() => orderVolumes(data?.volumes ?? []), [data]);
  const counts = useMemo(
    () => tabCounts(volumes, tag, query),
    [volumes, tag, query],
  );
  // D231: Caught up leads with the nearest next release; every other tab is the wall.
  const showing = useMemo(
    () => filterVolumes(orderForTab(volumes, tab), { tab, tag, query }),
    [volumes, tab, tag, query],
  );
  const stats = statsLine(showing);
  // Only a filtered shelf needs a second set of counts.
  const filtered = tab !== "all" || tag !== null || query.trim() !== "";
  const pages = pageCount(showing.length);
  const current = Math.min(Math.max(1, page), pages);
  const cards = pageSlice(showing, current);

  // Search and filters apply only to volumes.
  const volumeTab = tab !== "lists";

  function writeParams(next: { tab?: Tab; tag?: string | null; page?: number }) {
    const chosen = {
      tab: next.tab ?? tab,
      tag: next.tag === undefined ? tag : next.tag,
      page: next.page ?? page,
    };
    syncParams(
      {
        tab: chosen.tab === "all" ? "" : chosen.tab,
        tag: chosen.tag ?? "",
        page: chosen.page > 1 ? String(chosen.page) : "",
        // D150: the open list is part of the address, and only the Lists tab has one.
        list: chosen.tab === "lists" && openListId !== null ? String(openListId) : "",
      },
      "/library",
    );
  }

  function chooseTab(value: Tab) {
    setTab(value);
    setPage(1);
    if (value !== "lists") {
      setOpenListId(null);
      setDetail(null);
      setAddOpen(false);
    }
    writeParams({ tab: value, page: 1 });
  }

  function chooseTag(value: string | null) {
    setTag(value);
    setPage(1);
    writeParams({ tab, tag: value, page: 1 });
  }

  function choosePage(value: number) {
    setPage(value);
    writeParams({ tab, tag, page: value });
  }

  async function refresh(): Promise<void> {
    try {
      await load();
    } catch (reason) {
      setError(errorMessage(reason));
    }
  }

  async function toggleFavourite(volume: GalleryVolume) {
    setBusy(volume.canonical_series_id);
    try {
      const state = await setSeriesFavourite(volume.canonical_series_id, !volume.favourite);
      // One refetch, never a hand-patched card: the tab counts come from the row
      // the server now holds.
      await refresh();
      setToast(state.favourite ? "Added to favourites" : "Removed from favourites");
    } catch (reason) {
      setError(errorMessage(reason));
    } finally {
      setBusy(null);
    }
  }

  /**
   * D62: the three numbers the strip states, as labels — the same labels, so a pulse and
   * a figure cannot name different things.
   */
  function figureMap(payload: GalleryData | null): Record<string, string> {
    return {
      Volumes: thousands(payload?.volumes.length ?? 0),
      Issues: thousands(payload?.total_issues ?? 0),
      Read: thousands(payload?.total_read ?? 0),
    };
  }

  function pulseFor(before: Record<string, string>, after: Record<string, string>) {
    const moved = changedFigures(before, after);
    if (moved.length === 0) return;
    if (pulseTimer.current !== null) window.clearTimeout(pulseTimer.current);
    setPulseLabels(moved);
    pulseTimer.current = window.setTimeout(() => {
      setPulseLabels([]);
      pulseTimer.current = null;
    }, SLOW_MS);
  }

  function flashFailure(which: "reads" | "refresh" | "queue") {
    setJobFailed(which);
    window.setTimeout(() => setJobFailed(null), SLOW_MS);
  }

  // D11: the M9 queue from the page. Only the volumes GCD still calls current,
  // inside the rolling hour, and a refusal comes back as a sentence, not an error.
  async function refreshOngoing() {
    if (refreshing) return;
    setError(null);
    setRefreshing(true);
    setRefreshJob(null);
    const before = figureMap(data);
    try {
      const plan = await refreshVolumes("current");
      setToast(refreshMessage(plan));
      setQueued(plan.queue ?? []);
      if (plan.queued) {
        const job = await watchFetch(setRefreshJob);
        const payload = await reload();
        pulseFor(before, figureMap(payload));
        if (job?.state === "failed") {
          setError(`Refresh stopped: ${job.reason ?? "the pass failed"}`);
          flashFailure("refresh");
        }
      }
    } catch (reason) {
      setError(errorMessage(reason));
      flashFailure("refresh");
    } finally {
      setRefreshing(false);
      setRefreshJob(null);
    }
  }

  // D123: the explicit drain. The refresh only counts; this pulls the lists it
  // counted, one job for the whole queue, and then reloads — which is the point,
  // because the badges move only once the issues are stored and canonicalized.
  async function drainQueue() {
    if (draining) return;
    setError(null);
    setDraining(true);
    setQueueJob(null);
    const before = figureMap(data);
    try {
      const plan = await fetchQueuedIssueLists();
      // The wording lives in one place: the queued case and the refusal are the same
      // sentence, and writing the plural twice is how the two drift apart.
      setToast(queueFetchMessage(plan));
      if (!plan.queued) return;
      const job = await watchFetch(setQueueJob);
      const payload = await reload();
      pulseFor(before, figureMap(payload));
      // The queue was answered: every list in it was pulled (or the pass said why
      // not, which the toast carries). The next refresh finds what is left.
      setQueued([]);
      if (job && job.state === "failed") {
        setError(`Fetch stopped: ${job.reason ?? "the pass failed"}`);
        flashFailure("queue");
      }
    } catch (reason) {
      setError(errorMessage(reason));
      flashFailure("queue");
    } finally {
      setDraining(false);
      setQueueJob(null);
    }
  }

  // D25: the same queue, planned from the reads instead of the volumes. Every read
  // issue without a page of its own is a History pill that cannot name itself, so
  // this is the repair a reader can ask for whatever added the read.
  async function deepFetchReadsNow() {
    if (fetchingReads) return;
    setError(null);
    setFetchingReads(true);
    setReadJob(null);
    const before = figureMap(data);
    try {
      const plan = await deepFetchReads();
      if (!plan.queued) {
        // Nothing to do is an answer, not a failure: say which.
        setToast(deepFetchMessage(plan));
        return;
      }
      // The POST answered with the plan and returned; the pass is the server's.
      const job = await watchFetch(setReadJob);
      if (job && job.state === "failed") {
        setError(`Deep fetch stopped: ${job.reason ?? "the pass failed"}`);
        flashFailure("reads");
      } else {
        setToast(deepFetchMessage({ ...plan, fetched: job?.fetched ?? 0 }));
        // D25's pass gives read issues their own pages, so what moves is usually the
        // count behind Read on the shelf — but only the numbers that moved pulse.
        const payload = await reload();
        pulseFor(before, figureMap(payload));
      }
    } catch (reason) {
      setError(errorMessage(reason));
    } finally {
      setFetchingReads(false);
      setReadJob(null);
    }
  }

  async function newList() {
    const name = listName.trim();
    if (!name || listBusy) return;
    setListBusy(true);
    setCreateError(null);
    try {
      const created = await createList(name);
      setListName("");
      await refresh();
      setToast("List created");
      // D150: master–detail — the list you just made is the list you are looking at.
      openList(created.id);
    } catch (reason) {
      // A 409 or a 422 is about this one input, so it prints under it, in the
      // server's words: the page's error strip is for a page that failed.
      setCreateError(errorMessage(reason));
    } finally {
      setListBusy(false);
    }
  }

  /**
   * D150: open a list's pane, and put it in the address.
   *
   * The address is what makes a reload land on the pane, and what makes a phone's Back
   * walk from the detail to the list of lists instead of leaving the page (D148's
   * `Mobile density`: one pane at a time).
   */
  function openList(id: number) {
    setOpenListId(id);
    syncParams({ list: String(id) }, "/library");
  }

  function closeList() {
    setOpenListId(null);
    setDetail(null);
    setAddOpen(false);
    syncParams({ list: "" }, "/library");
  }

  /**
   * D150: one `PUT /lists/{id}/order`, and the server's answer is the pane's contents.
   *
   * The pane applies the new order optimistically and calls this; `false` is the
   * refusal it rolls back on. No position is counted here — a rank that moved by one
   * and a rank the server wrote are different claims, and this page only makes the
   * second one (D139).
   */
  async function reorderDetail(ids: number[]): Promise<boolean> {
    if (!detail) return false;
    setDetailBusy(true);
    try {
      setDetail(await reorderList(detail.id, ids));
      return true;
    } catch (reason) {
      setError(errorMessage(reason));
      return false;
    } finally {
      setDetailBusy(false);
    }
  }

  /** D150: remove one entry, or a whole run, then one refetch of both counts. */
  async function removeFromList(ids: number[]): Promise<boolean> {
    if (!detail || ids.length === 0) return false;
    const listId = detail.id;
    setDetailBusy(true);
    try {
      // P6: a multi-entry removal is one atomic request — the server deletes
      // the set together and compacts and prunes once. A single entry keeps
      // the existing single route.
      if (ids.length > 1) await removeIssuesFromList(listId, ids);
      else await removeIssueFromList(listId, ids[0]);
      setDetail(await fetchList(listId));
      await refresh();
      setToast(pluralise(ids.length, "entry", "entries") + " removed");
      return true;
    } catch (reason) {
      setError(errorMessage(reason));
      return false;
    } finally {
      setDetailBusy(false);
    }
  }

  /**
   * D224: the reading pane's read circle — one `PUT /issues/{id}/read` (today's date),
   * then the left-hand list's counts.
   *
   * The pane applies the mark optimistically, so this says only whether the server took
   * it; `false` is the rollback it draws. The gallery is refetched because the lists'
   * `read_count` lives on the `/library/gallery` payload, and a count is stated from the
   * row the server holds, never incremented here. The list's own detail is left alone:
   * the pane's own mask already shows the press, and a refetch on every circle would
   * undo it.
   */
  async function markRead(issueId: number): Promise<boolean> {
    try {
      await markIssueRead(issueId);
      await refresh();
      return true;
    } catch (reason) {
      setError(errorMessage(reason));
      return false;
    }
  }

  /** D224: and its undo, `DELETE /issues/{id}/read`. */
  async function markUnread(issueId: number): Promise<boolean> {
    try {
      await unmarkIssueRead(issueId);
      await refresh();
      return true;
    } catch (reason) {
      setError(errorMessage(reason));
      return false;
    }
  }

  /** D150: the overflow menu's Rename, through `PATCH /lists/{id}`. */
  async function renameDetail(name: string): Promise<boolean> {
    if (!detail) return false;
    const listId = detail.id;
    setDetailBusy(true);
    try {
      await renameList(listId, name);
      setDetail(await fetchList(listId));
      await refresh();
      setToast("List renamed");
      return true;
    } catch (reason) {
      setError(errorMessage(reason));
      return false;
    } finally {
      setDetailBusy(false);
    }
  }

  /**
   * D210: the group writes, and the server's answer is the pane's contents.
   *
   * Every one of the four answers with the whole list, so there is nothing to patch by
   * hand and no count to compute here. A 409 (a name this list already uses) is the one
   * refusal the pane shows inline rather than as a toast: the reader is mid-edit and the
   * field is beside the message.
   */
  async function createGroup(issueIds: number[], name: string): Promise<boolean> {
    if (!detail) return false;
    setDetailBusy(true);
    try {
      setDetail(await createListGroup(detail.id, name, issueIds));
      setToast(`Grouped ${pluralise(issueIds.length, "issue")}`);
      return true;
    } catch (reason) {
      setError(errorMessage(reason));
      return false;
    } finally {
      setDetailBusy(false);
    }
  }

  async function renameGroup(groupId: number, name: string): Promise<boolean> {
    if (!detail) return false;
    setDetailBusy(true);
    try {
      setDetail(await renameListGroup(detail.id, groupId, name));
      return true;
    } catch (reason) {
      setError(errorMessage(reason));
      return false;
    } finally {
      setDetailBusy(false);
    }
  }

  async function ungroupEntries(issueIds: number[]): Promise<boolean> {
    if (!detail) return false;
    setDetailBusy(true);
    try {
      setDetail(await moveListGroupMembers(detail.id, null, issueIds));
      setToast(`Ungrouped ${pluralise(issueIds.length, "issue")}`);
      return true;
    } catch (reason) {
      setError(errorMessage(reason));
      return false;
    } finally {
      setDetailBusy(false);
    }
  }

  /** D210b: file a selection under a group the list already holds. */
  async function moveToGroup(groupId: number, issueIds: number[]): Promise<boolean> {
    if (!detail) return false;
    setDetailBusy(true);
    try {
      setDetail(await moveListGroupMembers(detail.id, groupId, issueIds));
      setToast(`Moved ${pluralise(issueIds.length, "issue")}`);
      return true;
    } catch (reason) {
      setError(errorMessage(reason));
      return false;
    } finally {
      setDetailBusy(false);
    }
  }

  /** D210: deleting a group keeps its entries; the toast says so, because that is the
   * question a reader asks before pressing it. */
  async function deleteGroup(groupId: number): Promise<boolean> {
    if (!detail) return false;
    setDetailBusy(true);
    try {
      setDetail(await deleteListGroup(detail.id, groupId));
      setToast("Group deleted; its issues stayed on the list");
      return true;
    } catch (reason) {
      setError(errorMessage(reason));
      return false;
    } finally {
      setDetailBusy(false);
    }
  }

  /**
   * D151: the add flow writes, then says what to refetch.
   *
   * The flow is one dialog with its own counts, so the page's share of it is this: the
   * list's runs and the gallery's counts are the rows the server now holds, never a
   * locally incremented number.
   */
  async function reloadDetail() {
    if (!detail) return;
    setDetailBusy(true);
    try {
      setDetail(await fetchList(detail.id));
      await refresh();
    } catch (reason) {
      setError(errorMessage(reason));
    } finally {
      setDetailBusy(false);
    }
  }

  async function destroyList(list: GalleryList) {
    setConfirmDelete(null);
    setListBusy(true);
    try {
      await deleteList(list.id);
      // The pane was showing the list the reader just deleted; there is nothing to go
      // back to, so the address loses it too (D150).
      if (openListId === list.id) closeList();
      await refresh();
      setToast("List deleted");
    } catch (reason) {
      setError(errorMessage(reason));
    } finally {
      setListBusy(false);
    }
  }

  function clearFilters() {
    search.current?.focus();
    setQuery("");
    setTab("all");
    setTag(null);
    setPage(1);
    writeParams({ tab: "all", tag: null, page: 1 });
  }

  const summary = data
    ? [
        { label: "Volumes", text: pluralise(data.volumes.length, "volume") },
        { label: "Issues", text: pluralise(data.total_issues, "issue") },
        { label: "Read", text: `${thousands(data.total_read)} read on the shelf` },
      ]
    : [];
  return (
    <section data-view-panel="library" className="mb-6">
      <LibrarySections active={volumeTab ? "library" : "lists"} choose={chooseTab} listCount={data?.lists.length} go={go} />
      <header
        data-component="PageHeader"
        className="mb-3 flex flex-wrap items-center justify-between gap-x-6 gap-y-3"
      >
        <div className="min-w-0">
          <h1 className={pageTitle}>{volumeTab ? "Library" : "Reading lists"}</h1>
          {data && volumeTab && (
            <div
              data-component="FigureStrip"
              data-kit-pattern="figure-strip"
              className="mt-1 flex flex-wrap gap-x-2 gap-y-0.5 text-xs tabular-nums text-muted"
            >
              {summary.map(({ label, text }, index) => (
                <span key={label} className="inline-flex items-center gap-2">
                  {index > 0 && <span aria-hidden="true">·</span>}
                  <span
                    data-figure={label}
                    data-pulse={pulseLabels.includes(label) || undefined}
                    className="transition-colors duration-slow data-[pulse=true]:text-accent"
                  >
                    {text}
                  </span>
                </span>
              ))}
            </div>
          )}
        </div>
        <div
          data-page-actions="true"
          className={`flex items-center gap-2 ${volumeTab ? "w-full @min-[40rem]:w-auto" : ""}`}
        >
          {volumeTab && (
            <label data-page-search className="relative min-w-0 flex-1 @min-[40rem]:w-64 @min-[40rem]:flex-none">
              <IoSearchOutline
                aria-hidden="true"
                className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-dim"
              />
              <input
                ref={search}
                type="search"
                value={query}
                onChange={(event) => {
                  setQuery(event.target.value);
                  if (page !== 1) choosePage(1);
                }}
                placeholder="Search volumes…"
                aria-label="Search volumes"
                className={`${inputClass} w-full pl-9`}
              />
            </label>
          )}
          <div className={`ml-auto rounded-md ${jobFailed ? "ring-1 ring-rose-400" : ""}`}>
            <ActionsMenu
              compact
              label="Library actions"
              items={[
                {
                  icon: IoRefreshOutline,
                  label: "Refresh ongoing",
                  data: { "data-refresh-ongoing": "true" },
                  hint: refreshing ? "Running" : undefined,
                  onSelect: () => void refreshOngoing(),
                  disabled: refreshing,
                },
                {
                  icon: IoLayersOutline,
                  label: "Deep fetch reads",
                  data: { "data-deep-fetch-reads": "true" },
                  hint: fetchingReads ? "Running" : undefined,
                  onSelect: () => void deepFetchReadsNow(),
                  busy: fetchingReads,
                },
              ]}
            />
          </div>
        </div>
      </header>

      {refreshing && (
        <div role="status" data-job="refresh" className="mb-3 space-y-1 text-sm text-muted">
          Refreshing ongoing volumes…
          <FetchProgress job={refreshJob} />
          <JobTrack job={refreshJob} scope="refresh" />
        </div>
      )}
      {fetchingReads && (
        <div role="status" data-job="reads" className="mb-3 space-y-1 text-sm text-muted">
          Fetching read issues…
          <FetchProgress job={readJob} />
          <JobTrack job={readJob} scope="reads" />
        </div>
      )}

      {/* D123: the plan, kept. "Refresh ongoing" reads ComicVine's counts and fetches
          nothing, so the volumes it found short are listed here with the reason the
          queue gave, and one button spends the calls that would answer them. The
          wording says "differ", not "changed": a list can only differ until it is
          pulled. */}
      {queued.length > 0 ? (
        <div data-refresh-queue className="mb-6 flex flex-col gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <span data-queue-count className={`${mono} text-xs text-muted`}>
              {queued.length === 1
                ? "1 issue list differs"
                : `${queued.length} issue lists differ`}{" "}
              on ComicVine
            </span>
            <span data-job="queue">
              <button
                type="button"
                data-fetch-queue
                aria-busy={draining}
                disabled={draining}
                onClick={() => void drainQueue()}
                className={`${buttonSecondary} ${jobFailed === "queue" ? jobFailureClass : ""}`}
              >
                {draining ? "Fetching…" : "Fetch queued issue lists"}
              </button>
            </span>
            <JobTrack job={queueJob} scope="queue" />
          </div>
          {/* Pattern 8's cap, not a per-page choice: twelve chips and a "Show all N". */}
          <ChipOverflow
            noun="volume"
            items={queued.map((item) => (
              <Chip key={item.cv_volume_id}>
                <span
                  data-queued-volume={item.cv_volume_id}
                  title={item.reasons.join(" · ")}
                >
                  {item.name}
                  {item.reasons.length > 0 ? (
                    <span className={`${mono} ml-2 text-dim`}>
                      {item.reasons.join(" · ")}
                    </span>
                  ) : null}
                </span>
              </Chip>
            ))}
          />
        </div>
      ) : null}

      {error ? (
        <p role="alert" className="mb-4 text-sm text-rose-400">
          {error}
        </p>
      ) : null}

      {!data && !error ? <p className="text-sm text-muted">Loading…</p> : null}

        {volumeTab && (
          <div className="mb-4 flex w-full min-w-0 items-center gap-3">
            <select
              data-component="TabSelect"
              aria-label="Shelf status"
              className={`${filterSelect} max-w-[60%] shrink-0 @min-[36rem]:max-w-full`}
              value={tab}
              onChange={(event) => chooseTab(event.target.value as Tab)}
            >
              {TABS.filter((value) => value !== "lists").map((value) => (
                <option key={value} value={value}>
                  {value === "all" ? "All volumes" : TAB_LABELS[value]} ({counts[value]})
                </option>
              ))}
            </select>
            {(tag !== null || !!data?.tags.length) && (
              <select
                data-component="TagRow"
                aria-label="Filter by tag"
                className={`${filterSelect} max-w-40`}
                value={tag ?? ""}
                onChange={(event) => chooseTag(event.target.value || null)}
              >
                <option value="">All tags</option>
                {tag && !data?.tags.some((entry) => entry.tag === tag) && (
                  <option value={tag}>{tag}</option>
                )}
                {data?.tags.map((entry) => (
                  <option key={entry.tag} value={entry.tag} data-tag-chip={entry.tag}>
                    {entry.tag}
                  </option>
                ))}
              </select>
            )}
          </div>
        )}

      <TabPanel value={tab}>
        {volumeTab ? (
          <>
            {filtered && (
              <div className="mb-4 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
                <p data-shelf-stats role="status" className="tabular-nums text-muted">
                  {pluralise(stats.volumes, "volume")} · {thousands(stats.read)} read ·{" "}
                  {thousands(stats.unread)} unread
                </p>
                <button
                  type="button"
                  className="min-h-10 text-accent transition-colors hover:text-accent-soft"
                  onClick={clearFilters}
                >
                  Clear filters
                </button>
              </div>
            )}

            {data && showing.length === 0 ? (
              <EmptyState>
                {filtered ? "No volume on the shelf matches that." : "Your shelf is empty."}
              </EmptyState>
            ) : null}

            <ul data-volume-grid className={`${volumeGrid} list-none p-0`}>
              {cards.map((volume, index) => (
                <li key={volume.canonical_series_id} data-volume-card={volume.canonical_series_id}>
                  <VolumeCard
                    // D199: the first screen of the page is asked for first.
                    coverPriority={firstScreenPriority(index)}
                    name={volume.name}
                    subtitle={volumeYear(volume)}
                    progress={{ read: volume.read_count, total: volume.issue_count }}
                    cover={volume.cover_url}
                    footer={cardFooter(volume)}
                    // New catalogue issues and shelf reading status are independent.
                    badge={
                      nextReleasePill(volume) !== null || newOnComicVine(volume) !== null ? (
                        <>
                          <NextReleasePill volume={volume} />
                          {newOnComicVine(volume) !== null && (
                            <span
                              data-cv-new={volume.new_issues ?? 0}
                              title={newOnComicVine(volume) ?? undefined}
                              className={stateBadge}
                            >
                              +{volume.new_issues}
                            </span>
                          )}
                        </>
                      ) : undefined
                    }
                    ongoing={volume.ongoing}
                    href={volumeHref(volume.cv_volume_id)}
                    onOpen={() => onOpenVolume(volume.cv_volume_id)}
                    coverCorner={
                      // D18: the cover's own control, a sibling of the card's link.
                      <CoverEditor
                        id={volume.canonical_series_id}
                        label={volume.name}
                        onSaved={() => void refresh()}
                      />
                    }
                    action={
                      <FavouriteStar
                        volume={volume}
                        busy={busy === volume.canonical_series_id}
                        onToggle={(item) => void toggleFavourite(item)}
                      />
                    }
                  />
                </li>
              ))}
            </ul>

            {showing.length > PAGE_SIZE ? (
              <Pagination
                page={current}
                pageCount={pages}
                onPage={choosePage}
                // D199: the next page's covers, asked for while the pointer rests on
                // Next. The shelf's data is already here — this view pages a payload
                // it holds — so the covers are the whole of the wait.
                prefetchNext={() =>
                  warmCovers(pageSlice(showing, current + 1).map((volume) => volume.cover_url))
                }
              />
            ) : null}
          </>
        ) : (
          <div data-lists-tab>
            {/* D150: the modal is gone; a list is a pane beside the lists, and below
                `md` it is the one pane the address names. */}
            <ListsPane
              lists={data?.lists ?? []}
              name={listName}
              onName={setListName}
              onCreate={() => void newList()}
              createBusy={listBusy}
              createError={createError}
              openId={openListId}
              onOpen={openList}
              onBack={closeList}
              detail={detail}
              busy={detailBusy}
              onAdd={() => setAddOpen(true)}
              onRename={renameDetail}
              onDelete={() =>
                setConfirmDelete(
                  (data?.lists ?? []).find((list) => list.id === openListId) ?? null,
                )
              }
              onRemove={removeFromList}
              onReorder={reorderDetail}
              onGroupCreate={createGroup}
              onGroupRename={renameGroup}
              onGroupUngroup={ungroupEntries}
              onGroupMove={moveToGroup}
              onGroupDelete={deleteGroup}
              onMarkRead={markRead}
              onMarkUnread={markUnread}
            />
          </div>
        )}
      </TabPanel>

      {shownDetail && addOpen ? (
        <Modal
          open={addOpen}
          title={`Add issues to ${shownDetail.name}`}
          onCancel={() => setAddOpen(false)}
          footer={
            <button
              type="button"
              data-list-add-close
              onClick={() => setAddOpen(false)}
              className={buttonSecondary}
            >
              Close
            </button>
          }
        >
          <ListAddFlow
            listId={shownDetail.id}
            listName={shownDetail.name}
            busy={detailBusy}
            onAdded={reloadDetail}
            onNotice={setToast}
          />
        </Modal>
      ) : null}

      {shownDelete ? (
        <ConfirmModal
          open={confirmDelete !== null}
          title="Delete list"
          message={`Delete “${shownDelete.name}”? Its ${pluralise(
            shownDelete.issue_count,
            "issue",
          )} stay on your shelf.`}
          confirmLabel="Delete"
          onCancel={() => setConfirmDelete(null)}
          onConfirm={() => void destroyList(shownDelete)}
        />
      ) : null}

      <ToastBanner toast={toastState} />
    </section>
  );
}
