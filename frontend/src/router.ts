/**
 * Hash routing, by hand.
 *
 * The app already navigated with view state, and that state is what every test
 * mounts. A router library would replace it; this keeps it and adds one thing:
 * the address bar mirrors the state, and a URL can rebuild the state.
 *
 * Hash routing is the choice recorded in `spec/DECISIONS/0004-hash-routing.md`.
 * Nothing is served for `#/...` — the fragment never leaves the browser — so a
 * static host needs no rewrite rule and a bookmark is just a URL.
 *
 * Two kinds of movement, deliberately different:
 *
 * - **Navigation** (a different view, a volume, an issue, a character) pushes a
 *   history entry, so Back returns to the previous place.
 * - **Filtering** (a page, a query, a month) replaces the current entry. One
 *   history entry per keystroke would make Back useless.
 */

import { useEffect, useState } from "react";

export type RouteParams = Record<string, string>;
export type Route = { path: string; params: RouteParams };

// Route names are independent of their placement in AppNavigation.
export const VIEWS = [
  "search",
  "library",
  "discover",
  "characters",
  "creators",
  "editions",
  "history",
  "pending",
] as const;
export type NavView = (typeof VIEWS)[number];
export type View = NavView | "notifications" | "up-next" | "issues";

/** What a URL means: a view, plus the thing it has open, if any. */
export type Destination = {
  view: View;
  issueId: number | null;
  volumeId: number | null;
  characterId: number | null;
  creatorId: number | null;
};

export const HOME = "/library";

//: D146: a retired address still sits in somebody's history and bookmarks. These
//: paths no longer name a view, so the app rewrites the hash on arrival instead of
//: leaving a URL in the bar that says something the page behind it is not.
const REDIRECTS: Record<string, string> = { "/gallery": HOME };

/** The address a retired path is rewritten to, or `null` when it still exists. */
export function redirectOf(path: string): string | null {
  return REDIRECTS[path] ?? null;
}

//: `pushState` fires no event, so the app announces its own navigation. Without
//: this, writing the URL would leave the rendered view behind.
const ROUTE_EVENT = "longbox:route";

/** `#/discover?page=2&q=batman` → `{path: "/discover", params: {page, q}}`. */
export function parseHash(hash: string): Route {
  const raw = hash.startsWith("#") ? hash.slice(1) : hash;
  const [pathPart = "", queryPart = ""] = raw.split("?", 2);
  const path = pathPart.replace(/\/+$/, "");
  const params: RouteParams = {};
  for (const [key, value] of new URLSearchParams(queryPart)) {
    if (value !== "") params[key] = value;
  }
  return { path: path.startsWith("/") ? path : HOME, params };
}

export function formatHash(route: Route): string {
  const query = new URLSearchParams(
    Object.entries(route.params).filter(([, value]) => value !== ""),
  ).toString();
  return `#${route.path}${query ? `?${query}` : ""}`;
}

export function currentRoute(): Route {
  if (typeof window === "undefined") return { path: HOME, params: {} };
  return parseHash(window.location.hash);
}

/** Current query parameters, for a view that initialises its filters from them. */
export function currentParams(): RouteParams {
  return currentRoute().params;
}

function positiveInt(value: string | null | undefined): number | null {
  if (!value || !/^\d+$/.test(value)) return null;
  const number = Number(value);
  return number > 0 ? number : null;
}

/**
 * The route table, in one place. Every path the app can produce is here, and
 * anything unrecognised is the library rather than an error page — a mistyped
 * bookmark should still show the shelf.
 */
export function destination(path: string): Destination {
  const parts = path.split("/").filter(Boolean);
  const [head = "", second = ""] = parts;
  const id = positiveInt(second);
  const base = {
    view: "library" as View,
    issueId: null,
    volumeId: null,
    characterId: null,
    creatorId: null,
  };

  if (head === "") return base;
  if (VIEWS.includes(head as NavView) && parts.length === 1) {
    return { ...base, view: head as NavView };
  }
  if (head === "notifications" && parts.length === 1) {
    return { ...base, view: "notifications" };
  }
  if (head === "up-next" && parts.length === 1) {
    return { ...base, view: "up-next" };
  }
  if (head === "volumes" && id !== null) {
    return { ...base, view: "discover", volumeId: id };
  }
  if (head === "issues" && parts.length === 1) {
    return { ...base, view: "issues" };
  }
  if (head === "issues" && id !== null) {
    // The issue view is an overlay: the shelf sits behind it, so Back from a
    // bookmark still lands somewhere that exists.
    return { ...base, view: "library", issueId: id };
  }
  if (head === "characters" && id !== null) {
    return { ...base, view: "characters", characterId: id };
  }
  if (head === "creators" && id !== null) {
    return { ...base, view: "creators", creatorId: id };
  }
  return base;
}

/** Write the URL. `push` adds a history entry; `replace` rewrites this one. */
export function navigate(
  route: Route,
  options: { replace?: boolean } = {},
): Route {
  const hash = formatHash(route);
  if (typeof window === "undefined") return route;
  if (window.location.hash !== hash) {
    const state = { longbox: true };
    if (options.replace) {
      window.history.replaceState(state, "", hash);
    } else {
      window.history.pushState(state, "", hash);
    }
  }
  window.dispatchEvent(new Event(ROUTE_EVENT));
  return route;
}

/**
 * Mirror a view's filters into the URL without adding a history entry.
 *
 * `path` guards the write: a grid that stays mounted while a volume is open must
 * not paint its page and query onto the volume's URL.
 */
export function syncParams(params: RouteParams, path: string): void {
  const route = currentRoute();
  if (route.path !== path) return;
  const merged: RouteParams = { ...route.params };
  for (const [key, value] of Object.entries(params)) {
    if (value === "") {
      delete merged[key];
    } else {
      merged[key] = value;
    }
  }
  navigate({ path: route.path, params: merged }, { replace: true });
}

/** The URL, kept current through Back, forward and a hand-edited address bar. */
export function useRoute(): Route {
  const [route, setRoute] = useState<Route>(currentRoute);

  useEffect(() => {
    const sync = () => setRoute(currentRoute());
    window.addEventListener("hashchange", sync);
    window.addEventListener("popstate", sync);
    window.addEventListener(ROUTE_EVENT, sync);
    return () => {
      window.removeEventListener("hashchange", sync);
      window.removeEventListener("popstate", sync);
      window.removeEventListener(ROUTE_EVENT, sync);
    };
  }, []);

  return route;
}
