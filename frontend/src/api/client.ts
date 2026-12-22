// The transport every domain module shares: the base URL, the session token, the
// cache in front of reads, and the one request path writes go through.

import {
  cached,
  clear as clearCache,
  epochNow,
  inFlight,
  invalidateWhere,
  prefetchingNow,
  remember,
  stampNow,
  track,
} from "../lib/cache";

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/**
 * D194: where the API lives.
 *
 * Empty means *this origin*, which is what dev needs: `vite.config.ts` proxies every API
 * path to the local uvicorn, so a relative URL is correct and no CORS is involved at all.
 * A hosted build has no proxy — Pages serves static files and the API lives on another
 * host — so the origin is baked in at build time through `VITE_API_ORIGIN`, and the
 * bundle carries it. `setApiBaseUrl` still overrides both, which is how the jsdom suites
 * point the client at a live server.
 */
let baseUrl = normalizeBaseUrl(import.meta.env?.VITE_API_ORIGIN ?? "");

/** A base URL with its trailing slashes taken off, so joining a path cannot double one. */
function normalizeBaseUrl(value: string): string {
  return value.replace(/\/+$/, "");
}

/**
 * The session token, when this client has one.
 *
 * A browser authenticates with the cookie the gate set; that cookie is
 * HttpOnly, so nothing here could read it. Keeping the token too means a client
 * with no cookie jar — curl, the jsdom test — carries the same credential in a
 * header, and the browser sends both, which the API treats as one.
 */
let sessionToken = "";

/**
 * P1: which credential a request started under.
 *
 * A refusal can arrive late: a read that started before a successful unlock
 * answers 401 after it, and raising the gate for that refusal would relock
 * the session the owner just opened. Every request carries the generation it
 * started in, and a 401 raises the gate only when that generation is still
 * current. Unlocking and locking bump it, so every refusal still on its way
 * from before them is stale — with a cookie, with a header token, or with
 * neither. A refusal answering a request the current credential sent is never
 * stale, so a real expiry still raises the gate.
 */
let authGeneration = 0;

export function setSessionToken(value: string): void {
  sessionToken = value;
  authGeneration += 1;
}

export function clearSessionToken(): void {
  sessionToken = "";
  authGeneration += 1;
}

export function setApiBaseUrl(value: string): void {
  baseUrl = normalizeBaseUrl(value);
  // D52: bodies are keyed by full URL, so pointing the client somewhere else is a
  // new store — and a test's `beforeEach` starts cold without knowing the cache.
  clearCache();
}

/**
 * P1: the gate without a blocking read.
 *
 * A startup probe used to decide whether the session was live by asking for the
 * whole shelf and reading the refusal. That cost every fresh visit a 2.4 MB
 * read it did not need. Instead every protected request reports its own 401
 * here, and the app raises the unlock panel from whichever read was refused
 * first — the route's own read, on a direct link, is refusal enough.
 *
 * The gate's own conversation (`/session`) is excluded: a wrong secret is the
 * panel's error to print, not a new refusal to raise.
 */
type UnauthorizedListener = () => void;

const unauthorizedListeners = new Set<UnauthorizedListener>();

/** Subscribe to refusals; returns the unsubscribe. */
export function onUnauthorized(listener: UnauthorizedListener): () => void {
  unauthorizedListeners.add(listener);
  return () => {
    unauthorizedListeners.delete(listener);
  };
}

function notifyUnauthorized(path: string): void {
  if (path.startsWith("/session")) return;
  for (const listener of unauthorizedListeners) listener();
}

export function apiUrl(path: string): string {
  return `${baseUrl}${path}`;
}

/**
 * D52: is this GET one the cache may answer?
 *
 * Two reads never come from memory:
 * - `/fetches/status` — D43 polls it to watch a job, and a cached answer would
 *   freeze the counter at whatever it said when the page opened.
 * - `/notifications` — R3's bell and inbox must show an out-of-band new event on
 *   the first route change, not serve the previous unread count while a
 *   revalidate catches up behind it.
 */
function cacheable(path: string): boolean {
  return (
    !path.startsWith("/fetches/status") && !path.startsWith("/notifications")
  );
}

/** A store key as the path the router saw, without the API base. */
function pathOf(key: string): string {
  return key.slice(apiUrl("").length);
}

/**
 * P5: what a successful write forgets.
 *
 * Most writes keep the full reset: a read mark or a fetch changes counts every
 * screen draws, and an unrecognised path is assumed to do the same. Two families
 * are named precisely, because their writes touch only their own tables (checked
 * against the backend's readers):
 *
 * - A notification read or dismiss writes `notification_event`, which only the
 *   `/notifications` reads draw — and those are never cached, so the store is
 *   left alone entirely and the count stays fresh by construction.
 * - An ordinary reading-list edit writes the `user_reading_list*` tables, which
 *   only the `/lists` reads and the Library payloads draw (LISTS_SQL sits inside
 *   `/library` and `/library/gallery`). Those keys go — the summaries, the
 *   previews, the edited list's own detail and candidates — and every unrelated
 *   body stays, another list's detail included.
 *
 * Both go through `invalidateWhere`, so the invalidation is per key: an in-flight
 * read of an unrelated URL is neither dropped nor retried, and D73's re-ask fires
 * only for the keys the write actually changed.
 */
function invalidateAfterWrite(path: string): void {
  // A session change is a new world: every body came from the old one.
  if (path.startsWith("/session")) {
    clearCache();
    return;
  }
  if (/^\/notifications\/\d+\/(read|dismiss)$/.test(path)) {
    invalidateWhere((key) => pathOf(key).startsWith("/notifications"));
    return;
  }
  const list = /^\/lists\/(\d+)(?=[/?]|$)/.exec(path);
  if (list) {
    const id = list[1];
    invalidateWhere((key) => {
      const p = pathOf(key);
      return (
        p === "/lists" ||
        p.startsWith("/lists?") ||
        p === "/lists/previews" ||
        p === `/lists/${id}` ||
        p.startsWith(`/lists/${id}/`) ||
        p.startsWith(`/lists/${id}?`) ||
        p.startsWith("/library")
      );
    });
    return;
  }
  if (path === "/lists" || path.startsWith("/lists?")) {
    // A create: no detail exists for the new list yet; the summaries, the
    // previews and the Library's embedded counts move.
    invalidateWhere((key) => {
      const p = pathOf(key);
      return (
        p === "/lists" ||
        p.startsWith("/lists?") ||
        p === "/lists/previews" ||
        p.startsWith("/library")
      );
    });
    return;
  }
  // Unknown writes and mutations with wider effects keep the full reset.
  clearCache();
}

async function send<T>(
  path: string,
  init?: RequestInit,
  seen?: { status: number },
): Promise<T> {
  // The generation this request started in (P1): its 401 raises the gate only
  // while no unlock or lock has happened since — a late refusal from before an
  // unlock is stale and must not relock the new session.
  const generation = authGeneration;
  const response = await fetch(apiUrl(path), {
    ...init,
    // The API is a different origin in production (0003), so the cookie only
    // travels when credentials are asked for explicitly.
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...(sessionToken ? { "X-Longbox-Token": sessionToken } : {}),
      ...(init?.headers ?? {}),
    },
  });
  // Most callers want the body; the append wants to know 201 from 200, which is
  // the difference between "added" and "already in this list".
  if (seen) seen.status = response.status;

  if (!response.ok) {
    if (response.status === 401 && generation === authGeneration) {
      notifyUnauthorized(path);
    }
    let detail = `Request failed (${response.status})`;
    try {
      const payload = (await response.json()) as { detail?: unknown };
      if (typeof payload.detail === "string") {
        detail = payload.detail;
      }
    } catch {
      // The status and endpoint are enough when the body is not JSON.
    }
    throw new ApiError(response.status, detail);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  const text = await response.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

/**
 * D52: the read layer every view goes through, with the cache in front of it.
 *
 * Three cases, in the order a page meets them:
 *
 * - **cached, on a real read** — resolve with the body now, and revalidate behind
 *   the render. The refresh is tracked as the in-flight read for this URL, so a
 *   second mount in the same breath joins it instead of sending another.
 * - **in flight** — join it: two mounts of the same view are one request.
 * - **a prefetch** — and silent when the URL is cached or already moving, which is
 *   what makes hovering the same card twice free.
 *
 * Writes go straight out and clear what they changed on success: the counts, the
 * badges and the cards all read rows that a write has just changed. P5 names the
 * writes whose tables feed only some reads (see `invalidateAfterWrite`); everything
 * else still clears the whole store.
 *
 * D73 adds one rule to all three: a body that crossed a write is re-asked before it
 * is handed over, so a view never receives a pre-write body after a write has landed.
 * Since P5 the generations are per key, so the re-ask fires only for the keys the
 * write actually invalidated.
 */
export async function request<T>(
  path: string,
  init?: RequestInit,
  seen?: { status: number },
): Promise<T> {
  const method = (init?.method ?? "GET").toUpperCase();
  const key = apiUrl(path);

  if (method !== "GET" || !cacheable(path)) {
    const result = await send<T>(path, init, seen);
    if (method !== "GET") invalidateAfterWrite(path);
    return result;
  }

  const running = inFlight(key);
  const hit = cached<T>(key);

  if (prefetchingNow()) {
    if (running) return (await running) as T;
    if (hit !== undefined) return hit;
  } else if (running) {
    return (await running) as T;
  }

  // The generations this read belongs to: a write that lands while it is on its way
  // invalidates it, so its body is neither served as a join nor stored. Since P5 the
  // key carries its own stamp beside the store's epoch, so a covered write moves
  // only the keys it changed.
  const since = epochNow();
  const stamp = stampNow(key);

  /**
   * D73: a body that crossed a write is not this caller's answer.
   *
   * `since` and `stamp` are the generations the read started in. If a write landed
   * while it was on its way, the body counts rows the write has already changed, and
   * the caller is about to put it on screen — which is how a card flips back to the
   * value its own press replaced, and stays there until something else fetches. So
   * the read asks once more, in the world the write made, and answers with that.
   * Exactly one retry, never a loop: the second body is taken as it comes, because a
   * store that keeps refusing under a clicking owner would be a spinner.
   */
  async function readOnce(): Promise<T> {
    const first = await send<T>(path);
    if (since === epochNow() && stamp === stampNow(key)) {
      remember(key, first, Date.now(), since, stamp);
      return first;
    }
    const afterEpoch = epochNow();
    const afterStamp = stampNow(key);
    const second = await send<T>(path);
    remember(key, second, Date.now(), afterEpoch, afterStamp);
    return second;
  }

  if (hit !== undefined) {
    // Serve stale, refresh behind. A failed revalidate keeps what is drawn.
    void track(key, readOnce().catch(() => hit));
    return hit;
  }

  return track(key, readOnce());
}
