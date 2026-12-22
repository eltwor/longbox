/**
 * D60: keeping a panel mounted long enough to leave.
 *
 * `{open ? <Panel/> : null}` unmounts the panel in the same commit that closes it, so
 * there is nothing left for the browser to animate: the exit a reader never sees. This
 * is the one answer to that, and every surface that leaves through it — the overflow
 * menu, the pair picker's typeahead, the modal, the toast — shares it rather than each
 * carrying its own copy of the three states.
 *
 * The contract:
 *
 * - `open` true mounts the panel and flips `entered` on the next frame. A panel that
 *   mounts straight into its shown pose gives the browser nothing to animate *from*,
 *   which is why the enter needs the extra frame and the exit does not.
 * - `open` false moves it to `closing` and keeps it mounted for `exitMs`, then closes.
 * - A real `transitionend` on the panel partway through the *exit* closes it sooner than
 *   the fallback: the timer is the safety net (jsdom fires no transitions, and a panel
 *   stuck open is worse than one cut short), not the mechanism. The enter's own end is
 *   the one transitionend that must not close anything — D80, below.
 * - Unmounting mid-exit clears both timers, so a page that navigates away while a panel
 *   is closing leaves nothing behind to fire into a dead component. That is what makes
 *   twenty rapid open/close cycles leave no stuck overlay.
 */
import { useCallback, useEffect, useState } from "react";

export type PresencePhase = "closed" | "open" | "closing";

/** A frame of slack after the exit duration, so a real `transitionend` wins. */
const EXIT_SLACK_MS = 50;

export type Presence = {
  mounted: boolean;
  phase: PresencePhase;
  leaving: boolean;
  /** False for exactly one frame after mounting, which is what the enter animates from. */
  entered: boolean;
  /** Spread onto the panel: closes the exit as soon as the browser says it is done. */
  onTransitionEnd: (event: { target: EventTarget | null; currentTarget: EventTarget | null }) => void;
};

export function usePresence(open: boolean, exitMs: number): Presence {
  const [phase, setPhase] = useState<PresencePhase>(open ? "open" : "closed");
  const [entered, setEntered] = useState(false);

  useEffect(() => {
    setPhase((current) => {
      if (open) return "open";
      return current === "open" ? "closing" : current;
    });
  }, [open]);

  useEffect(() => {
    if (phase !== "open") {
      setEntered(false);
      return;
    }
    const frame = requestAnimationFrame(() => {
      // D99: read layout before the flip. The mount renders the panel in its from-pose
      // and this frame renders the pose it belongs in; if a browser ever coalesced the
      // two there would be nothing to animate between them and the enter would be a
      // cut. The read has no other purpose than the flush it forces: it is the
      // guarantee that the from-pose was computed and painted before `entered` moved.
      void document.documentElement.getBoundingClientRect();
      setEntered(true);
    });
    return () => cancelAnimationFrame(frame);
  }, [phase]);

  useEffect(() => {
    if (phase !== "closing") return;
    const timer = setTimeout(() => setPhase("closed"), exitMs + EXIT_SLACK_MS);
    return () => clearTimeout(timer);
  }, [phase, exitMs]);

  /**
   * D80: only the *exit* ends on a transition, and only the panel's own.
   *
   * The enter ends with a `transitionend` of its own — that is what an enter is — and
   * closing on it shut every menu, modal and toast about 200ms after it opened, which is
   * exactly as long as the fade-in takes. The owner could see the menu, and it was gone
   * before the pointer crossed the gap to an item. So the phase is checked, and the
   * check is a functional update so a stale closure cannot close an open panel either.
   * A child that fades (an item's hover colour) bubbles here too and must not cut the
   * exit short, which is what the target comparison is for.
   */
  const onTransitionEnd = useCallback(
    (event: { target: EventTarget | null; currentTarget: EventTarget | null }) => {
      if (event.target !== event.currentTarget) return;
      setPhase((current) => (current === "closing" ? "closed" : current));
    },
    [],
  );

  return {
    mounted: phase !== "closed",
    phase,
    leaving: phase === "closing",
    entered,
    onTransitionEnd,
  };
}

/**
 * The last value a nullable piece of state held.
 *
 * A modal whose props come from `{confirm ? <ConfirmModal …> : null}` has no props to
 * render on the frame it closes, and the exit needs one more render. Holding the last
 * non-null value is what lets the panel leave with its own content instead of blanking
 * first.
 */
export function useLastDefined<T>(value: T | null | undefined): T | null {
  const [held, setHeld] = useState<T | null>(value ?? null);
  if (value !== null && value !== undefined && value !== held) setHeld(value);
  return held;
}
