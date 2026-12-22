import { useEffect, useRef, useState } from "react";

import { durationMs, useReducedMotion } from "../../lib/motion";
import { usePresence } from "../../lib/presence";
import { menuMotion } from "./OverflowMenu";
import { TabPanel } from "./Tabs";

import { shadowModal, input, label as labelClass } from "./kit";

/** One typeahead result. No ids reach the DOM: the name and its disambiguation do. */
export type PickerOption = {
  name: string;
  disambiguation?: string | null;
  readCount?: number;
  cover?: string | null;
  /**
   * D5: the shelf's matches come first; a catalogue-only match sits behind the
   * "Catalog only" row, because a reader typing a name means the one they own.
   */
  group?: "shelf" | "catalog";
  /** Carried for the page's next request, never printed. */
  id?: number;
};

export type PickerChoice = PickerOption & { key: string };

/** What a search may answer: rows, and how many matches it is not showing. */
export type PickerResults = {
  options: PickerOption[];
  /** Matches in the catalogue but not on the shelf. */
  catalogCount?: number;
};

export type PickerSearch = (
  query: string,
) => PickerOption[] | PickerResults | Promise<PickerOption[] | PickerResults>;

/** DESIGN.md pattern 14: at most eight rows in the typeahead. */
export const PICKER_ROWS = 8;

/**
 * DESIGN.md pattern 14: two characters side by side, one answer.
 *
 * The component owns the interaction — typing, debouncing, arrow keys, Escape —
 * and the caller owns the data: `onSearch` is a plain callback, so nothing here
 * fetches, and the kitchen can hand it a fixed list. Slot 2 stays disabled until
 * slot 1 holds a character, because a pair needs a first.
 */
export function PairPicker({
  first,
  second,
  onPickFirst,
  onPickSecond,
  onSearch,
  ariaLabel = "Find issues with two characters",
}: {
  first: PickerChoice | null;
  second: PickerChoice | null;
  onPickFirst: (choice: PickerChoice | null) => void;
  onPickSecond: (choice: PickerChoice | null) => void;
  onSearch: PickerSearch;
  ariaLabel?: string;
}) {
  return (
    <div data-component="PairPicker" aria-label={ariaLabel} className="grid grid-cols-1 gap-3 sm:grid-cols-2">
      <PickerSlot
        label="Character"
        choice={first}
        onPick={onPickFirst}
        onSearch={onSearch}
        disabled={false}
      />
      <PickerSlot
        label="Second character (optional)"
        choice={second}
        onPick={onPickSecond}
        onSearch={onSearch}
        disabled={first === null}
      />
    </div>
  );
}

function PickerSlot({
  label,
  choice,
  onPick,
  onSearch,
  disabled,
}: {
  label: string;
  choice: PickerChoice | null;
  onPick: (choice: PickerChoice | null) => void;
  onSearch: PickerSearch;
  disabled: boolean;
}) {
  const [query, setQuery] = useState("");
  const [options, setOptions] = useState<PickerOption[]>([]);
  const [catalogCount, setCatalogCount] = useState(0);
  const [catalogOpen, setCatalogOpen] = useState(false);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const term = query.trim();
    if (term === "") {
      setOptions([]);
      setCatalogCount(0);
      return;
    }
    const timer = setTimeout(() => {
      Promise.resolve(onSearch(term))
        .then((found) => {
          const results = Array.isArray(found) ? { options: found } : found;
          setOptions(results.options);
          setCatalogCount(results.catalogCount ?? 0);
        })
        .catch(() => {
          setOptions([]);
          setCatalogCount(0);
        });
    }, 250);
    return () => clearTimeout(timer);
  }, [query, onSearch]);

  const shelf = options
    .filter((option) => option.group !== "catalog")
    .slice(0, PICKER_ROWS);
  const catalog = options.filter((option) => option.group === "catalog");
  const visible = catalogOpen ? [...shelf, ...catalog.slice(0, PICKER_ROWS)] : shelf;
  // D62: the chosen chip arrives small and settles — 0.9 to 1 over `fast`. Only an
  // arrival animates: a chip that is already there on first paint does not grow.
  const [chipSettled, setChipSettled] = useState(false);
  const hadChoice = useRef(false);

  useEffect(() => {
    if (!choice) {
      hadChoice.current = false;
      setChipSettled(false);
      return;
    }
    if (hadChoice.current) return;
    hadChoice.current = true;
    const frame = requestAnimationFrame(() => setChipSettled(true));
    return () => cancelAnimationFrame(frame);
  }, [choice]);
  // D60: the typeahead leaves like the overflow menu — same recipe, same helper.
  const reduced = useReducedMotion();
  const hasResults = visible.length + (catalogCount > 0 ? 1 : 0) > 0;
  const presence = usePresence(open && hasResults, durationMs("press"));

  const choose = (option: PickerOption) => {
    onPick({ ...option, key: String(option.id ?? option.name) });
    setQuery("");
    setOptions([]);
    setCatalogCount(0);
    setCatalogOpen(false);
    setOpen(false);
  };

  return (
    <div
      data-picker-slot={disabled ? "locked" : "unlocked"}
      data-motion={reduced ? "instant" : "animate"}
      // D62: the second slot waits dimmed and comes up when the first character is
      // chosen. Opacity only, so the reduced-motion reader keeps the signal.
      className={`relative transition-opacity duration-fast ease-out ${
        disabled ? "opacity-40" : "opacity-100"
      }`}
    >
      <p className={labelClass}>{label}</p>
      {choice ? (
        <div
          data-picker-chip={choice.name}
          data-motion={reduced ? "instant" : "animate"}
          className={`mt-1 inline-flex origin-left items-center gap-2 rounded-lg border border-line bg-surface py-1 pl-1 pr-2 text-sm text-body ${
            reduced ? "" : "transition-[transform,translate,scale,rotate] duration-fast ease-out"
          } ${chipSettled || reduced ? "scale-100" : "scale-90"}`}
        >
          {choice.cover ? (
            <img src={choice.cover} alt="" className="h-6 w-6 shrink-0 rounded-full object-cover" />
          ) : (
            <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-raised text-[10px] font-semibold text-muted">
              {choice.name.slice(0, 1).toUpperCase()}
            </span>
          )}
          <span>{choice.name}</span>
          <button
            type="button"
            aria-label={`Clear ${choice.name}`}
            onClick={() => onPick(null)}
            className="h-4 w-4 text-dim transition-colors hover:text-body"
          >
            ×
          </button>
        </div>
      ) : (
        <div className="relative mt-1">
          <input
            aria-label={label}
            disabled={disabled}
            value={query}
            placeholder={disabled ? "Pick the first character" : "Type a name…"}
            onFocus={() => setOpen(true)}
            onChange={(event) => {
              setQuery(event.target.value);
              setOpen(true);
            }}
            onKeyDown={(event) => {
              if (event.key === "Escape") setOpen(false);
              if (event.key === "Enter" && visible[0]) choose(visible[0]);
            }}
            className={`${input} w-full`}
          />
          {presence.mounted ? (
            <div
              role="listbox"
              aria-label={`${label} results`}
              data-state={presence.phase}
              data-motion={reduced ? "instant" : "animate"}
              onTransitionEnd={presence.onTransitionEnd}
              className={`absolute z-50 mt-1 w-full rounded-xl border border-line bg-surface p-1 ${shadowModal} ${menuMotion(presence, reduced)}`}
            >
              <TabPanel value={visible.map((option) => option.name).join("|")}>
              {visible.map((option) => (
                <button
                  key={`${option.group ?? "shelf"}:${option.id ?? option.name}`}
                  type="button"
                  role="option"
                  aria-selected={false}
                  data-picker-option
                  data-picker-id={option.id === undefined ? undefined : String(option.id)}
                  data-picker-name={option.name}
                  onClick={() => choose(option)}
                  className="flex w-full items-baseline gap-2 rounded-md px-2.5 py-1.5 text-left text-sm hover:bg-raised"
                >
                  <span className="text-body">{option.name}</span>
                  {option.disambiguation ? (
                    <span className="text-xs text-dim">{option.disambiguation}</span>
                  ) : null}
                  {option.readCount !== undefined ? (
                    <span className="ml-auto font-mono text-xs tabular-nums text-muted">
                      {option.readCount.toLocaleString("en-GB")} read
                    </span>
                  ) : null}
                </button>
              ))}
              {/* D5: the catalogue's matches are behind one row, collapsed, so the
                  first rows are always the characters this shelf holds. */}
              {catalogCount > 0 && !catalogOpen ? (
                <button
                  type="button"
                  data-picker-catalog
                  aria-expanded={false}
                  onClick={() => setCatalogOpen(true)}
                  className="flex w-full items-baseline gap-2 rounded-md px-2.5 py-1.5 text-left text-sm text-muted transition-colors hover:bg-raised hover:text-body"
                >
                  Catalog only · {catalogCount.toLocaleString("en-GB")}
                </button>
              ) : null}
              </TabPanel>
            </div>
          ) : null}
        </div>
      )}
    </div>
  );
}
