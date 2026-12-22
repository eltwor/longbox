import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { KeyboardEvent as ReactKeyboardEvent, ReactNode } from "react";
import { createPortal } from "react-dom";
import type { IconType } from "react-icons";
import { IoChevronDown, IoEllipsisHorizontal } from "react-icons/io5";

import { durationMs, useReducedMotion } from "../../lib/motion";
import { usePresence } from "../../lib/presence";
import {
  buttonIcon,
  buttonSecondary,
  glyphScale,
  label as labelRole,
  monoMuted,
  motionEnter,
  shadowModal,
} from "./kit";
import { panelMotion, portalPlacement } from "./OverflowMenu";
import type { MenuItem } from "./OverflowMenu";

/**
 * The same shape as `MenuItem`, plus optional fields. A call site that passes a plain
 * `MenuItem[]` keeps working: it gets a labelled trigger and one ungrouped list.
 */
export type ActionItem = MenuItem & {
  /** Running state exposed to assistive technology without removing focus. */
  busy?: boolean;
  /** Heading the item sits under. Groups appear in order of first use. */
  group?: string;
  /** An Ionic glyph (`react-icons/io5`), drawn at h-4 w-4 before the label. */
  icon?: IconType;
  /**
   * From `md` up the item leaves the panel and is drawn as a visible secondary button
   * beside the trigger. Below `md` it stays in the sheet (a phone row has one primary
   * action and the rest in the menu — DESIGN.md, Mobile density).
   */
  promoted?: boolean;
  /** Keep action-specific hooks on the command as it moves into the menu. */
  data?: Record<`data-${string}`, string>;
};

export type ActionGroup<T> = { title?: string; items: T[] };

/** Group by `group`, keeping first-appearance order; ungrouped items share one headless group. */
export function groupItems<T extends { group?: string }>(items: T[]): ActionGroup<T>[] {
  const groups: ActionGroup<T>[] = [];
  const byTitle = new Map<string, ActionGroup<T>>();
  for (const item of items) {
    const key = item.group ?? "";
    let group = byTitle.get(key);
    if (!group) {
      group = { title: item.group, items: [] };
      byTitle.set(key, group);
      groups.push(group);
    }
    group.items.push(item);
  }
  return groups;
}

/** `md` is 48rem; the query sits a hair under it so the two never both match. */
const SHEET_QUERY = "(max-width: 47.99rem)";

/**
 * D224: `true` below `md`, where a row's actions belong in a sheet rather than beside
 * it. Exported so a pane can choose which controls to draw at all — a phone row's
 * arrows live inside one menu, and the inline copies are not mounted to be hidden.
 *
 * jsdom has no `matchMedia`, so a test sees the desktop answer (inline), which is what
 * the pins read.
 */
export function useIsSheet(): boolean {
  const [sheet, setSheet] = useState(
    () => typeof window !== "undefined" && !!window.matchMedia?.(SHEET_QUERY).matches,
  );
  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const query = window.matchMedia(SHEET_QUERY);
    const onChange = () => setSheet(query.matches);
    onChange();
    query.addEventListener("change", onChange);
    return () => query.removeEventListener("change", onChange);
  }, []);
  return sheet;
}

/**
 * D223: the actions menu — DESIGN.md pattern 9's page-level form, made findable and
 * unable to clip.
 *
 * Discoverability: the trigger carries a word ("Actions") with a chevron from `md` up;
 * below `md` the word is cut and the chevron alone is the trigger (owner request —
 * the header row keeps its width on a phone), with the label kept as the accessible
 * name and tooltip at both widths. Items are grouped under uppercase-label headings
 * and may carry an icon; an item marked `promoted` is a visible button from `md` up.
 *
 * Clipping, by construction rather than by clamp. The panel is always portalled to
 * `document.body` and is `position: fixed`, so no transformed pane can become its
 * containing block and no `overflow-hidden` accordion can cut it. Below `md` it is a
 * bottom sheet pinned to the window's left, right and bottom edges, so there is no
 * trigger-relative arithmetic to get wrong at 390px. From `md` it is a popover placed
 * from the trigger's rect by `portalPlacement` (clamped to an 8px margin, flipped above
 * the trigger when short of room, and hidden until measured so it never flashes in the
 * wrong place).
 *
 * Kept from `OverflowMenu`: `aria-haspopup`, `role="menu"`/`menuitem`, Escape closes and
 * returns focus to the trigger, click outside closes, disabled stays `opacity-40`,
 * `hint` and `footer`, `keepOpen`/`expanded`, reduced motion → opacity only.
 */
export function ActionsMenu({
  items,
  footer,
  label = "Actions",
  compact = false,
}: {
  items: ActionItem[];
  footer?: ReactNode;
  label?: string;
  compact?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [placement, setPlacement] = useState<{ left: number; top: number } | null>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const focused = useRef(false);
  const presence = usePresence(open, durationMs("press"));
  const reduced = useReducedMotion();
  const sheet = useIsSheet();

  const promoted = sheet ? [] : items.filter((item) => item.promoted);
  const inPanel = sheet ? items : items.filter((item) => !item.promoted);
  // Every item promoted and no footer: nothing to open from `md` up, so no trigger.
  const triggerHiddenOnDesktop = items.every((item) => item.promoted) && !footer;

  function close(returnFocus: boolean) {
    setOpen(false);
    if (returnFocus) trigger.current?.focus();
  }

  function place() {
    const button = trigger.current;
    const node = panel.current;
    if (sheet || !button || !node) return;
    const rect = button.getBoundingClientRect();
    const next = portalPlacement(
      { left: rect.left, right: rect.right, top: rect.top, bottom: rect.bottom, width: rect.width },
      { width: node.offsetWidth, height: node.offsetHeight },
      { width: window.innerWidth, height: window.innerHeight },
    );
    setPlacement((previous) =>
      previous && previous.left === next.left && previous.top === next.top ? previous : next,
    );
  }

  // Popover: place after every render while it is up (a footer can grow it); the setter
  // drops an unchanged placement, which is what stops this scheduling itself forever.
  useLayoutEffect(() => {
    if (!open || !presence.mounted || sheet) return;
    place();
  });

  useEffect(() => {
    if (!open) {
      focused.current = false;
      setPlacement(null);
      return;
    }
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") close(true);
    };
    const onPointer = (event: MouseEvent) => {
      const target = event.target as Node;
      if (trigger.current?.contains(target) || panel.current?.contains(target)) return;
      close(false);
    };
    // A fixed popover does not follow its trigger: the page moving under it closes it.
    const onScroll = (event: Event) => {
      if (panel.current?.contains(event.target as Node)) return;
      close(false);
    };
    const onResize = () => place();
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onPointer);
    window.addEventListener("resize", onResize);
    if (!sheet) window.addEventListener("scroll", onScroll, true);
    // The sheet is modal in effect: the page behind it does not scroll.
    const previousOverflow = document.body.style.overflow;
    if (sheet) document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousedown", onPointer);
      window.removeEventListener("resize", onResize);
      window.removeEventListener("scroll", onScroll, true);
      document.body.style.overflow = previousOverflow;
    };
  }, [open, sheet]);

  // Move focus into the panel once it is visible (the popover only after it is placed).
  const ready = presence.mounted && (sheet || placement !== null);
  useEffect(() => {
    if (!open || !ready || focused.current) return;
    focused.current = true;
    panel.current?.querySelector<HTMLButtonElement>('[role="menuitem"]:not(:disabled)')?.focus();
  }, [open, ready]);

  function onPanelKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    const target = event.target as HTMLElement;
    if (target.getAttribute("role") !== "menuitem") return; // footer fields keep their keys
    const nodes = Array.from(
      panel.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not(:disabled)') ?? [],
    );
    const index = nodes.indexOf(target as HTMLButtonElement);
    const move = (to: number) => {
      event.preventDefault();
      nodes[(to + nodes.length) % nodes.length]?.focus();
    };
    if (event.key === "ArrowDown") move(index + 1);
    else if (event.key === "ArrowUp") move(index - 1);
    else if (event.key === "Home") move(0);
    else if (event.key === "End") move(nodes.length - 1);
    else if (event.key === "Tab") close(true);
  }

  const groups = groupItems(inPanel);

  const body = (
    <>
      {groups.map((group, index) => (
        <div
          key={group.title ?? "_"}
          role="group"
          aria-label={group.title}
          className={index > 0 ? "mt-1 border-t border-line-soft pt-1" : undefined}
        >
          {group.title ? <div className={`${labelRole} px-3 pb-1 pt-2`}>{group.title}</div> : null}
          {group.items.map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.label}
                {...item.data}
                type="button"
                role="menuitem"
                aria-label={item.ariaLabel}
                aria-expanded={item.expanded}
                aria-busy={item.busy}
                disabled={item.disabled}
                onClick={() => {
                  if (!item.keepOpen) close(compact);
                  item.onSelect();
                }}
                className={`flex min-h-10 w-full items-center gap-2.5 rounded-md px-3 py-1.5 text-left text-sm transition-colors hover:bg-raised disabled:opacity-40 md:min-h-0 ${
                  item.danger ? "text-rose-400" : "text-body"
                }`}
              >
                {Icon ? (
                  <Icon
                    aria-hidden="true"
                    className={`h-4 w-4 shrink-0 ${item.danger ? "text-rose-400" : "text-muted"}`}
                  />
                ) : null}
                <span className="flex min-w-0 flex-col items-start gap-0.5">
                  <span data-menu-label>{item.label}</span>
                  {item.hint ? (
                    <span data-menu-hint className={monoMuted}>
                      {item.hint}
                    </span>
                  ) : null}
                </span>
              </button>
            );
          })}
        </div>
      ))}
      {footer ? (
        <div data-menu-footer="true" className="mt-1 border-t border-line pt-2">
          {footer}
        </div>
      ) : null}
    </>
  );

  const popoverStyle =
    placement === null
      ? { position: "fixed" as const, visibility: "hidden" as const }
      : { position: "fixed" as const, left: placement.left, top: placement.top };

  const overlay = !presence.mounted ? null : sheet ? (
    <div data-component="ActionsMenu" data-layout="sheet" className="fixed inset-0 z-[100]">
      {/* The Modal's overlay; it fades only (a blur is never animated). */}
      <div
        aria-hidden="true"
        className={`absolute inset-0 bg-black/60 backdrop-blur-sm ${
          presence.leaving
            ? "opacity-0 transition-opacity duration-fast ease-in"
            : `transition-opacity duration-fast ease-out ${presence.entered ? "opacity-100" : "opacity-0"}`
        }`}
      />
      <div
        ref={panel}
        role="menu"
        aria-label={label}
        data-state={presence.phase}
        data-motion={reduced ? "instant" : "animate"}
        onKeyDown={onPanelKeyDown}
        onTransitionEnd={presence.onTransitionEnd}
        className={`absolute inset-x-0 bottom-0 max-h-[80dvh] overflow-y-auto overscroll-contain rounded-t-xl border-x border-t border-line bg-surface p-1 pb-[max(0.25rem,env(safe-area-inset-bottom))] ${shadowModal} ${sheetMotion(presence, reduced)}`}
      >
        {body}
      </div>
    </div>
  ) : (
    <div
      ref={panel}
      role="menu"
      aria-label={label}
      data-component="ActionsMenu"
      data-layout="popover"
      data-state={presence.phase}
      data-motion={reduced ? "instant" : "animate"}
      onKeyDown={onPanelKeyDown}
      onTransitionEnd={presence.onTransitionEnd}
      style={popoverStyle}
      className={`z-50 max-h-[calc(100dvh-1rem)] w-52 max-w-[calc(100vw-1rem)] overflow-y-auto rounded-lg border border-line bg-surface p-1 ${shadowModal} ${panelMotion(presence, reduced, true)}`}
    >
      {body}
    </div>
  );

  return (
    <div data-component="ActionsMenuHost" className="flex items-center gap-2">
      {promoted.length > 0 ? (
        <div className="hidden items-center gap-2 md:flex">
          {promoted.map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.label}
                {...item.data}
                type="button"
                aria-label={item.ariaLabel}
                title={item.hint ? `${item.label} — ${item.hint}` : item.label}
                aria-busy={item.busy}
                disabled={item.disabled}
                onClick={item.onSelect}
                className={`${buttonSecondary} inline-flex h-9 items-center gap-1.5`}
              >
                {Icon ? <Icon aria-hidden="true" className="h-4 w-4" /> : null}
                {item.label}
              </button>
            );
          })}
        </div>
      ) : null}
      <button
        ref={trigger}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={label}
        title={label}
        onClick={() => setOpen((value) => !value)}
        className={compact ? `${buttonIcon} aria-expanded:bg-raised ${triggerHiddenOnDesktop ? "md:hidden" : ""}` : `inline-flex h-10 items-center gap-1.5 rounded-md border px-2.5 text-sm text-body transition-colors hover:border-muted hover:bg-raised md:h-9 md:px-3 ${
          open ? "border-muted bg-raised" : "border-line bg-surface"
        } ${triggerHiddenOnDesktop ? "md:hidden" : ""}`}
      >
        {compact ? (
          <IoEllipsisHorizontal aria-hidden="true" className="size-5" />
        ) : (
          <>
            <span className="hidden md:inline">{label}</span>
            <IoChevronDown
              aria-hidden="true"
              className={`h-3.5 w-3.5 text-muted ${glyphScale} ${open ? "rotate-180" : ""}`}
            />
          </>
        )}
      </button>
      {overlay === null ? null : createPortal(overlay, document.body)}
    </div>
  );
}

/**
 * The sheet's motion is the Modal row: opacity at `fast`, a `translate-y-6` rise at
 * `move`, one shorthand (`motionEnter`), then opacity only on the way out at `press`.
 * Reduced motion drops the rise and keeps the fade.
 */
export function sheetMotion(
  presence: { leaving: boolean; entered: boolean },
  reduced: boolean,
): string {
  if (presence.leaving) return "pointer-events-none opacity-0 transition-opacity duration-press ease-in";
  if (reduced) {
    return `transition-opacity duration-fast ease-out ${presence.entered ? "opacity-100" : "opacity-0"}`;
  }
  return `${motionEnter} ${presence.entered ? "translate-y-0 opacity-100" : "translate-y-6 opacity-0"}`;
}
