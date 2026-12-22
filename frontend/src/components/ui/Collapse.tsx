import { useRef, type ReactNode } from "react";

import { useReducedMotion } from "../../lib/motion";
import { motionRows } from "./kit";

/**
 * D61: past this many rows, the body fades instead of opening its height.
 *
 * The height animation is one transitioned property and costs nothing itself, but the
 * content inside it is being laid out on every frame — a month with a hundred groups
 * re-lays a page of rows sixty times, which is the jank the block names. Sixty is where
 * the noise starts; below it the movement is worth keeping.
 */
export const COLLAPSE_FADE_AFTER = 60;

/**
 * D57: the accordion body — `grid-template-rows` from `0fr` to `1fr`; D61: two modes.
 *
 * DESIGN.md allows exactly one layout animation, and this is it: there is no other
 * way to animate to a content height without measuring the content in JavaScript and
 * setting a pixel height, which is worse in every direction (it needs a second layout
 * pass, it goes stale when a cover loads, and it animates `height`, a property the
 * rules do not allow). A one-row grid whose row is `1fr` when open and `0fr` when
 * closed, with the child `overflow-hidden`, gives the same movement with one
 * transitioned property.
 *
 * `count` is the number of rows the body holds. Over `COLLAPSE_FADE_AFTER` the rows
 * snap and the body fades instead: one opacity transition on the body itself, which is
 * a single node, not the wall inside it. `data-collapse-mode` says which one ran, so a
 * test can tell the difference without decoding classes.
 *
 * The children stay mounted while closed — that is what makes the animation possible
 * — so the closed state has to say so: `aria-hidden` and `inert` take the subtree out
 * of the accessibility tree and out of the tab order. A collapse that is only
 * visually shut is a keyboard trap.
 *
 * Reduced motion keeps the mechanism and drops the transition: the same rows, set
 * instantly. The element keeps `data-motion-move`, so the stylesheet's rule catches it
 * even before the hook has run. The reduced path is the fade, one beat, because opacity
 * is state and the rules keep it.
 */
export function Collapse({
  open,
  children,
  id,
  count = 0,
}: {
  open: boolean;
  children: ReactNode;
  /** Where a trigger's `aria-controls` points; the element is the one the rows are on. */
  id?: string;
  /** Rows in the body; over the cap the body fades rather than opening its height. */
  count?: number;
}) {
  const reduced = useReducedMotion();
  const fade = count > COLLAPSE_FADE_AFTER;
  const moving = !reduced && !fade;

  return (
    <div
      id={id}
      data-component="Collapse"
      data-state={open ? "open" : "closed"}
      data-collapse-mode={fade ? "fade" : "rows"}
      data-motion={reduced ? "instant" : "animate"}
      data-motion-move
      style={{ gridTemplateRows: open ? "1fr" : "0fr" }}
      className={`grid ${moving ? motionRows : ""}`}
    >
      <div
        className={`overflow-hidden ${
          fade
            ? `transition-opacity duration-fast ease-out ${open ? "opacity-100" : "opacity-0"}`
            : ""
        }`}
        aria-hidden={!open}
        inert={!open}
      >
        {children}
      </div>
    </div>
  );
}

/**
 * D61: has this body ever been open?
 *
 * `Collapse` keeps what it is given mounted while it shuts — that is what lets it play
 * the close — but a *page* with five folded months should not ship five months of pills
 * to a reader who has opened none of them. This says when the caller may start handing
 * the body over: from the first open, and never before. The content arrives in the same
 * commit as the row's `1fr`, so the open still animates from a painted `0fr`.
 */
export function useEverOpened(open: boolean): boolean {
  // A ref, not state, on purpose: the answer has to be true in the very render that
  // opens the body. State would answer on the *next* render, and on History that is a
  // frame in which the month is open and empty — which is the shape a reader sees as a
  // flicker, and a test sees as a missing row.
  const everOpened = useRef(open);
  if (open) everOpened.current = true;
  return everOpened.current;
}

/**
 * D61: the chevron that turns in step with the body.
 *
 * One glyph, rotated by `transform`, so the marker and the movement are one gesture
 * rather than two. D156: it turns at `move` — the slowest token there is — because at
 * `base` the flip was over before the eye found it, which the owner reported as "no
 * animation at all". The rows still open at `base`; only the marker took the longer
 * clock, and it takes it everywhere, so a fold reads the same on every page.
 *
 * It is `aria-hidden` because the button that carries it already says `aria-expanded`
 * — a screen reader should hear the state once.
 */
export function CollapseChevron({ open }: { open: boolean }) {
  const reduced = useReducedMotion();
  return (
    <span
      aria-hidden="true"
      data-chevron={open ? "open" : "closed"}
      className={`inline-block shrink-0 text-dim ${
        reduced ? "" : "transition-[transform,translate,scale,rotate] duration-move ease-out"
      } ${open ? "rotate-90" : ""}`}
    >
      ▸
    </span>
  );
}
