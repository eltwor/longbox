/**
 * D59: a pointer that *rests* on a card is asking to go there; a pointer sweeping
 * across a wall of them is not.
 *
 * D52 warmed a route on `mouseenter`, which on a grid of forty volumes is forty reads
 * as the cursor crosses the page — the cache makes each one cheap, but "cheap" is not
 * "free", and a prefetch that fires on a sweep is spent on a page nobody opened.
 *
 * So the prefetch waits for the pointer to rest, for one tenth of a second, and is
 * cancelled the moment it moves on. Keyboard focus is not a sweep: `focus` prefetches
 * at once, because tabbing to a card *is* the intent.
 *
 * Touch is skipped outright. A tap fires `pointerenter` and then a click in quick
 * succession, so a prefetch started on the enter is a request racing the one the click
 * is about to make — and on a phone the tap is the decision, not the hover.
 */
import { useCallback, useEffect, useRef } from "react";

import { prefetchRoute } from "./routes";

/** How long a pointer has to stay before the read is worth starting. */
export const PREFETCH_REST_MS = 100;

type EnterEvent = { pointerType?: string };

export type RestPrefetch = {
  onPointerEnter: (event: EnterEvent) => void;
  onPointerLeave: () => void;
  onFocus: () => void;
  onBlur: () => void;
};

/**
 * The handlers a card spreads onto its link. `href` is the same address the link
 * carries; a card without one gets no-ops.
 */
export function useRestPrefetch(href: string | null | undefined): RestPrefetch {
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const cancel = useCallback(() => {
    if (timer.current !== null) {
      clearTimeout(timer.current);
      timer.current = null;
    }
  }, []);

  useEffect(() => cancel, [cancel, href]);

  const onPointerEnter = useCallback(
    (event: EnterEvent) => {
      if (!href) return;
      // `pointerType` is absent on a plain `mouseenter` (and in jsdom's fireEvent),
      // which is a mouse: the touch check is what matters, and it only ever fires on
      // a pointer event that says so.
      if (event.pointerType && event.pointerType !== "mouse") return;
      cancel();
      timer.current = setTimeout(() => {
        timer.current = null;
        prefetchRoute(href);
      }, PREFETCH_REST_MS);
    },
    [cancel, href],
  );

  const onFocus = useCallback(() => {
    if (!href) return;
    cancel();
    prefetchRoute(href);
  }, [cancel, href]);

  return { onPointerEnter, onPointerLeave: cancel, onFocus, onBlur: cancel };
}
