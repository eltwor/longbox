/**
 * D57: navigation that a View Transition can be wrapped around.
 *
 * The router (`router.ts`) writes the hash and announces it; React re-renders when it
 * feels like it. `document.startViewTransition` wants the opposite: a callback whose
 * promise resolves when the DOM is in its new state, so the browser can snapshot
 * before and after. So the wrapper resolves that promise from React's own commit — a
 * layout effect in `App` calls `routeCommitted()` for every route it renders — and not
 * from a `setTimeout` that would be right most of the time.
 *
 * It is bounded anyway: 400ms after the navigation, the promise resolves whether the
 * commit arrived or not. A transition that never ends freezes the page behind a
 * snapshot, and a late route is much worse than a plain swap.
 *
 * Three things deliberately do **not** go through this wrapper — Back, forward, and a
 * hand-edited address bar. They are the browser's own navigation: `popstate`/`hashchange`
 * fire after the URL has already changed, so there is nothing to snapshot *before*, and
 * wrapping them would mean fighting the history API for no visible gain. Those swaps are
 * plain, which is also what reduced motion gets and what Firefox gets (no
 * `startViewTransition`).
 *
 * D63 routes clicks through it, by way of `startRouteChange`, and adds the shared
 * cover: one `view-transition-name` on the cover being left and the cover being
 * arrived at, set from the *destination's address* so the two sides cannot drift and
 * cannot accidentally share a name with a third element.
 */

import { formatHash, navigate, type Route } from "../router";
import { prefersReducedMotion } from "./motion";

/** A route that never commits must not hold the page: resolve after this. */
export const COMMIT_TIMEOUT_MS = 400;

type TransitionDocument = Document & {
  startViewTransition?: (callback: () => Promise<void> | void) => {
    finished: Promise<void>;
    ready: Promise<void>;
  };
};

let waiter: ((route: Route) => void) | null = null;

/**
 * D63: the name a cover is known by during a morph — derived from the address.
 *
 * `#/volumes/4563` becomes `vt-volumes-4563`: a valid custom-ident, stable for that
 * page, and identical on the card that was clicked and the header that arrived, because
 * both compute it from the same string rather than from an id one of them has to guess.
 * Names may only contain letters, digits, `-` and `_`, which is why everything else is
 * squeezed to a dash.
 */
export function morphName(href: string): string {
  const bare = href.replace(/^#/, "").replace(/^\/+/, "");
  return `vt-${bare.replace(/[^a-zA-Z0-9_-]+/g, "-").replace(/-+$/, "")}`;
}

/**
 * Start from the top: a new place is read from its beginning, not its middle.
 *
 * D198: this is also how a page change lands, so the control that turns the page
 * imports the same call rather than deciding again — one place decides *how* the app
 * returns to the top. `behavior` is deliberately left at its default (auto): DESIGN.md
 * forbids a smooth scroll here, because the reader is going somewhere, not watching a
 * thing travel.
 */
export function toTop(): void {
  if (typeof window !== "undefined") window.scrollTo({ top: 0, left: 0 });
}

export function supportsViewTransitions(): boolean {
  if (typeof document === "undefined") return false;
  return typeof (document as TransitionDocument).startViewTransition === "function";
}

/**
 * Announce that a route has rendered. Called from `App`'s layout effect, for every
 * route including the one the app started on — a commit with nobody waiting is a no-op.
 */
export function routeCommitted(route: Route): void {
  const pending = waiter;
  waiter = null;
  pending?.(route);
}

/**
 * Navigate, with a cross-fade around it when the browser can and the reader allows.
 *
 * The `path` is compared rather than the whole route because the wrapper is called with
 * the destination while the commit carries whatever params the view normalised into the
 * URL; they are the same place.
 */
export async function navigateWithTransition(
  route: Route,
  options: { replace?: boolean } = {},
): Promise<Route> {
  if (!supportsViewTransitions() || prefersReducedMotion()) {
    const moved = navigate(route, options);
    toTop();
    return moved;
  }
  startRouteChange(() => void navigate(route, options), { href: formatHash(route) });
  return route;
}

/**
 * D63: run a navigation inside a View Transition, with an optional cover morph.
 *
 * `run` does the actual moving — a click handler that writes the hash and lets React
 * re-render, in practice — and the promise handed to the browser resolves when `App`
 * reports the route committed, or at `COMMIT_TIMEOUT_MS` whichever comes first.
 *
 * The morph is two pieces of the same name: `morph` is the element being left (the
 * clicked cover), and it wears `morphName(href)` for exactly as long as the transition
 * lives. The destination's cover wears the same name as a plain style, so the browser
 * pairs them across the two snapshots. If the reader opens the address in a new tab,
 * or the route is reached by Back, nothing sets the name on an outgoing element and the
 * swap is plain — which is also what a browser without the API, and a reader who asked
 * for no motion, gets.
 */
export function startRouteChange(
  run: () => void,
  options: { href: string; morph?: HTMLElement | null },
): void {
  if (!supportsViewTransitions() || prefersReducedMotion()) {
    run();
    toTop();
    return;
  }

  const name = morphName(options.href);
  const from = options.morph ?? null;
  if (from) from.style.viewTransitionName = name;

  const entered = new Promise<void>((resolve) => {
    let settled = false;
    const settle = () => {
      if (settled) return;
      settled = true;
      waiter = null;
      clearTimeout(timer);
      resolve();
    };
    const timer = setTimeout(settle, COMMIT_TIMEOUT_MS);
    waiter = () => settle();
  });

  const transition = (document as TransitionDocument).startViewTransition!(() => {
    run();
    // Inside the update, so the arriving snapshot is already at the top.
    toTop();
    return entered;
  });
  // A browser that aborts the transition (a second navigation, a hidden tab) rejects
  // `finished`. Nothing here depends on it finishing, and an unhandled rejection is a
  // console error on every fast click. The name is released either way: a cover left
  // wearing one is a second element the next morph cannot share a name with.
  void transition.finished
    .catch(() => undefined)
    .finally(() => {
      waiter = null;
      if (from) from.style.viewTransitionName = "";
    });
}
