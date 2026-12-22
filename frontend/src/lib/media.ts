/**
 * D104/R3: one answer to "does the window answer this query".
 *
 * Two queries, deliberately different:
 *
 * - `WIDE_QUERY` is the layout's `48rem` (DESIGN.md, Responsive), used by
 *   EntityHeader, VolumeCard, HistoryView, IssueView and VolumeView.
 * - `NAV_QUERY` is the header-only `68rem` exception (DESIGN.md, Top-nav
 *   exception), used only by AppNavigation's wide/mobile branch.
 *
 * The *header* asks the window rather than a container — the nav sits in the sticky
 * header, not inside `<main>`, so a container query there would have no ancestor to
 * resolve against and would never fire.
 *
 * The answer has to reach React rather than the stylesheet, because below the
 * breakpoint the horizontal nav is *replaced* by the bottom bar. Both placements share
 * one set of links. A media query is external state, so this is `useSyncExternalStore`, like `useReducedMotion`
 * in `lib/motion.ts` — and for the same reason: a component reading `matchMedia`
 * during render would never hear it change.
 *
 * jsdom has no media queries at all, which is why the fallback is the window's width
 * rather than `false`: 1024px is the default there, the same number `CreatorsView`
 * already reads when it picks a pane. Each query keeps its own pixel threshold:
 * 768px for `WIDE_QUERY` and 1088px for the header-only `NAV_QUERY`. A spec that wants
 * the other branch mocks `window.matchMedia` itself.
 */

import { useCallback, useSyncExternalStore } from "react";

/** The layout breakpoint: DESIGN.md's `md` (`48rem`). */
export const WIDE_QUERY = "(min-width: 48rem)";

/** The header-only breakpoint: DESIGN.md's R4 top-nav exception (`68rem`). */
export const NAV_QUERY = "(min-width: 68rem)";

/** What the queries are in pixels, for the browsers that cannot answer them. */
const WIDE_QUERY_PX = 768;
const NAV_QUERY_PX = 1088;

function queryMatches(query: string): boolean {
  if (typeof window === "undefined") return false;
  if (typeof window.matchMedia !== "function") {
    if (query === WIDE_QUERY) return window.innerWidth >= WIDE_QUERY_PX;
    if (query === NAV_QUERY) return window.innerWidth >= NAV_QUERY_PX;
    return false;
  }
  return window.matchMedia(query).matches;
}

export function useMediaQuery(query: string): boolean {
  const subscribe = useCallback(
    (listener: () => void) => {
      if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
        return () => undefined;
      }
      const list = window.matchMedia(query);
      list.addEventListener?.("change", listener);
      return () => list.removeEventListener?.("change", listener);
    },
    [query],
  );
  return useSyncExternalStore(subscribe, () => queryMatches(query), () => false);
}
