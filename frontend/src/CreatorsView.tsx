import { useEffect, useMemo, useRef, useState } from "react";
import { IoStar, IoStarOutline } from "react-icons/io5";

import {
  fetchCreatorIndex,
  setCreatorFavourite,
  type CreatorItem,
} from "./api";
import { CreatorPage } from "./CreatorPage";
import { MasterDetail, MasterRow } from "./components/ui/MasterDetail";
import { PageHeader } from "./components/ui/PageHeader";
import { TabSelect } from "./components/ui/Tabs";
import { label as labelClass, mono } from "./components/ui/kit";
import {
  CREATOR_TABS,
  TAB_LABELS,
  panelCount,
  readLabel,
  roleLetters,
  type CreatorTab,
} from "./lib/creators";
import { errorMessage } from "./lib/errors";
import { Toast, useToast } from "./Toast";

const PAGE = 50;

/** A pressed/unpressed filter, in the Chip component's two states. */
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
 * Creators (D7): pattern 5's master–detail with a read-first panel.
 *
 * The panel is the question and the pane is the answer: search on the left ranked
 * by how much of them this shelf has read, the person's volumes and issue chips on
 * the right. No row draws a bar — the count is a mono number, because DESIGN.md's
 * Not inherited section bans a rate behind a row.
 */
export function CreatorsView({
  initialOpen = null,
  onOpenChange,
  onOpenIssue,
  onOpenVolume,
}: {
  /** From the URL: `/creators/{id}` is this view with a person open. */
  initialOpen?: number | null;
  onOpenChange?: (id: number | null) => void;
  onOpenIssue?: (issueId: number) => void;
  /** D19: the volume a grouped row's name opens. */
  onOpenVolume?: (cvVolumeId: number) => void;
} = {}) {
  const [query, setQuery] = useState("");
  const [applied, setApplied] = useState("");
  const [tab, setTab] = useState<CreatorTab>("all");
  const [creative, setCreative] = useState(true);
  const [readOnly, setReadOnly] = useState(true);
  const [favourites, setFavourites] = useState(false);
  const [limit, setLimit] = useState(PAGE);
  const [items, setItems] = useState<CreatorItem[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<number | null>(initialOpen);
  // D132: which person's pane is actually on screen. The pane is fetched, so this lags
  // the selection by one request and the master–detail animates the arrival, not the
  // click.
  const [readyKey, setReadyKey] = useState("");
  const { toast, show } = useToast();
  const search = useRef<HTMLInputElement>(null);

  // The URL can change without this component unmounting (Back, forward, a
  // hand-edited address), so the prop wins when it does.
  useEffect(() => {
    setOpen(initialOpen);
  }, [initialOpen]);

  // D31 recipe: from md up the pane is half the page, so opening the first person
  // saves a click and shows what the pane is for. It happens once, it never writes
  // the URL (Back stays a Back), and pressing the pane's Back ends it.
  //
  // The query is the layout's own breakpoint. jsdom has no media queries, so the
  // window width stands in for them there.
  const [autoPicked, setAutoPicked] = useState(false);
  useEffect(() => {
    if (autoPicked) return;
    if (initialOpen !== null || open !== null) {
      setAutoPicked(true);
      return;
    }
    if (items === null || items.length === 0) return;
    const wide =
      typeof window.matchMedia === "function"
        ? window.matchMedia("(min-width: 48rem)").matches
        : window.innerWidth >= 768;
    if (!wide) return;
    setAutoPicked(true);
    setOpen(items[0].canonical_creator_id);
  }, [autoPicked, initialOpen, open, items]);

  // 250ms of quiet per query, like Discover and Characters: one request, not one
  // per keystroke.
  useEffect(() => {
    const next = query.trim();
    if (next === applied) return;
    const timer = setTimeout(() => {
      setApplied(next);
      setLimit(PAGE);
    }, 250);
    return () => clearTimeout(timer);
  }, [query, applied]);

  // "/" focuses the search, the panel's own shortcut: it is the only input on the
  // page, and a reader with 20,915 creators in the index should not have to tab.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const typing =
        target?.tagName === "INPUT" ||
        target?.tagName === "TEXTAREA" ||
        target?.tagName === "SELECT";
      if (event.key === "/" && !typing) {
        event.preventDefault();
        search.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    let cancelled = false;
    fetchCreatorIndex({ q: applied, group: tab, creative, readOnly, favourites, limit })
      .then((payload) => {
        if (cancelled) return;
        setItems(payload.items);
        setTotal(payload.total);
        setError(null);
      })
      .catch((reason: unknown) => {
        if (cancelled) return;
        setError(errorMessage(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [applied, tab, creative, readOnly, favourites, limit]);

  async function toggleFavourite(creatorId: number, favourite: boolean) {
    setBusy(true);
    try {
      await setCreatorFavourite(creatorId, favourite);
      // One refetch after the write; nothing optimistic is shown.
      const payload = await fetchCreatorIndex({
        q: applied,
        group: tab,
        creative,
        readOnly,
        favourites,
        limit,
      });
      setItems(payload.items);
      setTotal(payload.total);
      show("success", favourite ? "Added favourite" : "Removed favourite");
    } catch (reason: unknown) {
      show("error", errorMessage(reason));
    } finally {
      setBusy(false);
    }
  }

  const rows = useMemo(
    () =>
      (items ?? []).map((item) => {
        const letters = roleLetters(item.groups);
        return (
          <div key={item.canonical_creator_id} className="flex items-center">
            <div className="min-w-0 flex-1">
              <MasterRow
                active={open === item.canonical_creator_id}
                onSelect={() => {
                  setOpen(item.canonical_creator_id);
                  onOpenChange?.(item.canonical_creator_id);
                }}
                name={item.name || "Unnamed"}
                meta={
                  <span className="flex items-center gap-1.5">
                    <span data-role-letters className={`flex gap-0.5 ${labelClass} font-bold`}>
                      {letters.map((letter) => (
                        <span
                          key={letter.letter}
                          data-role-letter={letter.letter}
                          title={letter.title}
                          className={tab !== "all" && letter.group.toLowerCase() === tab ? "text-accent" : "text-dim"}
                        >
                          {letter.letter}
                        </span>
                      ))}
                    </span>
                    {/* Right-aligned by the row's own flex: the count is last. */}
                    <span data-read-count={item.read_issues} className="min-w-7 text-right">
                      {readLabel(item.read_issues)}
                    </span>
                  </span>
                }
              />
            </div>
            <button
              type="button"
              data-favourite-toggle={item.canonical_creator_id}
              data-favourite={item.favourite ? "true" : "false"}
              aria-label={item.favourite ? "Remove favourite" : "Add favourite"}
              aria-pressed={item.favourite}
              disabled={busy}
              onClick={() =>
                void toggleFavourite(item.canonical_creator_id, !item.favourite)
              }
              className={`mr-1 grid size-10 shrink-0 place-items-center rounded transition-colors disabled:opacity-40 ${
                item.favourite ? "text-accent" : "text-dim hover:text-accent"
              }`}
            >
              {item.favourite ? (
                <IoStar className="h-3.5 w-3.5" />
              ) : (
                <IoStarOutline className="h-3.5 w-3.5" />
              )}
            </button>
          </div>
        );
      }),
    // The rows close over the tab and the busy flag; the items are the data.
    [items, open, tab, busy],
  );

  const tabs = CREATOR_TABS.map((value) => ({ value, label: TAB_LABELS[value] }));

  return (
    <section data-view-panel="creators">
      <PageHeader
        title="Creators"
        actions={
          <div className="hidden md:block">
            <TabSelect
              tabs={tabs}
              value={tab}
              onChange={(value) => {
                setTab(value);
                setLimit(PAGE);
              }}
              ariaLabel="Roles"
            />
          </div>
        }
      />

      <div className="mb-5 flex flex-col gap-2 md:flex-row md:items-center">
        <div className="flex flex-wrap items-center gap-1.5">
          <FilterToggle
            label="Creative credits only"
            pressed={creative}
            onChange={(value) => {
              setCreative(value);
              setLimit(PAGE);
            }}
          />
          <FilterToggle
            label="Read issues only"
            pressed={readOnly}
            onChange={(value) => {
              setReadOnly(value);
              setLimit(PAGE);
            }}
          />
          <FilterToggle
            label="Favourites only"
            pressed={favourites}
            onChange={(value) => {
              setFavourites(value);
              setLimit(PAGE);
            }}
          />
        </div>
        <span data-panel-count className={`ml-auto ${mono}`}>
          {panelCount(total)}
        </span>
      </div>

      {error ? (
        <p role="alert" className="mb-4 text-sm text-rose-400">
          {error}
        </p>
      ) : null}

      <MasterDetail
        label="Creators"
        panelLabel={items === null ? "Loading…" : applied ? "Matches" : "Most read"}
        detailOpen={open !== null}
        detailKey={open === null ? "" : String(open)}
        readyKey={open === null ? "" : readyKey}
        detailOrder={(items ?? []).map((item) => String(item.canonical_creator_id))}
        onBack={() => {
          setOpen(null);
          onOpenChange?.(null);
        }}
        backHref="#/creators"
        backLabel="Creators"
        filter={{
          value: query,
          onChange: setQuery,
          placeholder: "Search creators…",
          inputRef: search,
        }}
        // D149: Mobile density, Creators — the pane's filter and its sort are one
        // control row below md, so the roles select sits beside the search box rather
        // than in a second stack above the list.
        filterAside={
          <div className="md:hidden">
            <TabSelect
              tabs={tabs}
              value={tab}
              onChange={(value) => {
                setTab(value);
                setLimit(PAGE);
              }}
              ariaLabel="Roles"
            />
          </div>
        }
        rows={
          <>
            {rows}
            {items !== null && items.length === 0 ? (
              <p className="px-2.5 py-5 text-sm text-muted">
                {applied
                  ? `No creator matches “${applied}”.`
                  : "No creator has a read credit with these filters."}
              </p>
            ) : null}
            {items !== null && items.length < total ? (
              <button
                type="button"
                data-show-more
                onClick={() => setLimit(limit + PAGE)}
                className="px-2.5 py-3 text-sm text-muted transition-colors hover:text-accent"
              >
                Show more people
              </button>
            ) : null}
          </>
        }
        detail={
          open === null ? (
            <p className="py-10 text-sm text-muted">
              {items === null
                ? "Loading…"
                : `Pick a person to see the issues they worked on. ${panelCount(total)} here.`}
            </p>
          ) : (
            <CreatorPage
              creatorId={open}
              group={tab}
              readOnly={readOnly}
              creativeOnly={creative}
              onBack={() => {
                setOpen(null);
                onOpenChange?.(null);
              }}
              backHref="#/creators"
              // D149: the pane draws its own Back below md, so the page inside it
              // must not draw a second one.
              backWhen="wide"
              onOpenIssue={onOpenIssue}
              onOpenVolume={onOpenVolume}
              onReady={setReadyKey}
            />
          )
        }
      />

      <Toast toast={toast} />
    </section>
  );
}
