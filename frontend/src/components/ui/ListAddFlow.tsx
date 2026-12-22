import { useEffect, useState } from "react";

import {
  ApiError,
  addEditionToList,
  addIssuesToList,
  addSeriesRangeToList,
  addSeriesToList,
  fetchListCandidates,
  fetchListSeriesIssues,
  fetchVolumeIssues,
  type CatalogueVolume,
  type ListCandidate,
  type ListEdition,
  type ListPickIssue,
} from "../../api";
import {
  buttonPrimary,
  buttonSecondary,
  input,
  mono,
  monoMuted,
} from "./kit";
import { errorMessage } from "../../lib/errors";
import { bulkNotice } from "../../lib/lists";
import { displayNumber } from "../../lib/pills";
import { pluralise } from "../../lib/text";
import { CoverThumb } from "./CoverThumb";

/**
 * D151: the add flow, in two steps.
 *
 * Step 1 asks the question the owner was actually asking when he typed "Batman": *which
 * volume?* It searches **volume names only** — never issues — over the shelf, and each row
 * says how much of that volume the list already holds ("3 in list"), because a volume you
 * have half-added must not look untouched. The three chips are filters over that one
 * payload (All / Has unread / In this list), not three routes.
 *
 * Step 2 answers *how much of it?* for the volume chosen: the whole run, a numbered range,
 * or a pick from the volume's pills. The picks are pattern-2 pills; the ones the list
 * already holds are labelled "in list" and refused, and a read issue is drawn in the read
 * colour but stays selectable — a reading order is not a to-read list.
 *
 * The footer is one primary: "Add all N", "Add the range", or "Add N issues". Every write
 * goes through D128's bulk routes or P6's one-request selection batch, so the counts it
 * reports are the server's `added`/`skipped` and never a locally counted guess. On success
 * the flow returns to step 1 with the badge refetched and the counts said out loud.
 *
 * Below `md` this is the sheet: one column, the list scrolls, and the footer sits at the
 * bottom of the flow rather than over the rows.
 */
export function ListAddFlow({
  listId,
  listName,
  busy,
  onAdded,
  onNotice,
}: {
  listId: number;
  listName: string;
  busy: boolean;
  /** Refetch the list and the gallery: the badge and the runs are the server's counts. */
  onAdded: () => Promise<void>;
  /** Say how many were new and how many the list already held. */
  onNotice: (notice: string) => void;
}) {
  const [step, setStep] = useState<"volumes" | "volume">("volumes");
  const [term, setTerm] = useState("");
  const [candidates, setCandidates] = useState<ListCandidate[] | null>(null);
  //: D157: the catalogue half of step 1 — ComicVine's volumes this shelf does not hold.
  const [catalogue, setCatalogue] = useState<CatalogueVolume[]>([]);
  //: D168: the third group — the shelf's books, the answer to an arc that spans
  //: volumes. Local data: it arrives with the volumes and costs no call.
  const [editions, setEditions] = useState<ListEdition[]>([]);
  //: D168: the book whose Add is running, so only that row's button says so.
  const [addingEdition, setAddingEdition] = useState<number | null>(null);
  //: D157: the term is being asked of ComicVine, which is slower than the local query.
  const [searching, setSearching] = useState(false);
  //: D157: the catalogue row whose fetch is running, so only that row says so.
  const [fetching, setFetching] = useState<number | null>(null);
  //: D157: what the last fetch answered when it could not go on into step 2.
  const [catalogueNotice, setCatalogueNotice] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [filter, setFilter] = useState<"all" | "unread" | "in">("all");
  const [chosen, setChosen] = useState<ListCandidate | null>(null);
  const [mode, setMode] = useState<"whole" | "range" | "pick">("whole");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [picks, setPicks] = useState<ListPickIssue[] | null>(null);
  const [selected, setSelected] = useState<number[]>([]);
  const [anchor, setAnchor] = useState<number | null>(null);
  const [unreadOnly, setUnreadOnly] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [working, setWorking] = useState(false);
  //: Bumped after every write: step 1's badge is the server's count, so the rows are
  //: refetched rather than patched by hand.
  const [version, setVersion] = useState(0);

  // One request per settled keystroke: a volume name is short, and the shelf is 124 rows.
  // D157: a non-empty term is also asked of ComicVine, so the debounce is a little
  // longer (300ms), the row says it is searching while the call is out, and the answer
  // arrives as two groups — the shelf first, then the catalogue.
  useEffect(() => {
    let live = true;
    setLoading(true);
    setSearching(term.trim() !== "");
    setCatalogueNotice(null);
    const timer = setTimeout(() => {
      fetchListCandidates(listId, term)
        .then((groups) => {
          if (!live) return;
          setCandidates(groups.shelf);
          setCatalogue(groups.catalogue);
          setEditions(groups.editions);
        })
        .catch((reason: unknown) => {
          if (live) setError(errorMessage(reason));
        })
        .finally(() => {
          if (!live) return;
          setLoading(false);
          setSearching(false);
        });
    }, 300);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [listId, term, version]);

  // Step 2 needs the volume's own run; it is fetched when the volume is chosen, so step 1
  // does not carry 12 issues per row it may never open.
  useEffect(() => {
    if (step !== "volume" || chosen === null) return;
    let live = true;
    setPicks(null);
    setSelected([]);
    setAnchor(null);
    fetchListSeriesIssues(listId, chosen.canonical_series_id)
      .then((rows) => {
        if (live) setPicks(rows);
      })
      .catch((reason: unknown) => {
        if (live) setError(errorMessage(reason));
      });
    return () => {
      live = false;
    };
  }, [step, chosen, listId]);

  const shown = (candidates ?? []).filter((candidate) => {
    if (filter === "in") return candidate.in_list > 0;
    if (filter === "unread") return candidate.read_count < candidate.issue_count;
    return true;
  });

  // Unread-only is the default because a reading order is usually built from what is left
  // to read; a read issue is one toggle away and is drawn in the read colour either way.
  const pills = (picks ?? []).filter((issue) => !unreadOnly || !issue.read);

  function choose(candidate: ListCandidate) {
    setChosen(candidate);
    setStep("volume");
    setMode("whole");
    setFrom("");
    setTo("");
    setError(null);
  }

  /**
   * D157: a catalogue row's button — fetch its issues, then keep going.
   *
   * The fetch is the volume page's own route, not a second path: it stores the issue
   * list and runs D144's pairing. A volume that pairs now has a canonical series, so
   * step 1's local query answers it and the flow continues into step 2 like any shelf
   * row. One that does not pair has no series to address, and the row says so rather
   * than opening an empty step 2 — a paired volume is the only thing the bulk routes
   * can name.
   */
  async function fetchCatalogue(row: CatalogueVolume) {
    setFetching(row.cv_volume_id);
    setError(null);
    setCatalogueNotice(null);
    try {
      const plan = await fetchVolumeIssues(row.cv_volume_id);
      if (!plan.queued) {
        setCatalogueNotice(plan.reason ?? "ComicVine could not be asked right now.");
        return;
      }
      const groups = await fetchListCandidates(listId, term);
      setCandidates(groups.shelf);
      setCatalogue(groups.catalogue);
      setEditions(groups.editions);
      const now = groups.shelf.find((entry) => entry.cv_volume_id === row.cv_volume_id);
      if (now === undefined) {
        setCatalogueNotice(
          `${row.name} is fetched, but it has no series yet — open it and pair it.`,
        );
        return;
      }
      choose(now);
    } catch (reason) {
      // The fetch route answers 404 for a volume it has never heard of: a search over the
      // whole ComicVine catalogue can name a volume the DC catalogue never loaded, and a
      // red banner would read as a fault rather than as the shelf's own edge.
      if (reason instanceof ApiError && reason.status === 404) {
        setCatalogueNotice(
          `${row.name} is not in the DC catalogue, so there is nothing to fetch.`,
        );
        return;
      }
      setError(errorMessage(reason));
    } finally {
      setFetching(null);
    }
  }

  /**
   * D168: a book's Add — one click for an arc that spans volumes.
   *
   * The expansions and the counts are the server's: `added` is what it wrote and `skipped`
   * what the list already held, the same sentence the series routes say. The flow stays at
   * step 1, because the reader may want a second book, so the badge is refetched rather
   * than patched by hand (bumping `version` re-runs step 1's own query).
   */
  async function addEdition(row: ListEdition) {
    if (working) return;
    setError(null);
    setWorking(true);
    setAddingEdition(row.edition_id);
    try {
      const result = await addEditionToList(listId, row.edition_id);
      onNotice(bulkNotice(result));
      setVersion((count) => count + 1);
      void onAdded();
    } catch (reason) {
      setError(errorMessage(reason));
    } finally {
      setWorking(false);
      setAddingEdition(null);
    }
  }

  function togglePick(issue: ListPickIssue, index: number, shift: boolean) {
    if (issue.in_list) return;
    if (shift && anchor !== null) {
      const low = Math.min(anchor, index);
      const high = Math.max(anchor, index);
      const run = pills
        .slice(low, high + 1)
        .filter((pill) => !pill.in_list)
        .map((pill) => pill.canonical_issue_id);
      setSelected((previous) => Array.from(new Set([...previous, ...run])));
      return;
    }
    setAnchor(index);
    setSelected((previous) =>
      previous.includes(issue.canonical_issue_id)
        ? previous.filter((id) => id !== issue.canonical_issue_id)
        : [...previous, issue.canonical_issue_id],
    );
  }

  function backToVolumes(notice?: string) {
    if (notice) onNotice(notice);
    setVersion((count) => count + 1);
    void onAdded();
    setStep("volumes");
    setChosen(null);
    setPicks(null);
    setSelected([]);
    setAnchor(null);
    setFrom("");
    setTo("");
    setMode("whole");
  }

  async function submit() {
    if (!chosen || working) return;
    setError(null);
    setWorking(true);
    try {
      if (mode === "whole") {
        const result = await addSeriesToList(listId, chosen.canonical_series_id);
        backToVolumes(bulkNotice(result));
        return;
      }
      if (mode === "range") {
        if (!from.trim()) {
          setError("A from number is required.");
          return;
        }
        const result = await addSeriesRangeToList(
          listId,
          chosen.canonical_series_id,
          from,
          to,
        );
        backToVolumes(bulkNotice(result));
        return;
      }
      if (selected.length === 0) {
        setError("Pick at least one issue.");
        return;
      }
      // P6: the whole selection is one atomic request, whatever its size — the
      // server validates every id in bulk, skips what the list holds, and
      // appends the rest in the selection's own order.
      const result = await addIssuesToList(listId, selected);
      backToVolumes(bulkNotice(result));
    } catch (reason) {
      setError(errorMessage(reason));
    } finally {
      setWorking(false);
    }
  }

  if (step === "volumes") {
    return (
      <div data-list-add data-list-add-step="volumes">
        <input
          type="search"
          value={term}
          data-add-volume-search="true"
          onChange={(event) => setTerm(event.target.value)}
          placeholder="Search volume names…"
          aria-label="Search volumes to add"
          className={`${input} h-9 w-full`}
        />
        <div role="group" aria-label="Which volumes" className="mt-2 flex flex-wrap gap-1.5">
          {(
            [
              ["all", "All"],
              ["unread", "Has unread"],
              ["in", "In this list"],
            ] as const
          ).map(([value, label]) => (
            <button
              key={value}
              type="button"
              data-add-chip={value}
              aria-pressed={filter === value}
              onClick={() => setFilter(value)}
              className={`inline-flex h-9 items-center rounded-md border px-3 text-xs transition-colors ${
                filter === value
                  ? "border-accent bg-accent/10 text-accent-soft"
                  : "border-line bg-surface text-muted hover:border-muted hover:text-body"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
        {error ? (
          <p data-add-error role="alert" className="mt-2 text-xs text-rose-400">
            {error}
          </p>
        ) : null}
        {loading && candidates === null ? (
          <p className="mt-3 text-xs text-muted">Loading volumes…</p>
        ) : shown.length === 0 ? (
          <p data-add-empty className="mt-3 text-sm text-muted">
            {term.trim()
              ? `No volume whose name contains “${term.trim()}”.`
              : "No volumes match that filter."}
          </p>
        ) : (
          <ul data-add-volumes className="mt-2 list-none p-0">
            {shown.map((candidate) => (
              <li
                key={candidate.canonical_series_id}
                data-add-candidate={candidate.canonical_series_id}
                className="flex items-center gap-2 border-t border-line-soft py-1.5 first:border-t-0"
              >
                <button
                  type="button"
                  data-add-choose={candidate.canonical_series_id}
                  onClick={() => choose(candidate)}
                  className="flex min-w-0 flex-1 items-center gap-2.5 text-left"
                >
                  <CoverThumb cover={candidate.cover_url} name={candidate.name} />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm text-body">
                      {candidate.name}
                    </span>
                    <span className={`mt-0.5 flex flex-wrap items-center gap-x-2 ${mono}`}>
                      <span className="truncate">
                        {candidate.start_year ?? "year unknown"} ·{" "}
                        {pluralise(candidate.issue_count, "issue")}
                      </span>
                      {candidate.in_list > 0 ? (
                        <span data-add-badge={candidate.in_list} className="text-accent-soft">
                          {candidate.in_list} in list
                        </span>
                      ) : null}
                    </span>
                  </span>
                </button>
                <button
                  type="button"
                  data-add-volume={candidate.canonical_series_id}
                  aria-label={`Add issues from ${candidate.name}`}
                  disabled={busy}
                  onClick={() => choose(candidate)}
                  className={`${buttonSecondary} h-9 shrink-0`}
                >
                  Add
                </button>
              </li>
            ))}
          </ul>
        )}
        {editions.length > 0 ? (
          <div data-add-editions className="mt-3">
            <p
              data-add-editions-heading
              className={`${mono} text-[0.7rem] uppercase tracking-wide text-muted`}
            >
              Editions — one book, every volume it reprints
            </p>
            <ul className="mt-1 list-none p-0">
              {editions.map((row) => (
                <li
                  key={row.edition_id}
                  data-add-edition-row={row.edition_id}
                  className="flex items-center gap-2 border-t border-line-soft py-1.5 first:border-t-0"
                >
                  <CoverThumb cover={row.cover_url} name={row.name} mark={false} />
                  <span className="min-w-0 flex-1">
                    <span
                      data-add-edition-name
                      className="block truncate text-sm text-body"
                    >
                      {row.name}
                    </span>
                    <span
                      className={`mt-0.5 flex flex-wrap items-center gap-x-2 ${mono}`}
                    >
                      <span data-add-edition-label className="truncate">
                        {row.kind_label} · {pluralise(row.volume_count, "volume")} ·{" "}
                        {pluralise(row.issue_count, "issue")}
                      </span>
                      {row.in_list > 0 ? (
                        <span
                          data-add-edition-badge={row.in_list}
                          className="text-accent-soft"
                        >
                          {row.in_list} in list
                        </span>
                      ) : null}
                    </span>
                  </span>
                  <button
                    type="button"
                    data-add-edition={row.edition_id}
                    aria-label={`Add ${row.name} to the list`}
                    disabled={busy || working}
                    onClick={() => void addEdition(row)}
                    className={`${buttonSecondary} h-9 shrink-0`}
                  >
                    {addingEdition === row.edition_id ? "Adding…" : "Add"}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        {searching ? (
          <p data-add-searching className="mt-2 text-xs text-muted">
            Searching ComicVine…
          </p>
        ) : null}
        {catalogue.length > 0 ? (
          <div data-add-catalogue className="mt-3">
            <p data-add-catalogue-heading className={`${mono} text-[0.7rem] uppercase tracking-wide text-muted`}>
              On ComicVine, not on your shelf
            </p>
            <ul className="mt-1 list-none p-0">
              {catalogue.map((row) => (
                <li
                  key={row.cv_volume_id}
                  data-add-catalogue-row={row.cv_volume_id}
                  className="flex items-center gap-2 border-t border-line-soft py-1.5 first:border-t-0"
                >
                  <CoverThumb cover={row.cover_url} name={row.name} mark={false} />
                  <span className="min-w-0 flex-1">
                    <span data-add-catalogue-name className="block truncate text-sm text-body">
                      {row.name}
                    </span>
                    <span className={`mt-0.5 flex flex-wrap items-center gap-x-2 text-xs text-muted ${mono}`}>
                      <span className="truncate">
                        {row.start_year ?? "year unknown"} ·{" "}
                        {row.publisher ?? "publisher unknown"} ·{" "}
                        {row.issue_count === null
                          ? "issues unknown"
                          : pluralise(row.issue_count, "issue")}
                      </span>
                      <span data-add-catalogue-label className="text-dim">
                        not on your shelf
                      </span>
                    </span>
                  </span>
                  <button
                    type="button"
                    data-add-catalogue-fetch={row.cv_volume_id}
                    disabled={busy || fetching !== null}
                    onClick={() => void fetchCatalogue(row)}
                    className={`${buttonSecondary} h-9 shrink-0`}
                  >
                    {fetching === row.cv_volume_id ? "Fetching…" : "Fetch then choose"}
                  </button>
                </li>
              ))}
            </ul>
            {catalogueNotice ? (
              <p data-add-catalogue-notice role="status" className="mt-1 text-xs text-muted">
                {catalogueNotice}
              </p>
            ) : null}
          </div>
        ) : null}
      </div>
    );
  }

  if (chosen === null) return null;
  const wholeLabel = `Add all ${chosen.issue_count}`;
  const submitLabel =
    mode === "whole"
      ? wholeLabel
      : mode === "range"
        ? "Add the range"
        : `Add ${pluralise(selected.length, "issue")}`;

  return (
    <div data-list-add data-list-add-step="volume">
      <button
        type="button"
        data-add-back
        onClick={() => backToVolumes()}
        className="text-xs uppercase tracking-[0.12em] text-dim transition-colors hover:text-body"
      >
        ← Volumes
      </button>
      <h3 data-add-title className="mt-1.5 truncate font-display text-lg leading-tight text-body">
        {chosen.name}
      </h3>
      <p className={`mt-0.5 ${monoMuted}`}>
        {pluralise(chosen.issue_count, "issue")} · {chosen.in_list} in {listName}
      </p>
      <div
        role="group"
        aria-label="How much of the volume"
        className="mt-2 flex flex-wrap gap-1.5"
      >
        {(
          [
            ["whole", "Whole volume"],
            ["range", "Range"],
            ["pick", "Pick issues"],
          ] as const
        ).map(([value, label]) => (
          <button
            key={value}
            type="button"
            data-add-mode={value}
            aria-pressed={mode === value}
            onClick={() => {
              setMode(value);
              setError(null);
            }}
            className={`inline-flex h-9 items-center rounded-md border px-3 text-xs transition-colors ${
              mode === value
                ? "border-accent bg-accent/10 text-accent-soft"
                : "border-line bg-surface text-muted hover:border-muted hover:text-body"
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {error ? (
        <p data-add-error role="alert" className="mt-2 text-xs text-rose-400">
          {error}
        </p>
      ) : null}

      {mode === "range" ? (
        <div data-add-range className="mt-3 flex flex-wrap items-end gap-2">
          <label className="text-xs text-muted">
            From
            <input
              type="text"
              value={from}
              data-add-range-from
              aria-label="From issue number"
              onChange={(event) => setFrom(event.target.value)}
              className={`${input} mt-0.5 h-9 w-20`}
            />
          </label>
          <label className="text-xs text-muted">
            To
            <input
              type="text"
              value={to}
              data-add-range-to
              aria-label="To issue number"
              onChange={(event) => setTo(event.target.value)}
              className={`${input} mt-0.5 h-9 w-20`}
            />
          </label>
          <p className={`pb-2 ${monoMuted}`}>an empty To means just that issue</p>
        </div>
      ) : null}

      {mode === "pick" ? (
        <div data-add-picks className="mt-3">
          <label className="flex items-center gap-2 text-xs text-muted">
            <input
              type="checkbox"
              data-add-unread-only
              checked={unreadOnly}
              onChange={(event) => setUnreadOnly(event.target.checked)}
              className="h-4 w-4"
            />
            Unread only
          </label>
          {picks === null ? (
            <p className="mt-2 text-xs text-muted">Loading issues…</p>
          ) : pills.length === 0 ? (
            <p data-add-empty className="mt-2 text-sm text-muted">
              Nothing left to pick in this volume.
            </p>
          ) : (
            <ul className="mt-2 list-none p-0">
              {pills.map((issue, index) => {
                const active = selected.includes(issue.canonical_issue_id);
                return (
                  <li key={issue.canonical_issue_id} className="inline">
                    <button
                      type="button"
                      data-add-pill={issue.canonical_issue_id}
                      data-add-held={issue.in_list ? "true" : undefined}
                      data-pill-state={issue.read ? "read" : "unread"}
                      aria-pressed={active}
                      aria-disabled={issue.in_list ? "true" : undefined}
                      disabled={issue.in_list}
                      onClick={(event) =>
                        togglePick(issue, index, event.shiftKey)
                      }
                      className={`mb-1.5 mr-1.5 inline-flex h-9 items-center rounded-md px-2.5 font-mono text-xs tabular-nums transition-colors ${
                        issue.in_list
                          ? "bg-raised text-dim line-through"
                          : active
                            ? "bg-accent text-[#1b1720]"
                            : issue.read
                              ? "bg-accent/15 text-accent-soft hover:bg-accent/25"
                              : "bg-raised text-body hover:bg-line"
                      }`}
                    >
                      #{displayNumber(issue.issue_number) || "—"}
                      {issue.in_list ? " · in list" : ""}
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      ) : null}

      <div className="mt-3 border-t border-line-soft pt-2">
        <button
          type="button"
          data-add-submit
          disabled={busy || working || (mode === "pick" && selected.length === 0)}
          onClick={() => void submit()}
          className={`${buttonPrimary} inline-flex h-10 items-center`}
        >
          {working ? "Adding…" : submitLabel}
        </button>
      </div>
    </div>
  );
}
