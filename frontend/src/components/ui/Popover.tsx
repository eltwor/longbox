import type { ReactNode } from "react";

import { durationMs, useReducedMotion } from "../../lib/motion";
import { usePresence } from "../../lib/presence";
import { motionEnter, shadowModal } from "./kit";

/**
 * D57: a panel that can leave.
 *
 * A conditional `{open ? <Panel/> : null}` unmounts the panel in the same commit that
 * closes it, so an exit has nothing to play on — the panel is already gone when the
 * browser looks. Presence is the fix: the panel stays mounted for one exit after
 * `open` goes false, carries the leaving classes, and unmounts on `transitionend` or
 * on a fallback timer (a browser fires the event; jsdom fires nothing, and a panel
 * stuck open is worse than one cut short).
 *
 * The enter needs two frames for the same reason in reverse: mounting straight into
 * `scale-100 opacity-100` gives the browser nothing to animate *from*, so the panel
 * mounts at `scale-95 opacity-0` and flips on the next frame. That is DESIGN.md's
 * popover recipe — opacity plus a 4% scale from the trigger's corner — and the exit
 * is opacity only, at `fast`.
 *
 * Under reduced motion the scale goes and the fade stays: opacity is state, and a
 * panel that appeared with no fade at all reads as a glitch. Unmounting mid-exit
 * clears the timer, so a page that navigates away while closing leaves nothing behind
 * to fire into a dead component.
 */
export function Popover({
  open,
  children,
  label,
  align = "right",
}: {
  open: boolean;
  children: ReactNode;
  label: string;
  /** Which corner the panel grows from, matching the trigger's side. */
  align?: "left" | "right";
}) {
  const reduced = useReducedMotion();
  // D60: the presence helper owns the three states; this component owns the pose.
  const presence = usePresence(open, durationMs("fast"));
  const { phase, leaving, entered } = presence;

  if (phase === "closed") return null;

  const shown = leaving || entered;
  const origin = align === "right" ? "origin-top-right" : "origin-top-left";
  // D106: one shorthand — opacity at `fast` on `ease-out`, movement at `move` on
  // `ease-move` — so the fade completes while the panel is still travelling. Under
  // reduced motion the movement goes and the fade stays.
  const timing = leaving
    ? "transition-opacity duration-fast ease-in"
    : reduced
      ? "transition-opacity duration-base ease-out"
      : motionEnter;
  const pose = leaving
    ? "opacity-0"
    : reduced
      ? `${shown ? "opacity-100" : "opacity-0"}`
      : `${shown ? "translate-y-0 scale-100 opacity-100" : "-translate-y-4 scale-[0.92] opacity-0"} ${origin}`;

  return (
    <div
      role="dialog"
      aria-label={label}
      data-component="Popover"
      data-state={phase}
      data-motion={reduced ? "instant" : "animate"}
      onTransitionEnd={presence.onTransitionEnd}
      className={`absolute top-full z-50 mt-2 w-52 rounded-lg border border-line bg-surface p-1 ${shadowModal} ${
        align === "right" ? "right-0" : "left-0"
      } ${timing} ${pose}`}
    >
      {children}
    </div>
  );
}
