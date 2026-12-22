import { useEffect, useRef, useState, type ReactNode } from "react";

import { useReducedMotion } from "../../lib/motion";
import {
  SWAP_DIM_AFTER_MS,
  type SwapPhase,
  swapContainerClass,
} from "../../lib/swapping";
import { filterSelect, mono } from "./kit";

/**
 * DESIGN.md, Components: Tabs — `border-b-2`, accent when active, a mono count
 * per tab. Below `md` the caller renders the same list as a native `select`
 * (Responsive), so this component stays a row of buttons.
 *
 * D61: the underline is its own element and it moves.
 *
 * A per-button `border-b-2 border-accent` can only switch colour — the accent appears
 * under one label and vanishes under the other, which is a jump. DESIGN.md's Motion
 * table says an underline, where one exists, moves by `transform`, so there is one
 * underline here, one pixel wide and scaled to the active label's width, sliding
 * between offsets at `base`.
 *
 * It is **measured on click only**: the offsets come from the button that was pressed,
 * in that render, and nowhere else. That is why the effect places the indicator without
 * a transition when the value changed for any other reason (a URL edit, a back button,
 * the first paint) — an indicator that animated itself into place on load would be the
 * one animation the Motion rules forbid outright: the one nobody asked for.
 */
export function Tabs<T extends string>({
  tabs,
  value,
  onChange,
  ariaLabel,
  className = "",
}: {
  tabs: { value: T; label: string; count?: number }[];
  value: T;
  onChange: (value: T) => void;
  ariaLabel?: string;
  /**
   * D149: a narrow screen turns a tab strip into one line that scrolls, and a caller
   * says so with `max-[48rem]:flex-nowrap max-[48rem]:w-max`. The strip's own row is
   * `flex-wrap` (the desktop wrap stands), so the no-wrap form has to be handed in
   * rather than guessed at.
   */
  className?: string;
}) {
  const list = useRef<HTMLDivElement>(null);
  const reduced = useReducedMotion();
  const [indicator, setIndicator] = useState<{ left: number; width: number } | null>(null);
  // Set by the click that starts a slide, cleared once the slide is over. A render
  // that finds it false places the underline instead of moving it.
  const [sliding, setSliding] = useState(false);

  useEffect(() => {
    const host = list.current;
    if (!host) return;
    const active = Array.from(
      host.querySelectorAll<HTMLElement>('[role="tab"]'),
    ).find((tab) => tab.getAttribute("aria-selected") === "true");
    if (!active) return;
    setIndicator({ left: active.offsetLeft, width: active.offsetWidth });
  }, [value, tabs.length]);

  useEffect(() => {
    if (!sliding) return;
    const timer = setTimeout(() => setSliding(false), 250);
    return () => clearTimeout(timer);
  }, [sliding]);

  return (
    <div
      ref={list}
      data-component="Tabs"
      role="tablist"
      aria-label={ariaLabel}
      className={`relative flex flex-wrap items-center gap-1 ${className}`}
    >
      {tabs.map((tab) => {
        const active = tab.value === value;
        return (
          <button
            key={tab.value}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => {
              if (tab.value === value) return;
              setSliding(true);
              onChange(tab.value);
            }}
            className={`flex items-center gap-1.5 border-b-2 border-transparent px-3 py-2 text-sm transition-colors ${
              active ? "text-accent" : "text-muted hover:text-body"
            }`}
          >
            {tab.label}
            {tab.count !== undefined ? (
              <span className={`${mono} ${active ? "text-accent-soft" : ""}`}>
                {tab.count.toLocaleString("en-GB")}
              </span>
            ) : null}
          </button>
        );
      })}
      <span
        aria-hidden="true"
        data-tab-indicator="true"
        data-sliding={sliding ? "true" : "false"}
        data-indicator-left={indicator?.left ?? 0}
        data-indicator-width={indicator?.width ?? 0}
        data-motion={reduced || !sliding ? "instant" : "animate"}
        style={{
          transform: indicator
            ? `translateX(${indicator.left}px) scaleX(${indicator.width})`
            : "scaleX(0)",
        }}
        className={`pointer-events-none absolute bottom-0 left-0 h-0.5 w-px origin-left bg-accent ${
          sliding && !reduced ? "transition-transform duration-base ease-out" : ""
        }`}
      />
    </div>
  );
}

/**
 * DESIGN.md, Components: Tabs, the small-screen form — a native `select` carrying
 * the same counts, because a row of eight tabs does not fit a phone.
 *
 * D61: a `select` has nothing to slide and nothing to cross-fade — the platform's own
 * picker is the interaction — so this stays exactly as it was. That is the "mobile
 * select unanimated" half of the item.
 */
export function TabSelect<T extends string>({
  tabs,
  value,
  onChange,
  ariaLabel,
}: {
  tabs: { value: T; label: string; count?: number }[];
  value: T;
  onChange: (value: T) => void;
  ariaLabel: string;
}) {
  return (
    <select
      data-component="TabSelect"
      aria-label={ariaLabel}
      value={value}
      onChange={(event) => onChange(event.target.value as T)}
      className={filterSelect}
    >
      {tabs.map((tab) => (
        <option key={tab.value} value={tab.value}>
          {tab.count === undefined ? tab.label : `${tab.label} (${tab.count})`}
        </option>
      ))}
    </select>
  );
}

/**
 * D61: the panel under a tab row arrives rather than snapping.
 *
 * A tab whose panel is fetched (Characters, Editions by kind, a volume's range) is
 * already handled by D59's `ResultsSwap`: it dims the old results after 150ms of
 * waiting and brightens on arrival. This is the other half — a panel that changes in
 * memory, with nothing to wait for. The new content paints at 60% and brightens over
 * one `fast` beat, which is the same arrival D59 uses, so the two never disagree about
 * what "arrived" looks like.
 *
 * The first paint is untouched: the phase starts idle, and only a *changed* value
 * starts the arrival. `data-tab-panel` carries the value so a test (and a reader
 * reading the DOM) can see which panel is on screen.
 *
 * D132: `pending` is the other half of the same rule, for a panel whose content is
 * fetched. A master–detail pane whose selection changed but whose payload is still on
 * the wire keeps the previous content mounted, and this dims it — after
 * `SWAP_DIM_AFTER_MS`, like D59's results, because a dim that flashes inside two frames
 * reads as a bug. Arrival then brightens it over `fast` through the existing
 * `arriving` phase, so the waiting and the arrival are one element's opacity and never
 * two stacked ones.
 */
export function TabPanel({
  value,
  children,
  className = "",
  pending = false,
}: {
  value: string;
  children: ReactNode;
  className?: string;
  /** D132: the content on screen belongs to an older key and is waiting to be replaced. */
  pending?: boolean;
}) {
  const [phase, setPhase] = useState<SwapPhase>("idle");
  const previous = useRef(value);

  // A fired-but-late timer must not paint over the arrival: the callback asks whether
  // the wait is still on, rather than trusting the moment it was scheduled.
  const waiting = useRef(pending);
  waiting.current = pending;

  useEffect(() => {
    if (!pending) {
      setPhase("idle");
      return;
    }
    const timer = window.setTimeout(() => {
      if (waiting.current) setPhase("dim");
    }, SWAP_DIM_AFTER_MS);
    return () => window.clearTimeout(timer);
  }, [pending]);

  useEffect(() => {
    if (previous.current === value) return;
    previous.current = value;
    // One frame at 60% with the transition already on the element, then back to full:
    // that pair is what the browser turns into a 150ms fade.
    setPhase("arriving");
  }, [value]);

  useEffect(() => {
    if (phase !== "arriving") return;
    const frame = requestAnimationFrame(() => setPhase("idle"));
    return () => cancelAnimationFrame(frame);
  }, [phase]);

  return (
    <div
      data-component="TabPanel"
      data-tab-panel={value}
      data-swap-phase={phase}
      className={`${swapContainerClass(phase)} ${className}`}
    >
      {children}
    </div>
  );
}
