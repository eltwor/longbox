import { useEffect, useState, type ReactNode } from "react";
import { IoSearchOutline } from "react-icons/io5";

import { buttonSecondary, initials } from "./components/ui/kit";
import {
  characterHref,
  creatorHref,
  plainClick,
  volumeHref,
} from "./components/ui/EntityLink";
import { EmptyState } from "./components/ui/EmptyState";
import { FadeImage } from "./components/ui/FadeImage";
import { GridSkeleton } from "./components/ui/GridSkeleton";
import { ResultsSwap } from "./components/ui/ResultsSwap";
import { PageHeader } from "./components/ui/PageHeader";
import { errorMessage } from "./lib/errors";
import { readLabel, resultMeta, searchMeta } from "./lib/search";
import { currentParams, syncParams } from "./router";

import {
  fetchSearch,
  type SearchResponse,
} from "./api";

const LIMIT = 50;

const filterInput =
  "w-full rounded-md border border-line bg-surface px-3 py-2 text-sm text-body placeholder:text-muted focus:border-accent sm:w-96";
const searchIcon =
  "pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-dim";
/**
 * DESIGN.md, Page recipes — Search: one row shape for all three groups,
 * `border-b border-line/60 py-2 text-sm`, the name in `text-body` and the facts in
 * mono at the end. The cover cell is pattern 1's 40px thumbnail.
 */
// D116: `items-start`, because a result that wraps to two rows puts its cover at the
// top of the row rather than centred against a name that is now taller than it.
const rowClass =
  "flex w-full items-start gap-3 border-b border-line/60 py-2 text-left text-sm transition-colors hover:bg-raised/60";
const rowMeta = "shrink-0 font-mono text-xs tabular-nums text-dim";

/** "Robin [Damian Wayne]" — the disambiguation is what makes a search usable. */
export function namedTitle(item: {
  name: string;
  disambiguation: string | null;
}): string {
  return item.disambiguation ? `${item.name} [${item.disambiguation}]` : item.name;
}

function Group({
  title,
  count,
  children,
}: {
  title: string;
  count: number;
  children: ReactNode;
}) {
  return (
    <section data-search-group={title.toLowerCase()} className="mb-8">
      <h2 className="mb-3 flex items-baseline gap-3 font-display text-xl font-medium text-body">
        {title}
        <span
          data-search-count={title.toLowerCase()}
          className="font-mono text-xs tabular-nums text-dim"
        >
          {count}
        </span>
      </h2>
      {children}
    </section>
  );
}

/**
 * One local search over series, characters and creators. The query is debounced
 * so a keystroke is never a request, and nothing here can reach ComicVine: the
 * endpoint reads our own tables.
 *
 * A result is a link, and opening one is navigation like every other view's: the
 * caller is handed the id and walks its own router, so the address bar says
 * `#/volumes/<id>` (or `#/characters/…`, `#/creators/…`) and can be copied or
 * reached by Back. The page used to keep the open target in local state and draw
 * the opened page inline, so a search result was the one place in the app with no
 * URL to share.
 *
 * D71: the anchors keep their `href`, and the callbacks stay optional — with none,
 * a plain click is the browser following the hash, which is the same page.
 */
export function SearchView({
  onOpenVolume,
  onOpenCharacter,
  onOpenCreator,
}: {
  onOpenVolume?: (cvVolumeId: number) => void;
  onOpenCharacter?: (canonicalCharacterId: number) => void;
  onOpenCreator?: (canonicalCreatorId: number) => void;
}) {
  const [query, setQuery] = useState(currentParams().q ?? "");
  const [applied, setApplied] = useState(currentParams().q ?? "");

  useEffect(() => {
    syncParams({ q: applied }, "/search");
  }, [applied]);
  const [results, setResults] = useState<SearchResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  // 250ms of quiet per query, like Discover and the character search.
  useEffect(() => {
    const next = query.trim();
    if (next === applied) return;
    const timer = setTimeout(() => setApplied(next), 250);
    return () => clearTimeout(timer);
  }, [query, applied]);

  useEffect(() => {
    if (!applied) {
      setResults(null);
      setError(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    fetchSearch(applied, LIMIT)
      .then((payload) => {
        if (cancelled) return;
        setResults(payload);
        setError(null);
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
  }, [applied]);

  const total =
    (results?.series.length ?? 0) +
    (results?.characters.length ?? 0) +
    (results?.creators.length ?? 0);

  return (
    <section data-view-panel="search">
      <PageHeader
        title="Search"
        meta={applied ? searchMeta(total, applied) : "series, characters, creators"}
      />

      <div className="mb-6 flex flex-col gap-3 sm:flex-row sm:items-center">
        <label htmlFor="search-filter" className="sr-only">
          Search series, characters and creators
        </label>
        <div className="relative w-full max-w-xl">
          <IoSearchOutline className={searchIcon} />
          <input
            id="search-filter"
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Name or alias, e.g. Robin"
            aria-label="Search series, characters and creators"
            className={`${filterInput} pl-9`}
          />
        </div>
        {loading ? (
          <span className="font-mono text-xs tabular-nums text-dim">Searching…</span>
        ) : null}
      </div>

      {error ? (
        <p role="alert" className="mb-4 text-sm text-rose-400">
          {error}
        </p>
      ) : null}

      {/* D59: a first answer draws skeleton rows; a new query keeps the results that
          are on screen and dims them once the wait passes 150ms. */}
      {results === null && applied && loading ? (
        <GridSkeleton count={6} ratio="16 / 3" className="grid grid-cols-1 gap-3" label="Searching" />
      ) : null}

      <ResultsSwap pending={loading} shown={results !== null} surface="search">
        {results ? (
          <div className="grid items-start gap-x-8 @min-[55rem]:grid-cols-3">
            <Group title="Series" count={results.series.length}>
              {results.series.length === 0 ? (
                <p className="text-sm text-muted">No series matches.</p>
              ) : (
                <ul className="list-none p-0">
                  {results.series.map((item) => (
                    <li key={item.canonical_series_id}>
                      <a
                        href={volumeHref(item.cv_volume_id)}
                        data-series-result={item.canonical_series_id}
                        data-result-name={item.name}
                        onClick={(event) =>
                          plainClick(
                            event,
                            onOpenVolume && (() => onOpenVolume(item.cv_volume_id)),
                          )
                        }
                        className={rowClass}
                      >
                        {item.cover_url ? (
                          <FadeImage
                            src={item.cover_url}
                            className="aspect-[450/691] w-10 shrink-0 rounded-md"
                            // D197: the one unbounded list left — a query can match
                            // any number of rows, so these covers keep the old defer.
                            loading="lazy"
                          />
                        ) : (
                          <span
                            aria-hidden="true"
                            className="flex aspect-[450/691] w-10 shrink-0 items-end rounded-md bg-raised p-1 text-[0.53rem] font-semibold leading-none tracking-wide text-muted"
                          >
                            {initials(item.name)}
                          </span>
                        )}
                        {/* D116: two rows, the D78 editions shape. The name was
                            `truncate` beside a right-aligned count, so a long series
                            read "Batman: The Brave and the…" — the one thing the
                            result is about, cut. It wraps now, and the count sits
                            under it at the full width. */}
                        <span className="min-w-0 flex-1">
                          <span data-result-title className="block break-words text-body">
                            {item.name}
                          </span>
                          <span data-result-meta className={`mt-0.5 block ${rowMeta}`}>
                            {resultMeta(item.issue_count, item.read_count)}
                          </span>
                        </span>
                      </a>
                    </li>
                  ))}
                </ul>
              )}
            </Group>

            <Group title="Characters" count={results.characters.length}>
              {results.characters.length === 0 ? (
                <p className="text-sm text-muted">No character matches.</p>
              ) : (
                <ul className="list-none p-0">
                  {results.characters.map((item) => (
                    <li key={item.canonical_character_id}>
                      <a
                        href={characterHref(item.canonical_character_id)}
                        data-character-result={item.canonical_character_id}
                        data-result-name={item.name}
                        data-disambiguation={item.disambiguation ?? ""}
                        onClick={(event) =>
                          plainClick(
                            event,
                            onOpenCharacter &&
                              (() =>
                                onOpenCharacter(item.canonical_character_id)),
                          )
                        }
                        className={rowClass}
                      >
                        <span className="min-w-0 flex-1">
                          <span className="block [overflow-wrap:anywhere] text-body">{item.name}</span>
                          <span
                            data-result-detail=""
                            className="block [overflow-wrap:anywhere] text-xs text-muted"
                          >
                            {item.disambiguation ?? "no disambiguation"}
                            {item.matched_alias
                              ? ` · alias “${item.matched_alias}”`
                              : ""}
                          </span>
                        </span>
                      </a>
                    </li>
                  ))}
                </ul>
              )}
            </Group>

            <Group title="Creators" count={results.creators.length}>
              {results.creators.length === 0 ? (
                <p className="text-sm text-muted">No creator matches.</p>
              ) : (
                <ul className="list-none p-0">
                  {results.creators.map((item) => (
                    <li key={item.canonical_creator_id}>
                      <a
                        href={creatorHref(item.canonical_creator_id)}
                        data-creator-result={item.canonical_creator_id}
                        data-result-name={item.name}
                        data-result-alias={item.matched_alias ?? ""}
                        onClick={(event) =>
                          plainClick(
                            event,
                            onOpenCreator &&
                              (() => onOpenCreator(item.canonical_creator_id)),
                          )
                        }
                        className={rowClass}
                      >
                        <span className="min-w-0 flex-1">
                          <span className="block [overflow-wrap:anywhere] text-body">
                            {item.name || "Unnamed"}
                          </span>
                          {item.matched_alias ? (
                            <span className="block [overflow-wrap:anywhere] text-xs text-muted">
                              alias “{item.matched_alias}”
                            </span>
                          ) : null}
                        </span>
                        <span className={rowMeta}>{readLabel(item.read_issues)}</span>
                      </a>
                    </li>
                  ))}
                </ul>
              )}
            </Group>
          </div>
        ) : applied ? (
          <EmptyState
            action={
              <button type="button" className={buttonSecondary} onClick={() => setQuery("")}>
                Clear the search
              </button>
            }
          >
            Nothing on the shelf or in the catalogue answers “{applied}”.
          </EmptyState>
        ) : null}
      </ResultsSwap>
    </section>
  );
}
