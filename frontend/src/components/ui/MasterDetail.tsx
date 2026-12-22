import { useEffect, useRef, useState, type ReactNode, type RefObject } from "react";

import { TabPanel } from "./Tabs";
import { backLink, input, label as labelClass, motionEnter } from "./kit";
import {
  detailSlideClass,
  detailSlideDirection,
  type DetailSlide,
} from "../../lib/swapping";
import { plainClick } from "./EntityLink";
import { CoverThumb } from "./CoverThumb";

/**
 * DESIGN.md pattern 5: master–detail for Editions and Creators.
 *
 * The list is its own `bg-surface` panel with its own scroll, sticky from `md`;
 * the detail is the rest. Below `md` it is one pane at a time — the caller says
 * whether the detail is open, because only the caller knows if a row is chosen.
 *
 * D62: the panes move. Below `md` the pane that arrives slides 24px in from the side it
 * came from and fades over `base`, and Back is the same movement the other way — a
 * switch that only swaps visibility leaves the reader unsure whether they went forward
 * or back. From `md` up both panes are always on screen, so there is nothing to slide:
 * the detail cross-fades its own content at `fast` when the chosen row changes, which is
 * the same arrival `TabPanel` gives a page's panel. `data-motion-move` marks the two
 * panes, so the reduce block zeroes the 24px and keeps the fade.
 *
 * D116: on desktop the detail *content* slides too. The owner asked for the pop when a
 * selection changes — edition to edition — and a cross-fade alone does not say which
 * way he moved. DESIGN.md's desktop row says cross-fade and never slide; the prompt
 * wins for this turn and the drift is recorded in reports/D116.md.
 *
 * D132: the owner's correction was that the pop was invisible, because a fetched pane
 * blanked to "Loading…" the moment the selection changed, so the slide played over an
 * empty box. The pane's callers now keep the previous payload mounted and tell this
 * component which key is really on screen (`readyKey`): the slide and the panel's
 * arrival fade wait for that key, and the panel dims at `SWAP_DIM_AFTER_MS` while the
 * next one is on the wire. That is D59's rule — the previous results stay mounted, the
 * dim waits 150ms, arrival brightens — applied to the pane instead of a grid.
 */
export function MasterDetail({
  label,
  panelLabel,
  count,
  filter,
  filterAside,
  rows,
  detail,
  detailOpen,
  onBack,
  backHref = "#",
  backLabel,
  detailKey = "",
  readyKey,
  detailOrder,
}: {
  /** The panel's aria-label, e.g. "Editions". */
  label: string;
  /** The mono count in the panel header, e.g. "12 editions". */
  panelLabel?: ReactNode;
  count?: number;
  /**
   * D149: a second control for the pane's own row below `md` — Creators puts its roles
   * `<select>` here so the filter and the sort are one row on a phone rather than two
   * stacked controls. Above `md` the caller hides it.
   */
  filterAside?: ReactNode;
  filter?: {
    value: string;
    onChange: (value: string) => void;
    placeholder?: string;
    /** The caller owns the shortcut ("/" focuses it), so the caller owns the ref. */
    inputRef?: RefObject<HTMLInputElement | null>;
  };
  rows: ReactNode;
  detail: ReactNode;
  detailOpen: boolean;
  onBack?: () => void;
  /** D70: the address Back names when the app has no history to pop. */
  backHref?: string;
  backLabel?: string;
  /** D62: which row the detail shows. A change cross-fades the pane at `fast`. */
  detailKey?: string;
  /**
   * D132: the key whose content is actually on screen. The pane animates *that* — the
   * slide and the arrival fade fire when the new payload lands, not when the reader
   * clicks, because on a fetched pane the click only starts a wait. Callers that pass
   * nothing keep D62/D116's behaviour: the animation follows `detailKey`.
   */
  readyKey?: string;
  /**
   * D116: the keys of the rows, in the order they are drawn. A selection change moves
   * the new content in from the side it came from, which needs to know which of the
   * two rows was further down the list.
   */
  detailOrder?: string[];
}) {
  const [pane, setPane] = useState<"idle" | "detail" | "list">("idle");
  const [detailSlide, setDetailSlide] = useState<DetailSlide>("idle");
  const wasOpen = useRef(detailOpen);
  // D132: the key the pane animates. With a `readyKey` that is the content on screen —
  // the old person while their successor is on the wire, then the new one — so the
  // slide and the fade play over something a reader can see. `pending` is the same fact
  // told to the panel, which dims until it can be replaced.
  const settled = readyKey === undefined ? (detailKey ?? "") : readyKey;
  const pending = readyKey !== undefined && readyKey !== (detailKey ?? "");
  const wasKey = useRef(settled);
  // The order is a fresh array on every render — the callers build it from their rows —
  // so it is read through a ref. A dependency on its identity would re-run the effect
  // below on every render, and its cleanup would cancel the frame that puts the pose
  // back: the detail pane would stay at `md:opacity-0` with nothing left to fix it.
  const order = useRef(detailOrder);
  order.current = detailOrder;

  useEffect(() => {
    if (wasOpen.current === detailOpen) return;
    wasOpen.current = detailOpen;
    setPane(detailOpen ? "detail" : "list");
  }, [detailOpen]);

  // D116: on desktop both panes are already on screen, so a new selection is the only
  // movement there is: the content slides in from the right when the chosen row is
  // further down the list (it travels left, the direction you read) and from the left
  // when it is further up. One frame in the incoming pose, then the pose it belongs in
  // — the same pair the panes use, so the transition is a real one and not a jump.
  useEffect(() => {
    const previous = wasKey.current ?? "";
    const next = settled;
    wasKey.current = settled;
    const slide = detailSlideDirection(previous, next, order.current);
    if (slide === "idle") return;
    setDetailSlide(slide);
    const frame = requestAnimationFrame(() => setDetailSlide("idle"));
    return () => cancelAnimationFrame(frame);
  }, [settled]);

  useEffect(() => {
    if (pane === "idle") return;
    // One frame in the pane's *from* pose, then the pose it belongs in: that pair is
    // the transition, and it is why this is a frame and not a class that toggles on.
    const frame = requestAnimationFrame(() => setPane("idle"));
    return () => cancelAnimationFrame(frame);
  }, [pane]);

  // D99: DESIGN.md gives this surface two rows — on desktop the detail pane
  // cross-fades and never slides, on mobile the pane slides. `md:transition-none`
  // did neither: at >= 48rem it computed `transition-property: none`, measured in
  // Chromium, so the cross-fade the row asks for never ran. Suppress the slide at
  // `md` instead and keep the fade, which is what the two rows describe.
  // D106: the panes take the shared enter shorthand. Below `48rem` the 24px slide runs
  // on `move` while the fade finishes at `fast`; from `48rem` up both panes are on
  // screen, `md:translate-x-0` leaves the movement nothing to move, and what is left is
  // the detail's `fast` cross-fade — the two rows DESIGN.md gives this surface, in one
  // declaration.
  const paneMotion = motionEnter;
  const asideSlide =
    pane === "list" ? "-translate-x-6 opacity-0 md:translate-x-0" : "translate-x-0 opacity-100";
  const sectionSlide =
    pane === "detail" ? "translate-x-6 opacity-0 md:translate-x-0" : "translate-x-0 opacity-100";
  // Below `md` the pane itself is what moves, so the content's own slide is `md:` only;
  // `detailSlideClass` holds the three poses.
  const slideClass = detailSlideClass(detailSlide);

  return (
    <div
      data-component="MasterDetail"
      data-detail-open={detailOpen}
      className="grid grid-cols-1 items-start gap-6 md:grid-cols-[minmax(15rem,27%)_minmax(0,1fr)] md:gap-x-6"
    >
      <aside
        aria-label={label}
        data-pane="list"
        data-motion-move
        className={`flex flex-col min-w-0 md:border-r md:border-line-soft md:pr-4 md:sticky md:top-20 md:max-h-[calc(100dvh_-_6rem_-_var(--nav-clearance))] ${paneMotion} ${asideSlide} ${
          detailOpen ? "hidden md:flex" : "flex"
        }`}
      >
        <div className={`flex items-center justify-between px-2.5 pb-1.5 pt-0.5 ${labelClass}`}>
          <span>{panelLabel ?? (count === undefined ? null : count)}</span>
        </div>
        {filter ? (
          <div className="mx-1 mb-2 flex items-center gap-2">
            <input
              ref={filter.inputRef}
              aria-label={filter.placeholder ?? `Filter ${label.toLowerCase()}`}
              placeholder={filter.placeholder ?? "Filter…"}
              value={filter.value}
              onChange={(event) => filter.onChange(event.target.value)}
              className={`${input} h-9 min-w-0 flex-1`}
            />
            {filterAside}
          </div>
        ) : null}
        <div data-panel-scroll className="min-h-0 flex-1 overflow-y-auto px-0.5">
          {rows}
        </div>
      </aside>

      <section
        data-pane="detail"
        data-motion-move
        className={`min-w-0 ${paneMotion} ${sectionSlide} ${detailOpen ? "block" : "hidden md:block"}`}
      >
        {detailOpen && onBack ? (
          <a
            href={backHref}
            onClick={(event) => plainClick(event, onBack)}
            className={`${backLink} mb-3 md:hidden`}
          >
            ← {backLabel ?? label}
          </a>
        ) : null}
        <div
          data-detail-slide={detailSlide}
          data-motion-move
          className={`${paneMotion} ${slideClass}`}
        >
          <TabPanel value={settled} pending={pending}>
            {detail}
          </TabPanel>
        </div>
      </section>
    </div>
  );
}

/**
 * One row in the master list: a cover, a name, a mono count, active state.
 *
 * The row is a button, so the whole thing is clickable; `aria-current` says which
 * row the detail pane belongs to. No bar and no percentage — DESIGN.md's Not
 * inherited section bans a rate drawn behind a row.
 */
export function MasterRow({
  name,
  meta,
  cover,
  active,
  onSelect,
  leading,
  badge,
  monogram,
  stacked,
}: {
  name: string;
  meta?: ReactNode;
  cover?: string | null;
  active: boolean;
  onSelect: () => void;
  leading?: ReactNode;
  /** A State badge beside the name, for the one word that classifies the row. */
  badge?: ReactNode;
  /**
   * Wrap long titles beside the jacket, with classification and counts below.
   */
  stacked?: boolean;
  /**
   * D37: draw the pattern-11 monogram when the row has no cover, instead of
   * leaving the slot empty. A row that shifts left when a book has no jacket
   * reads as a broken image rather than as a book without one.
   */
  monogram?: boolean;
}) {
  const thumb = <CoverThumb cover={cover} name={name} monogram={monogram} large={stacked} />;
  const nameClass = active ? "font-semibold text-accent-soft" : "text-body";

  return (
    <button
      type="button"
      data-component="MasterRow"
      aria-current={active ? "true" : undefined}
      onClick={onSelect}
      className={
        stacked
          ? `flex w-full items-center gap-3 rounded-lg px-2 py-2 text-left transition-colors ${
              active ? "bg-raised" : "hover:bg-raised/60"
            }`
          : `flex min-h-11 w-full items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-left transition-colors ${
              active ? "bg-raised" : "hover:bg-raised/60"
            }`
      }
    >
      {stacked ? (
        <>
          {thumb}
          {leading}
          <span className="flex min-w-0 flex-1 flex-col gap-1">
            <span data-master-row-title="true" className={`text-sm leading-snug [overflow-wrap:anywhere] ${nameClass}`}>
              {name}
            </span>
            <span className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs tabular-nums text-muted">
              {badge}
              {meta}
            </span>
          </span>
        </>
      ) : (
        <>
          {thumb}
          {leading}
          <span className={`min-w-0 flex-1 truncate text-sm ${nameClass}`}>{name}</span>
          {badge}
          {meta ? (
            <span className="shrink-0 font-mono text-xs tabular-nums text-muted">{meta}</span>
          ) : null}
        </>
      )}
    </button>
  );
}
