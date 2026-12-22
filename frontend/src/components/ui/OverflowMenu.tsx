import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { createPortal } from "react-dom";

import { durationMs, useReducedMotion } from "../../lib/motion";
import { usePresence } from "../../lib/presence";
import { monoMuted, motionEnter, shadowModal } from "./kit";

export type MenuItem = {
  label: string;
  /**
   * D44: what the server already knows about this action, stated before the click —
   * "details on file", "12 of 15 issues on file". A menu that hides the fact a fetch
   * would do nothing is a menu that invites a wasted click.
   */
  hint?: string;
  onSelect: () => void;
  /** Destructive items are rose, the one rose the design allows. */
  danger?: boolean;
  disabled?: boolean;
  /**
   * An item that reveals more of the panel instead of acting on it (D16's
   * "Add to list…"): the menu stays open, because a picker that closed itself
   * would be a picker nobody could use.
   */
  keepOpen?: boolean;
  /** For such an item: whether what it revealed is showing. */
  expanded?: boolean;
  /**
   * The action, when the visible label is a name rather than a verb. A list
   * called "Red Robin order" reads as a noun in the panel; its accessible name
   * says "Add to Red Robin order".
   */
  ariaLabel?: string;
};

/**
 * The panel's width from DESIGN.md's pattern 9 (`w-52` = 13rem), in rem, and the same
 * width at the 16px root a test renders at.
 *
 * D136: 13rem is 208px at a 16px root and 247px at this app's 19px one, which is why
 * the placement measures the panel rather than trusting a constant. `PANEL_WIDTH_PX` is
 * the fallback for a page with no layout at all, where `w-52` resolves at 16px.
 */
export const PANEL_REM = 13;
export const PANEL_WIDTH_PX = 208;

/**
 * D162: the gap between a portalled panel and its trigger, in pixels.
 *
 * In place the panel rides `top-11` (2.75rem) from the wrapper's top, and the
 * trigger is `h-10` (2.5rem) of it: the visible gap is a quarter rem. A portalled
 * panel is placed from the trigger's *rect* instead, so the gap is stated once.
 */
export const PORTAL_GAP_PX = 4;

/** A box in viewport coordinates: the part of a DOMRect the placement reads. */
export type PanelBox = {
  left: number;
  right: number;
  top: number;
  bottom: number;
  width: number;
};

/**
 * D136: where the panel has to move to stay inside the window, or `null` when it is
 * already there.
 *
 * `panel` is the panel's own layout box and `container` the rect of its containing
 * block — the element an absolutely positioned panel is placed against, which is the
 * wrapper normally and a *transformed ancestor* once D116's slide is on the pane. The
 * answer is a `left`/`top` in that block's coordinates, and only for the axes that
 * actually have to move: a panel that has to rise keeps its `right-0`. A clamp computed
 * in wrapper coordinates is wrong the moment those two differ, and measuring the panel
 * also settles the width, which is 13rem and therefore never a constant.
 *
 * Pure, so the arithmetic is testable with synthetic boxes and no layout engine.
 */
export function panelShift(
  panel: PanelBox,
  container: PanelBox,
  viewport: { width: number; height: number },
  margin = 8,
): { left?: number; top?: number } | null {
  // No layout (jsdom reports every rect as zero): nothing measured, nothing to move.
  if (panel.width <= 0) return null;
  let dx = 0;
  if (panel.right > viewport.width - margin) {
    dx = viewport.width - margin - panel.right;
  } else if (panel.left < margin) {
    dx = margin - panel.left;
  }
  let dy = 0;
  if (panel.bottom > viewport.height - margin) {
    dy = viewport.height - margin - panel.bottom;
  } else if (panel.top < margin) {
    dy = margin - panel.top;
  }
  const movedX = Math.abs(dx) >= 1;
  const movedY = Math.abs(dy) >= 1;
  if (!movedX && !movedY) return null;
  // One axis at a time: a panel that has to rise does not also lose its `right-0`
  // anchor, which is what writing a left for a horizontal move that never happened did.
  return {
    ...(movedX ? { left: Math.round(panel.left + dx - container.left) } : {}),
    ...(movedY ? { top: Math.round(panel.top + dy - container.top) } : {}),
  };
}

/**
 * D136: the same question where nothing can be measured.
 *
 * jsdom reports every rect as zero, so the panel's own width is asked of the root font
 * size (`w-52` is 13rem) and the clamp is the geometric one D113 used: the panel's
 * right edge on the trigger's, then moved right until it clears the left margin. It is
 * the fallback, not the rule — in a browser the measured rect decides, and this only
 * runs when there is no layout.
 */
export function panelShiftForRects(
  trigger: PanelBox,
  host: PanelBox,
  width: number,
  viewport: { width: number },
  margin = 8,
): { left: number } | null {
  const panelWidth = Math.min(width, viewport.width - margin * 2);
  const wanted = trigger.right - panelWidth - host.left;
  const lowest = margin - host.left;
  const highest = viewport.width - margin - panelWidth - host.left;
  const clamped = Math.min(Math.max(wanted, lowest), highest);
  // A pixel of slack: the unclamped case must leave `right-0` alone entirely.
  return Math.abs(clamped - wanted) < 1 ? null : { left: Math.round(clamped) };
}

/**
 * D162: where a portalled panel sits, in viewport coordinates.
 *
 * A panel portalled to the body is `position: fixed`, so it is placed against the
 * window rather than a containing block: the trigger's own rect is the anchor, the
 * panel hangs from the trigger's right edge (DESIGN.md pattern 9's `right-0`, growing
 * left), and the viewport edge is the clamp. It opens below the trigger when there is
 * room and flips above it when there is not, so a picker opened near the bottom of a
 * phone screen is still whole.
 *
 * Pure, like `panelShift`, so the arithmetic is testable with synthetic boxes.
 */
export function portalPlacement(
  trigger: PanelBox,
  panel: { width: number; height: number },
  viewport: { width: number; height: number },
  margin = 8,
  gap = PORTAL_GAP_PX,
): { left: number; top: number } {
  const width = Math.min(
    panel.width > 0 ? panel.width : PANEL_WIDTH_PX,
    Math.max(0, viewport.width - margin * 2),
  );
  const left = Math.min(
    Math.max(trigger.right - width, margin),
    Math.max(margin, viewport.width - margin - width),
  );
  let top = trigger.bottom + gap;
  if (panel.height > 0 && top + panel.height > viewport.height - margin) {
    const above = trigger.top - gap - panel.height;
    top = above >= margin ? above : Math.max(margin, viewport.height - margin - panel.height);
  }
  return { left: Math.round(left), top: Math.round(top) };
}

/** `w-52` in pixels, from the document's own root font size. */
export function panelWidth(): number {
  if (typeof document === "undefined") return PANEL_WIDTH_PX;
  const root = parseFloat(getComputedStyle(document.documentElement).fontSize);
  return Number.isFinite(root) && root > 0
    ? Math.round(PANEL_REM * root)
    : PANEL_WIDTH_PX;
}

/**
 * DESIGN.md pattern 9: the overflow menu.
 *
 * The third action onward lives here; the first two stay visible buttons. The
 * panel reuses the modal's border, fill, radius and shadow rather than inventing
 * a third shadow, Escape closes it, a click outside closes it, and focus goes
 * back to the trigger so the keyboard stays where the reader left it.
 */
export function OverflowMenu({
  items,
  footer,
  label = "More actions",
  portal = false,
}: {
  items: MenuItem[];
  /**
   * A control the menu carries rather than a command (D15's date field). Rendered
   * under the items, inside the same panel, and it does not close the menu: a form
   * that disappears on the first keystroke is not a form.
   */
  footer?: ReactNode;
  label?: string;
  /**
   * D162: render the panel in a `document.body` portal, `position: fixed`, placed
   * from the trigger's rect — for a menu that opens *inside* an accordion body, whose
   * wrapper is `overflow-hidden` and would otherwise clip it. Off by default, so the
   * row menus stay the in-place panels DESIGN.md pattern 9 describes.
   */
  portal?: boolean;
}) {
  const [open, setOpen] = useState(false);
  // D136: where the panel has to sit to stay in the window, in its containing block's
  // coordinates. `null` is DESIGN.md's `right-0` — the trigger's right edge, growing
  // left — which is the whole placement until the panel would leave the viewport.
  const [panelPlacement, setPanelPlacement] = useState<{
    left?: number;
    top?: number;
  } | null>(null);
  const wrapper = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  // D60: the panel leaves instead of vanishing — the shared presence helper keeps it
  // mounted for one exit, and the enter runs from the pose the browser can animate.
  const presence = usePresence(open, durationMs("press"));
  const reduced = useReducedMotion();

  /**
   * D136: keep the panel inside the window, measured rather than assumed.
   *
   * `right-0` answers "align with the trigger", not "stay on screen", and the panel is
   * only ever in the window by luck: on the History page the ⋯ sits at the right end of
   * its row, so a 13rem panel growing left from a wrapper that hugs the trigger left it
   * 117px past the right edge at 1536 and 137px past it at 360. Measuring the panel's
   * own rect fixes that, and it fixes the two things a constant could not: the width is
   * 13rem (247px at this app's 19px root, not the 208 a 16px root gave), and the
   * containing block is not always the wrapper — D116's slide puts a transform on the
   * pane, and a transformed ancestor is what an absolute panel is then placed against.
   * So the shift is computed from the panel's rect and applied in the coordinates of
   * the block it is really in.
   *
   * When there is no layout to measure (jsdom), the geometric clamp decides instead.
   */
  function placePanel() {
    const viewport = { width: window.innerWidth, height: window.innerHeight };
    const node = panel.current;
    // D162: a portalled panel is `position: fixed`, so the trigger's rect *is* its
    // coordinate space — no containing block to convert into. The panel's own layout
    // box is measured so the flip above the trigger knows how tall it really is.
    if (portal) {
      const button = trigger.current;
      if (!button || !node) return;
      const rect = button.getBoundingClientRect();
      const next = portalPlacement(
        {
          left: rect.left,
          right: rect.right,
          top: rect.top,
          bottom: rect.bottom,
          width: rect.width,
        },
        { width: node.offsetWidth, height: node.offsetHeight },
        viewport,
      );
      setPanelPlacement((previous) =>
        previous && previous.left === next.left && previous.top === next.top
          ? previous
          : next,
      );
      return;
    }
    const host = (node?.offsetParent as HTMLElement | null) ?? wrapper.current;
    const container = host?.getBoundingClientRect();
    // D136: the *layout* box, from the pose the panel has when nothing has moved it.
    // Both halves matter. The offsets are the box the browser laid out, so the enter's
    // `scale-[0.92]` (a CSS `scale`, which shrinks `getBoundingClientRect` mid-flight)
    // cannot skew the arithmetic; and the inline placement is cleared for the one
    // synchronous read that follows, because a clamp measured from the panel's *current*
    // position is not idempotent — it would see a panel it had already moved as one that
    // needs no move, drop the shift, and flip back and forth on every pass.
    if (node && container && node.offsetWidth > 0) {
      const applied = { left: node.style.left, right: node.style.right, top: node.style.top };
      node.style.left = "";
      node.style.right = "";
      node.style.top = "";
      const width = node.offsetWidth;
      const height = node.offsetHeight;
      const left = container.left + node.offsetLeft;
      const top = container.top + node.offsetTop;
      node.style.left = applied.left;
      node.style.right = applied.right;
      node.style.top = applied.top;
      setPanelPlacement(
        panelShift(
          { left, right: left + width, top, bottom: top + height, width },
          container,
          viewport,
        ),
      );
      return;
    }
    const rect = wrapper.current?.getBoundingClientRect();
    const button = trigger.current?.getBoundingClientRect();
    if (!rect || !button) return;
    setPanelPlacement(panelShiftForRects(button, rect, panelWidth(), viewport));
  }

  useEffect(() => {
    if (!open) return;
    placePanel();
    const onResize = () => placePanel();
    window.addEventListener("resize", onResize);
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        trigger.current?.focus();
      }
    };
    const onClick = (event: MouseEvent) => {
      const target = event.target as Node;
      if (wrapper.current?.contains(target)) return;
      // D162: a portalled panel is no longer inside the wrapper, and a click on the
      // panel is a click on the menu.
      if (panel.current?.contains(target)) return;
      setOpen(false);
    };
    // D162: a fixed panel does not follow its trigger, so the page moving under it
    // closes it — a menu pointing at a row that has scrolled away is a menu about
    // nothing. A scroll inside the panel itself (a long picker) is not the page.
    const onScroll = (event: Event) => {
      if (panel.current?.contains(event.target as Node)) return;
      setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onClick);
    if (portal) window.addEventListener("scroll", onScroll, true);
    return () => {
      window.removeEventListener("resize", onResize);
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousedown", onClick);
      window.removeEventListener("scroll", onScroll, true);
    };
    // `presence.mounted` is the dependency that matters: the panel is not in the DOM in
    // the commit that opens the menu, so the first run has nothing to measure and this
    // runs again the moment it is there.
  }, [open, presence.mounted]);

  /**
   * D162: a portalled panel grows when its footer reveals the picker, and nothing else
   * would place it again — the effect above depends on the menu being open, not on what
   * the menu holds. So the placement runs after every render while the panel is up; the
   * setter drops a placement that has not moved, which is what keeps it from scheduling
   * the next render forever.
   */
  useLayoutEffect(() => {
    if (!portal || !open || !presence.mounted) return;
    placePanel();
  });

  const panelNode = presence.mounted ? (
    <div
      ref={panel}
      role="menu"
      aria-label={label}
      data-state={presence.phase}
      data-motion={reduced ? "instant" : "animate"}
      onTransitionEnd={presence.onTransitionEnd}
      data-panel-shift={panelPlacement === null ? "none" : "in"}
      data-panel-portal={portal ? "true" : undefined}
      style={
        portal
          ? panelPlacement === null
            ? { position: "fixed" as const }
            : { position: "fixed" as const, left: panelPlacement.left, top: panelPlacement.top }
          : panelPlacement === null
            ? undefined
            : {
                ...(panelPlacement.left === undefined
                  ? {}
                  : { left: panelPlacement.left, right: "auto" }),
                ...(panelPlacement.top === undefined
                  ? {}
                  : { top: panelPlacement.top }),
              }
      }
      /* D136: `right-0` is the anchor the unclamped case rides on. Without it an
         absolute panel with `auto` insets sits at its *static* position — the
         wrapper's left edge — and grows off the right of the window. D162: a portalled
         panel is `fixed` and carries the viewport coordinates it was placed at. */
      className={`${
        portal ? "fixed" : "absolute right-0 top-11"
      } z-50 w-52 max-w-[calc(100vw-1rem)] rounded-lg border border-line bg-surface p-1 ${shadowModal} ${panelMotion(presence, reduced, portal || panelPlacement !== null)}`}
    >
      {items.map((item) => (
        <button
          key={item.label}
          type="button"
          role="menuitem"
          aria-label={item.ariaLabel}
          aria-expanded={item.expanded}
          disabled={item.disabled}
          onClick={() => {
            if (!item.keepOpen) setOpen(false);
            item.onSelect();
          }}
          className={`flex w-full flex-col items-start gap-0.5 rounded-md px-3 py-1.5 text-left text-sm transition-colors hover:bg-raised disabled:opacity-40 ${
            item.danger ? "text-rose-400" : "text-body"
          }`}
        >
          <span data-menu-label>{item.label}</span>
          {item.hint ? (
            // The mono meta role: a count or a state, never a second sentence.
            <span data-menu-hint className={monoMuted}>
              {item.hint}
            </span>
          ) : null}
        </button>
      ))}
      {footer ? (
        <div data-menu-footer="true" className="mt-1 border-t border-line pt-2">
          {footer}
        </div>
      ) : null}
    </div>
  ) : null;

  return (
    <div data-component="OverflowMenu" ref={wrapper} className="relative">
      <button
        ref={trigger}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={label}
        title={label}
        onClick={() => setOpen((value) => !value)}
        className="inline-flex h-10 w-10 items-center justify-center rounded-md border border-line bg-surface text-body transition-colors hover:border-muted hover:bg-raised md:h-9 md:w-9"
      >
        <span aria-hidden="true" className="text-lg leading-none">⋯</span>
      </button>

      {portal
        ? // D162: the panel leaves the wrapper, and with it the accordion body's
          // `overflow-hidden`. `document.body` is the one parent on the page that
          // clips nothing.
          panelNode === null
          ? null
          : createPortal(panelNode, document.body)
        : panelNode}
    </div>
  );
}

/**
 * D60: the overflow menu's own recipe — a fade, a 4px slide from above and a 2% scale
 * from the trigger's corner, then opacity only on the way out at `press`.
 *
 * The item names 120ms in and 80ms out. 80ms is the `press` token exactly; there is no
 * 120ms token, and an arbitrary duration is forbidden by the same Motion rules, so the
 * enter takes `fast` (150ms) — the nearest duration the tokens own. Under reduced
 * motion the slide and the scale go and the fade stays, because opacity is state.
 */
export function menuMotion(
  presence: { leaving: boolean; entered: boolean },
  reduced: boolean,
): string {
  if (presence.leaving) return "pointer-events-none opacity-0 transition-opacity duration-press ease-in";
  if (reduced) {
    return `transition-opacity duration-fast ease-out ${presence.entered ? "opacity-100" : "opacity-0"}`;
  }
  // D106: opacity on `fast`, the four movement properties on `move` — one shorthand, so
  // the fade is over at 150ms while the 16px slide and the 8% scale are still
  // travelling at 300. Amplitudes are DESIGN.md's amended Popover row.
  return `${motionEnter} ${
    presence.entered
      ? "translate-y-0 scale-100 opacity-100"
      : "-translate-y-4 scale-[0.92] opacity-0"
  }`;
}

/**
 * D113: the same recipe, minus the horizontal scale, when the panel has been moved off
 * the trigger to stay on screen.
 *
 * The 8% scale and the 4px slide are measured from the trigger's corner, and a panel
 * whose corner is now 200px away would grow out of nothing where the trigger is not.
 * Everything that is a fade stays; a shifted panel keeps its vertical slide.
 */
export function panelMotion(
  presence: { leaving: boolean; entered: boolean },
  reduced: boolean,
  shifted: boolean,
): string {
  if (!shifted) return menuMotion(presence, reduced);
  if (presence.leaving) return "pointer-events-none opacity-0 transition-opacity duration-press ease-in";
  if (reduced) {
    return `transition-opacity duration-fast ease-out ${presence.entered ? "opacity-100" : "opacity-0"}`;
  }
  return `${motionEnter} ${
    presence.entered ? "translate-y-0 opacity-100" : "-translate-y-2 opacity-0"
  }`;
}
