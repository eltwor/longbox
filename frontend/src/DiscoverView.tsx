import { useEffect, useState } from "react";
import { IoRefreshOutline, IoSearchOutline } from "react-icons/io5";

import {
  fetchDiscovery,
  fetchLibraryGallery,
  reloadCatalogue,
  setSeriesFavourite,
  type DiscoveryPage,
  type FetchJobState,
  type GalleryVolume,
} from "./api";
import { ActionsMenu } from "./components/ui/ActionsMenu";
import { GridSkeleton } from "./components/ui/GridSkeleton";
import { ResultsSwap } from "./components/ui/ResultsSwap";
import { EmptyState } from "./components/ui/EmptyState";
import { PageHeader } from "./components/ui/PageHeader";
import { Pagination } from "./components/ui/Pagination";
import {
  buttonSecondary,
  filterSelect,
  volumeGrid,
  input,
  mono,
} from "./components/ui/kit";
import { intent } from "./lib/cache";
import { firstScreenPriority, warmCovers } from "./lib/covers";
import { errorMessage } from "./lib/errors";
import { progressLine, watchFetch } from "./lib/fetches";
import { pluralise } from "./lib/text";
import { currentParams, syncParams } from "./router";
import { Toast, useToast } from "./Toast";
import { VolumeView } from "./VolumeView";
import { DiscoverCard } from "./components/ui/DiscoverCard";

const PAGE_SIZE = 50;


export function DiscoverView({
  openVolumeId,
  onOpenVolume,
  onOpenIssue,
  onOpenCreator,
  onOpenCharacter,
}: {
  /** From the URL: `/volumes/{id}` is this view with a volume open. */
  openVolumeId: number | null;
  onOpenVolume: (cvVolumeId: number | null) => void;
  /** A volume's issue cards open the issue page, same as everywhere else. */
  onOpenIssue?: (issueId: number) => void;
  /** D114: where a credit line and a character chip go, when the app has a router. */
  onOpenCreator?: (canonicalCreatorId: number) => void;
  onOpenCharacter?: (canonicalCharacterId: number) => void;
}) {
  // The page, the query and the shelf chip come back from the URL, so a bookmark
  // or a Back lands on the grid the reader left rather than at the top of page one.
  const initial = currentParams();
  const [query, setQuery] = useState(initial.q ?? "");
  const [applied, setApplied] = useState(initial.q ?? "");
  const [onShelf, setOnShelf] = useState(initial.shelf === "1");
  const [ongoing, setOngoingOnly] = useState(initial.ongoing === "1");
  const [page, setPage] = useState(() => {
    const parsed = Number(initial.page ?? "1");
    return Number.isInteger(parsed) && parsed > 0 ? parsed : 1;
  });
  const [data, setData] = useState<DiscoveryPage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  // D18: a cover write bumps this, so the grid is the server's answer again.
  const [reload, setReload] = useState(0);
  // D33: the shelf's own rows, by catalogue volume. A Discover card for a volume
  // on the shelf is the Library card, and this is how that is true by
  // construction: the same read count and the same favourite, not a second query.
  // `null` until the shelf has answered: a card whose variant is guessed would
  // be a catalogue card for a frame and the Library card after, and a flash of the
  // wrong shape is worse than a frame of empty grid.
  const [shelf, setShelf] = useState<Map<number, GalleryVolume> | null>(null);
  const [busySeries, setBusySeries] = useState<number | null>(null);
  // D91: the catalogue reload's own two states — the button's, and the job's counters.
  const [reloading, setReloading] = useState(false);
  const [reloadJob, setReloadJob] = useState<FetchJobState | null>(null);
  const { toast, show } = useToast();

  // Filtering replaces the current URL entry; it does not add one. One entry per
  // keystroke would make Back useless.
  useEffect(() => {
    syncParams(
      {
        page: String(page),
        q: applied,
        shelf: onShelf ? "1" : "",
        ongoing: ongoing ? "1" : "",
      },
      "/discover",
    );
  }, [page, applied, onShelf, ongoing]);

  // Typing filters locally on the server, but a request per keystroke is still
  // waste: 250ms of quiet before the filter is applied, then back to page 1.
  // A query that already matches the applied filter schedules nothing, so simply
  // opening the view (or paging before the first 250ms has passed) cannot bounce
  // the reader back to page 1.
  useEffect(() => {
    const next = query.trim();
    if (next === applied) return;
    const timer = setTimeout(() => {
      setApplied(next);
      setPage(1);
    }, 250);
    return () => clearTimeout(timer);
  }, [query, applied]);

  useEffect(() => {
    let live = true;
    fetchLibraryGallery()
      .then((payload) => {
        if (!live) return;
        const rows = new Map<number, GalleryVolume>();
        for (const item of payload.volumes) rows.set(item.cv_volume_id, item);
        setShelf(rows);
      })
      .catch(() => {
        // A card without its shelf row is a catalogue card, not a broken page: the
        // grid still shows every volume, it just stops claiming to own them.
        if (live) setShelf(new Map());
      });
    return () => {
      live = false;
    };
  }, [reload]);

  // The star, from this page: one refetch after the write, never a hand-patched
  // card — the same habit the Library's card has, because it is the same card.
  async function toggleFavourite(volume: GalleryVolume) {
    setBusySeries(volume.canonical_series_id);
    try {
      await setSeriesFavourite(volume.canonical_series_id, !volume.favourite);
      setReload((count) => count + 1);
    } catch (reason: unknown) {
      setError(errorMessage(reason));
    } finally {
      setBusySeries(null);
    }
  }

  /**
   * D91: reload the catalogue — the publisher page, then the volumes it added.
   *
   * The claim the owner made is "one button, and the new volumes are there with their
   * covers": the route runs both passes in one job, so this follows the job rather
   * than the response, and the toast says what came back. A refusal is not an error —
   * the rolling hour is a limit on what can be asked for — so it prints its reason in
   * the same toast the success would use.
   */
  async function reloadCatalogueNow() {
    setReloading(true);
    setReloadJob(null);
    try {
      const plan = await reloadCatalogue();
      if (!plan.queued) {
        show("error", plan.reason ?? "The catalogue could not be reloaded now");
        return;
      }
      // D43: the POST answered with the plan; the pass is the server's to run.
      const job = await watchFetch(setReloadJob);
      if (job && job.state === "failed") {
        show("error", job.reason ?? "The reload stopped early");
      } else if ((job?.new_volumes ?? 0) === 0) {
        show("success", "No new volumes");
      } else {
        show("success", `Pulled ${pluralise(job?.new_volumes ?? 0, "new volume")}`);
      }
      // What arrived is stored, so the grid is the server's answer again — and the
      // filter the reader had is still the filter, so a new volume lands where it
      // belongs or is honestly filtered out.
      setReload((count) => count + 1);
    } catch (reason: unknown) {
      show("error", errorMessage(reason));
    } finally {
      setReloading(false);
      setReloadJob(null);
    }
  }

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    fetchDiscovery(page, PAGE_SIZE, applied, onShelf, ongoing)
      .then((payload) => {
        if (cancelled) return;
        setData(payload);
        setError(null);
        // D52: the next page is a flick away, so ask for it while this one paints.
        if (page * PAGE_SIZE < payload.total) {
          intent(() => fetchDiscovery(page + 1, PAGE_SIZE, applied, onShelf, ongoing));
        }
      })
      .catch((reason: unknown) => {
        if (cancelled) return;
        setError(errorMessage(reason));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [applied, page, onShelf, ongoing, reload]);

  if (openVolumeId !== null) {
    // The grid stays mounted behind the volume, so its page and filter are still
    // there when the reader comes back.
    return (
      <VolumeView
        cvVolumeId={openVolumeId}
        onBack={() => onOpenVolume(null)}
        onOpenIssue={onOpenIssue}
        onOpenCreator={onOpenCreator}
        onOpenCharacter={onOpenCharacter}
      />
    );
  }

  // Read through this in the grid: the gate above is what decides emptiness, and a
  // null map still has to answer a lookup.
  const shelfRows = shelf ?? new Map<number, GalleryVolume>();
  const total = data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const current = data?.page ?? page;

  /**
   * D92: warm the next page's covers, not just its data.
   *
   * D52 already asks for the next page's JSON, and the cards it will draw point at
   * `/covers`: fifty requests the browser would otherwise start on the click, six at
   * a time. Starting them now, on a rest over Next, means the click finds them on
   * the disk cache. `warmCovers` dedupes, so a second rest costs nothing.
   */
  const warmNextCovers = (): void => {
    if (current >= pages) return;
    intent(() =>
      fetchDiscovery(current + 1, PAGE_SIZE, applied, onShelf, ongoing)
        .then((payload) => {
          warmCovers(payload.items.map((item) => item.cover_url));
        })
        .catch(() => undefined),
    );
  };
  return (
    <section data-view-panel="discover">
      <PageHeader
        title="Discover"
        fullWidthActions
        meta={data ? pluralise(total, "volume") : undefined}
        actions={
          <div className="flex w-full min-w-0 items-center gap-2">
            <label className="relative min-w-0 flex-1 @min-[48rem]:w-64 @min-[48rem]:flex-none">
              <IoSearchOutline aria-hidden="true" className="absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted" />
              <input
                id="volume-filter"
                type="search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="Filter by name"
                aria-label="Filter volumes by name"
                className={`${input} w-full pl-9`}
              />
            </label>
            <ActionsMenu compact label="Catalogue actions" items={[{
              icon: IoRefreshOutline,
              label: "Reload catalogue from ComicVine",
              data: { "data-catalogue-reload": "true" },
              disabled: reloading,
              onSelect: () => void reloadCatalogueNow(),
            }]} />
          </div>
        }
      />
      <div data-discover-chips className="mb-4 flex flex-wrap items-center gap-3">
        <select
          aria-label="Catalogue filter"
          value={ongoing ? "ongoing" : onShelf ? "shelf" : "all"}
          onChange={(event) => {
            const value = event.target.value;
            setOnShelf(value !== "all");
            setOngoingOnly(value === "ongoing");
            setPage(1);
          }}
          className={filterSelect}
        >
          <option value="all">All volumes</option>
          <option value="shelf">On shelf</option>
          <option data-ongoing-chip value="ongoing">Ongoing ({data?.ongoing_total ?? 0})</option>
        </select>
        {loading && <span role="status" className={mono}>Loading…</span>}
        {reloading && (
          <span role="status" data-catalogue-reload-progress className={mono}>
            {reloadJob ? progressLine(reloadJob) : "Reloading catalogue…"}
          </span>
        )}
      </div>

      {error ? (
        <p role="alert" className="mb-4 text-sm text-rose-400">
          {error}
        </p>
      ) : null}

      {/* D59: the first answer draws a skeleton; every later one keeps the grid that is
          already there and dims it if the wait passes 150ms. */}
      <ResultsSwap pending={loading} shown={data !== null} surface="discover">
        {data === null ? (
          <GridSkeleton count={10} className={volumeGrid} />
        ) : (
          <div data-discover-grid="true" className={volumeGrid}>
            {(shelf === null ? [] : (data?.items ?? [])).map((volume, index) => {
              const row = shelfRows.get(volume.cv_volume_id);
              return (
                <DiscoverCard
                  key={volume.cv_volume_id}
                  coverPriority={firstScreenPriority(index)}
                  volume={volume}
                  shelf={row}
                  busy={busySeries !== null && row?.canonical_series_id === busySeries}
                  onOpen={() => onOpenVolume(volume.cv_volume_id)}
                  onSaved={() => setReload((count) => count + 1)}
                  onFavourite={(item) => void toggleFavourite(item)}
                />
              );
            })}
          </div>
        )}
      </ResultsSwap>

      {data && data.items.length === 0 ? (
        <EmptyState
          action={
            applied ? (
              <button
                type="button"
                className={buttonSecondary}
                onClick={() => setQuery("")}
              >
                Clear the filter
              </button>
            ) : undefined
          }
        >
          {applied
            ? `Nothing in the catalogue answers “${applied}”.`
            : "No volume on your shelf yet."}
        </EmptyState>
      ) : null}

      <Pagination
        page={current}
        pageCount={pages}
        onPage={setPage}
        prefetchNext={warmNextCovers}
      />
      <Toast toast={toast} />
    </section>
  );
}
