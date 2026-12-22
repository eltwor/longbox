import { useCallback, useEffect, useRef, useState } from "react";

import {
  fetchCharacter,
  fetchCharacterVolumes,
  fetchCharacters,
  fetchMostRead,
  fetchPairVolumes,
  type CharacterPortrait,
  type CharacterScope,
  type CharacterVolumes,
  type MostReadData,
} from "./api";
import {
  PairPicker,
  type PickerChoice,
  type PickerOption,
  type PickerResults,
} from "./components/ui/PairPicker";
import { PageHeader } from "./components/ui/PageHeader";
import { PortraitCard } from "./components/ui/PortraitCard";
import { issueHref, volumeHref } from "./components/ui/EntityLink";
import { IssuePillList } from "./components/ui/IssuePillList";
import { TabSelect } from "./components/ui/Tabs";
import { VolumeGroupRow } from "./components/ui/VolumeGroupRow";
import { buttonSecondary, monoMuted, sectionTitle, volumeGrid } from "./components/ui/kit";
import { CharacterPage as CharacterDetailView } from "./CharacterPage";
import {
  catalogLabel,
  defaultOpen,
  filterReadGroups,
  groupMeta,
  landingLine,
  openGroupFor,
  pairLine,
  pillIssues,
  resultTitle,
  showMoreLabel,
  shownTotals,
} from "./lib/characters";
import { errorMessage } from "./lib/errors";
import { thousands } from "./lib/text";
import { useRoute } from "./router";

const MOST_READ_PAGE = 24;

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

/** A picked id, resolved to the chip the picker would have drawn. */
function choiceFor(portrait: {
  canonical_character_id: number;
  name: string;
  disambiguation: string | null;
  read_issues: number;
}): PickerChoice {
  return {
    id: portrait.canonical_character_id,
    name: portrait.name,
    disambiguation: portrait.disambiguation,
    readCount: portrait.read_issues,
    key: String(portrait.canonical_character_id),
  };
}

/**
 * D5's landing: the pair picker at the top, because two characters is what this
 * page is for, and "Most read" below it — the people this shelf knows best — for
 * a reader who has not come with a name in mind.
 *
 * A picked character replaces the grid with results, in place: the picker stays,
 * so trying another pair costs one click, not a page load.
 */
export function CharactersView({
  initialOpen = null,
  onOpenChange,
  onFindPair,
  onOpenVolume,
  onOpenIssue,
}: {
  /** From the URL: `/characters/{id}` is this view with a page open. */
  initialOpen?: number | null;
  onOpenChange?: (id: number | null) => void;
  /** "Find with another character" on the detail page comes back here. */
  onFindPair?: (id: number) => void;
  /** D19: the pair results' rows and chips open a volume and an issue. */
  onOpenVolume?: (cvVolumeId: number) => void;
  onOpenIssue?: (canonicalIssueId: number) => void;
} = {}) {
  const route = useRoute();
  const [open, setOpen] = useState<number | null>(initialOpen);
  const [first, setFirst] = useState<PickerChoice | null>(null);
  const [second, setSecond] = useState<PickerChoice | null>(null);
  const [scope, setScope] = useState<Scope>("shelf");
  // C5: the read-only issue filter on the pair results. Off by default; it
  // narrows the payload already fetched, so toggling it costs no request.
  const [readOnly, setReadOnly] = useState(false);
  const [results, setResults] = useState<CharacterVolumes | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [mostRead, setMostRead] = useState<MostReadData | null>(null);
  const [mostReadError, setMostReadError] = useState<string | null>(null);
  const [openGroup, setOpenGroup] = useState<number | null>(null);
  const prefilled = useRef(false);

  useEffect(() => {
    setOpen(initialOpen);
  }, [initialOpen]);

  // The landing's grid. One read, and its two counts are the header's mono line.
  useEffect(() => {
    let cancelled = false;
    fetchMostRead(MOST_READ_PAGE, 0)
      .then((payload) => {
        if (!cancelled) setMostRead(payload);
      })
      .catch((reason: unknown) => {
        if (!cancelled) setMostReadError(errorMessage(reason));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // `#/characters?a=1&b=2` is a pair someone can bookmark, and the detail page's
  // "Find with another character" is exactly that URL with one id in it.
  const urlFirst = Number(route.params.a ?? "");
  const urlSecond = Number(route.params.b ?? "");
  useEffect(() => {
    if (prefilled.current) return;
    if (!Number.isFinite(urlFirst) || urlFirst <= 0) return;
    prefilled.current = true;
    const wanted = [{ id: urlFirst, set: setFirst }];
    if (Number.isFinite(urlSecond) && urlSecond > 0) {
      wanted.push({ id: urlSecond, set: setSecond });
    }
    for (const item of wanted) {
      fetchCharacter(item.id)
        .then((detail) =>
          item.set(
            choiceFor({
              canonical_character_id: detail.canonical_character_id,
              name: detail.name,
              disambiguation: detail.disambiguation,
              read_issues: detail.read_issues,
            }),
          ),
        )
        .catch(() => undefined);
    }
  }, [urlFirst, urlSecond]);

  const search = useCallback(async (term: string): Promise<PickerResults> => {
    // The shelf first: the default filter is "the characters you own something of",
    // and the catalogue's matches are counted, not listed, until asked for.
    const shelf = await fetchCharacters(term, 1, 16, "shelf" as CharacterScope);
    const options: PickerOption[] = shelf.items.map((item) => ({
      id: item.canonical_character_id,
      name: item.name,
      // The alias that matched is the disambiguation a reader needs: they typed
      // "Batman" and the row must say why this person is the answer.
      disambiguation: item.matched_alias ?? item.disambiguation,
      readCount: item.read_issues,
      group: "shelf" as const,
    }));
    if (shelf.catalog_total > 0) {
      const catalog = await fetchCharacters(term, 1, 8, "catalog");
      for (const item of catalog.items) {
        options.push({
          id: item.canonical_character_id,
          name: item.name,
          disambiguation: item.matched_alias ?? item.disambiguation,
          readCount: item.read_issues,
          group: "catalog" as const,
        });
      }
    }
    return { options, catalogCount: shelf.catalog_total };
  }, []);

  const firstId = first?.id ?? null;
  const secondId = second?.id ?? null;
  useEffect(() => {
    if (firstId === null) {
      setResults(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    const request =
      secondId === null
        ? fetchCharacterVolumes(firstId, scope)
        : fetchPairVolumes(firstId, secondId, scope);
    request
      .then((payload) => {
        if (cancelled) return;
        setResults(payload);
        setError(null);
        setOpenGroup(defaultOpen(payload.groups));
      })
      .catch((reason: unknown) => {
        if (cancelled) return;
        setError(errorMessage(reason));
        setResults(null);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [firstId, secondId, scope]);

  if (open !== null) {
    return (
      <CharacterDetailView
        characterId={open}
        onOpenVolume={onOpenVolume}
        onOpenIssue={onOpenIssue}
        onBack={() => {
          setOpen(null);
          onOpenChange?.(null);
        }}
        backHref="#/characters"
        onFindPair={(id) => {
          setOpen(null);
          onOpenChange?.(null);
          onFindPair?.(id);
        }}
      />
    );
  }

  const counts = mostRead;
  // C5a: the scope tabs always count the scope itself — their totals are the
  // truthful unfiltered scope counts, with the read filter on or off; the
  // filtered result line above is separate and matches the rows on screen (the
  // DESIGN/Library filtered-totals pattern).
  const scopes = results
    ? [
        {
          value: "shelf" as Scope,
          label: "On the shelf",
          count: results.shelf.issues,
        },
        {
          value: "all" as Scope,
          label: "All appearances",
          count: results.appearances.issues,
        },
      ]
    : [];
  const shownGroups = results ? filterReadGroups(results.groups, readOnly) : [];
  const totals = shownTotals(shownGroups);
  const openId = openGroupFor(shownGroups, openGroup, readOnly);
  const shown = mostRead?.items.length ?? 0;
  const more = mostRead ? showMoreLabel(mostRead.total, shown) : null;

  async function loadMore() {
    if (!mostRead) return;
    try {
      const next = await fetchMostRead(MOST_READ_PAGE, mostRead.items.length);
      setMostRead({ ...next, items: [...mostRead.items, ...next.items] });
    } catch (reason: unknown) {
      setMostReadError(errorMessage(reason));
    }
  }

  return (
    <section data-view-panel="characters">
      <PageHeader
        title="Characters"
        meta={
          counts
            ? landingLine(counts.characters_read, counts.characters_on_shelf)
            : undefined
        }
      />

      <div data-pair-picker className="mb-8">
        <PairPicker
          first={first}
          second={second}
          onPickFirst={(choice) => {
            setFirst(choice);
            setSecond(null);
            setResults(null);
          }}
          onPickSecond={setSecond}
          onSearch={search}
        />
      </div>

      {error ? (
        <p role="alert" className="mb-4 text-sm text-rose-400">
          {error}
        </p>
      ) : null}

      {first === null ? (
        <section data-most-read>
          <div className="mb-3 flex items-baseline justify-between gap-4">
            <h2 className={sectionTitle}>Most read</h2>
            <span className={monoMuted}>
              {mostRead ? `${thousands(shown)} of ${thousands(mostRead.total)}` : "Loading…"}
            </span>
          </div>
          {mostReadError ? (
            <p role="alert" className="text-sm text-rose-400">
              {mostReadError}
            </p>
          ) : null}
          {mostRead && mostRead.items.length === 0 ? (
            <p className="text-sm text-muted">
              No character has a read issue yet. Pick a name above to look one up.
            </p>
          ) : null}
          <div className={volumeGrid}>
            {(mostRead?.items ?? []).map((portrait: CharacterPortrait) => (
              <PortraitCard
                key={portrait.canonical_character_id}
                name={portrait.name}
                realName={portrait.disambiguation}
                cover={portrait.cover_url}
                readCount={portrait.read_issues}
                issueCount={portrait.owned_issues}
                href={`#/characters/${portrait.canonical_character_id}`}
                onOpen={() => {
                  setOpen(portrait.canonical_character_id);
                  onOpenChange?.(portrait.canonical_character_id);
                }}
              />
            ))}
          </div>
          {more ? (
            <div className="mt-6">
              <button
                type="button"
                data-show-more
                onClick={() => void loadMore()}
                className={buttonSecondary}
              >
                {more}
              </button>
            </div>
          ) : null}
        </section>
      ) : (
        <section data-character-results>
          <div className="mb-4">
            <h2 data-result-title className="font-display text-xl font-medium text-body">
              {results === null ? (
                "…"
              ) : results.b === null ? (
                // One character: the title is the way to their own page. A pair has
                // no single page to open, so it stays text.
                <button
                  type="button"
                  data-open-character
                  onClick={() => {
                    setOpen(results.a.id);
                    onOpenChange?.(results.a.id);
                  }}
                  className="transition-colors hover:text-accent hover:underline hover:underline-offset-4"
                >
                  {results.a.name}
                </button>
              ) : (
                resultTitle(results.a.name, results.b.name)
              )}
            </h2>
            <p data-result-counts className={monoMuted}>
              {results
                ? readOnly
                  ? pairLine(totals.issues, totals.volumes)
                  : pairLine(results.total_issues, results.total_volumes)
                : loading
                  ? "Loading…"
                  : ""}
            </p>
          </div>

          <div className="flex w-fit max-w-full flex-wrap items-center gap-2">
            <TabSelect
              tabs={scopes}
              value={scope}
              onChange={(next) => setScope(next)}
              ariaLabel="Issue scope"
            />
            {results === null ? null : (
              <FilterToggle
                label="Read issues only"
                pressed={readOnly}
                onChange={setReadOnly}
              />
            )}
          </div>

          {results === null ? (
            loading ? (
              <p className={monoMuted}>Loading…</p>
            ) : null
          ) : shownGroups.length === 0 ? (
            <p className="mt-4 text-sm text-muted">
              No {scope === "shelf" ? "shelf " : ""}issue
              {readOnly && results.groups.length > 0 ? " marked read" : ""} carries{" "}
              {results.b ? "both characters" : "this character"} in the index.
            </p>
          ) : (
            <ul className="mt-2">
              {shownGroups.map((group) => (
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
                  <IssuePillList
                    issues={pillIssues(
                      group.issues,
                      onOpenIssue
                        ? (id) => ({
                            href: issueHref(id),
                            onOpen: () => onOpenIssue(id),
                          })
                        : undefined,
                    )}
                  />
                </VolumeGroupRow>
              ))}
            </ul>
          )}
        </section>
      )}
    </section>
  );
}
