/**
 * D52: the page's memory of what it has already asked for.
 *
 * Every view fetched in an effect and `api.ts` had no cache, so every navigation —
 * Back included — paid a fresh SQL round trip. This is the smallest thing that stops
 * that: a map from URL to the last successful body, a map of what is already on its
 * way, and two rules.
 *
 * **Serve stale, refresh behind.** A GET with a cached body resolves with that body
 * immediately and starts one background revalidate (never a second while one runs).
 * A repeat visit therefore paints at once, and what it paints is at most one visit
 * old; the next visit paints the fresher one. The refresh is silent on failure: a
 * failed revalidate leaves the body it could not better, because a 500 is not worth
 * blanking a page that is already drawn.
 *
 * **A prefetch may repeat for free.** `intent()` marks the calls made for a hover or
 * a boot: if the URL is cached *or* in flight, nothing is sent at all. That is what
 * makes hovering the same card three times one call, and the click on it instant.
 *
 * What is never cached: anything that is not a GET (writes are rare, and a successful
 * write clears what it changed), a response that is not 2xx (so a 401 is never
 * remembered as an answer), `/fetches/status` (D43 polls it, and a cached poll would
 * freeze the counter), and a 204, which has no body to serve.
 *
 * P5 narrows what a write clears. A full reset still answers for session and base
 * changes, unknown writes and mutations with wider effects; a covered write — a
 * notification read, an ordinary reading-list edit — names the keys its tables feed
 * and leaves every other body, join and generation alone. Each key therefore carries
 * its own invalidation stamp beside the store's global epoch, so D73's protection
 * (a body that crossed a write is neither joined nor remembered, and its read
 * re-asks once) applies per key instead of per store.
 */

/** One body, and when it arrived. `at` is what a caller can report or age out. */
export type Entry = { data: unknown; at: number };

const store = new Map<string, Entry>();

/**
 * One read on its way. `epoch` and `stamp` are the generations it started in: a
 * write that invalidates this key while it flies makes them stale, so the read is
 * neither joined nor remembered (D73, per key since P5).
 */
type Pending = { promise: Promise<unknown>; epoch: number; stamp: number };

/**
 * Every read on its way for a key, not just the newest. A targeted write stamps
 * the key, and the next read starts without joining the pre-write one — so two
 * reads of one key can be on their way at once, and the stamp must outlive both.
 */
const pending = new Map<string, Set<Pending>>();

/**
 * How many writes have cleared the whole store.
 *
 * A read that was already on its way when a full reset landed belongs to the world
 * before it: joining it after the reset would hand back a stale body under a fresh
 * request, and letting its revalidate call `remember` would put that body back into
 * the store the reset just emptied. Both are checked against this counter.
 */
let epoch = 0;

/**
 * P5: how many targeted writes have invalidated one key.
 *
 * The global `epoch` still answers for full resets; a covered write must not retry
 * the whole store's in-flight reads, so each key carries its own stamp. An entry
 * exists only while the key holds a cached body or a read on its way, which keeps
 * the map bounded by the store itself — `clear()` empties it with everything else.
 */
const stamps = new Map<string, number>();

/** How many prefetch calls are open right now; `0` means a real read. */
let prefetching = 0;

/** The cached body for `key`, or `undefined` — which is also "never asked". */
export function cached<T>(key: string): T | undefined {
  return store.get(key)?.data as T | undefined;
}

export function isCached(key: string): boolean {
  return store.has(key);
}

/** When the cached body arrived, in epoch milliseconds. */
export function cachedAt(key: string): number | undefined {
  return store.get(key)?.at;
}

/**
 * The read already on its way for `key`, so two mounts share one request. A read
 * whose generations a write has since moved is not on its way any more: joining it
 * would hand back a pre-write body under a fresh request.
 */
export function inFlight(key: string): Promise<unknown> | undefined {
  const reads = pending.get(key);
  if (!reads) return undefined;
  const stamp = stamps.get(key) ?? 0;
  for (const entry of reads) {
    if (entry.epoch === epoch && entry.stamp === stamp) return entry.promise;
  }
  return undefined;
}

/** The store's generation; a caller that starts a read holds it until that read ends. */
export function epochNow(): number {
  return epoch;
}

/** The key's own invalidation generation; a read holds it until that read ends. */
export function stampNow(key: string): number {
  return stamps.get(key) ?? 0;
}

/**
 * Keep `data` for `key`. `since` and `stamp` are the generations the read started
 * in: a body that arrived across a write is dropped rather than stored, because the
 * write invalidated it and the next read must go to the server.
 */
export function remember(
  key: string,
  data: unknown,
  at = Date.now(),
  since = epoch,
  stamp = stamps.get(key) ?? 0,
): void {
  if (since !== epoch) return;
  if (stamp !== (stamps.get(key) ?? 0)) return;
  store.set(key, { data, at });
}

/** Drop the key's stamp once neither a body nor a read on its way still needs it. */
function dropStampIfIdle(key: string): void {
  if (!store.has(key) && !pending.has(key)) stamps.delete(key);
}

export function forget(key: string): void {
  store.delete(key);
  dropStampIfIdle(key);
}

/**
 * D144: drop every body a predicate names, and leave the rest of the store alone.
 *
 * A pairing that lands inside a background job commits *after* the POST that started
 * it, so the POST's `clear()` is already spent and any read of that volume between the
 * two is a pre-pair body nothing invalidates. This is the narrow forget that fixes it:
 * the page names the volume it acted on, and only that volume's reads go. Reads already
 * on their way are left alone, as they were before P5; a write that needs them stamped
 * uses `invalidateWhere`.
 */
export function forgetWhere(named: (key: string) => boolean): void {
  for (const key of [...store.keys()]) {
    if (named(key)) {
      store.delete(key);
      dropStampIfIdle(key);
    }
  }
}

/**
 * P5: drop every body a predicate names, stamp every read of those keys that is on
 * its way, and leave the rest of the store untouched.
 *
 * A covered write invalidates only the keys whose data it changed. Their cached
 * bodies go; their in-flight reads are stamped, so a new read neither joins the
 * pre-write request nor stores its body, and the pre-write read re-asks once (D73,
 * now per key). Every unrelated key keeps its body, its join and its generation: no
 * retry it did not earn.
 *
 * The stamp map stays bounded: an entry lives only while its key holds a body or a
 * read on its way, and `clear()` empties it with the store.
 */
export function invalidateWhere(named: (key: string) => boolean): void {
  for (const key of [...store.keys()]) {
    if (named(key)) store.delete(key);
  }
  for (const [key, reads] of [...pending]) {
    if (named(key) && reads.size > 0) {
      stamps.set(key, (stamps.get(key) ?? 0) + 1);
    }
  }
  for (const key of [...stamps.keys()]) {
    dropStampIfIdle(key);
  }
}

export function clear(): void {
  store.clear();
  pending.clear();
  stamps.clear();
  epoch += 1;
}

export function size(): number {
  return store.size;
}

/** How many keys carry an invalidation stamp — bounded by the store and its reads. */
export function stampSize(): number {
  return stamps.size;
}

/**
 * Register `work` as a read on its way for `key`.
 *
 * The entry is removed when the work settles, so a failed read can be tried again
 * and `inFlight` never reports a request that is already over. The entry carries the
 * generations current at this call; callers start a read and track it in the same
 * turn, so those are the generations the read started in.
 */
export function track<T>(key: string, work: Promise<T>): Promise<T> {
  const started = work as Promise<unknown>;
  const entry: Pending = { promise: started, epoch, stamp: stamps.get(key) ?? 0 };
  const reads = pending.get(key);
  if (reads) reads.add(entry);
  else pending.set(key, new Set([entry]));
  return work.finally(() => {
    const current = pending.get(key);
    if (!current) return;
    current.delete(entry);
    if (current.size === 0) {
      pending.delete(key);
      dropStampIfIdle(key);
    }
  });
}

/**
 * Run `loader` as a prefetch: no call at all when the URL is cached or in flight.
 *
 * The flag is read synchronously by `request`, which is why it is a counter set and
 * cleared around the loader's first turn rather than a property of the promise: the
 * whole point is that the decision is made before anything is sent.
 */
export function intent(loader: () => Promise<unknown>): void {
  prefetching += 1;
  try {
    void loader().catch(() => undefined);
  } catch {
    // A prefetch that threw has learned nothing; the click will ask for real.
  } finally {
    prefetching -= 1;
  }
}

export function prefetchingNow(): boolean {
  return prefetching > 0;
}
