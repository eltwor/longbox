/**
 * D52: the store itself — what it keeps, what it forgets, and what a prefetch costs.
 *
 * These are the rules `api.ts` relies on, stated without a server: a body is kept by
 * URL, a read already on its way is shared rather than sent twice, and a prefetch
 * marks itself so the request layer can decline to send anything at all.
 */
import { afterEach, describe, expect, it } from "vitest";

import {
  cached,
  cachedAt,
  clear,
  epochNow,
  forget,
  inFlight,
  intent,
  invalidateWhere,
  isCached,
  prefetchingNow,
  remember,
  size,
  stampNow,
  stampSize,
  track,
} from "./cache";

afterEach(() => {
  clear();
});

describe("D52: the route cache", () => {
  it("keeps a body by URL, and says when it arrived", () => {
    expect(isCached("http://x/library")).toBe(false);
    remember("http://x/library", { issues: 3 }, 1000);
    expect(cached<{ issues: number }>("http://x/library")).toEqual({ issues: 3 });
    expect(cachedAt("http://x/library")).toBe(1000);
    expect(size()).toBe(1);
    // A different URL is a different answer, even when the paths look alike.
    expect(isCached("http://x/library?page=2")).toBe(false);
  });

  it("forgets one URL, and then everything", () => {
    remember("http://x/a", 1);
    remember("http://x/b", 2);
    forget("http://x/a");
    expect(isCached("http://x/a")).toBe(false);
    expect(isCached("http://x/b")).toBe(true);
    clear();
    expect(size()).toBe(0);
  });

  it("shares the read that is already on its way, and drops it when it lands", async () => {
    const work = Promise.resolve("body");
    const tracked = track("http://x/one", work);
    expect(inFlight("http://x/one")).toBeDefined();
    expect(await inFlight("http://x/one")).toBe("body");
    expect(await tracked).toBe("body");
    // Settled: nothing is in flight any more, so a caller can ask again.
    await Promise.resolve();
    expect(inFlight("http://x/one")).toBeUndefined();
  });

  it("marks a prefetch for the length of the loader's first turn only", () => {
    let marked = false;
    intent(() => {
      marked = prefetchingNow();
      return Promise.resolve(undefined);
    });
    expect(marked).toBe(true);
    // A real read after it is not a prefetch.
    expect(prefetchingNow()).toBe(false);
  });

  it("swallows a prefetch that fails, and still stops marking", async () => {
    intent(() => Promise.reject(new Error("nobody is listening")));
    expect(prefetchingNow()).toBe(false);
    // ...including one that throws before it returns a promise.
    intent(() => {
      throw new Error("sync");
    });
    expect(prefetchingNow()).toBe(false);
    await Promise.resolve();
  });
});

describe("P5: targeted invalidation", () => {
  it("drops the named bodies and keeps the rest", () => {
    remember("http://x/lists", 1);
    remember("http://x/library", 2);
    remember("http://x/history/months", 3);
    invalidateWhere((key) => key.includes("/lists"));
    expect(isCached("http://x/lists")).toBe(false);
    expect(isCached("http://x/library")).toBe(true);
    expect(isCached("http://x/history/months")).toBe(true);
  });

  it("stamps an in-flight read of a named key: not joined, not remembered", async () => {
    let finish: (value: string) => void = () => undefined;
    const work = new Promise<string>((resolve) => {
      finish = resolve;
    });
    const tracked = track("http://x/lists/5", work);
    const since = epochNow();
    const stamp = stampNow("http://x/lists/5");

    invalidateWhere((key) => key.includes("/lists/5"));
    // A new read no longer joins the pre-write request.
    expect(inFlight("http://x/lists/5")).toBeUndefined();

    // The pre-write body arrives while the read is still on its way, and a body
    // remembered in the old generation is dropped...
    remember("http://x/lists/5", "pre-write", Date.now(), since, stamp);
    expect(isCached("http://x/lists/5")).toBe(false);
    finish("pre-write");
    await tracked;
    // ...and one remembered in the new generation is kept.
    remember(
      "http://x/lists/5",
      "post-write",
      Date.now(),
      epochNow(),
      stampNow("http://x/lists/5"),
    );
    expect(cached("http://x/lists/5")).toBe("post-write");
  });

  it("leaves an unrelated in-flight read joined and remembered", async () => {
    let finish: (value: string) => void = () => undefined;
    const work = new Promise<string>((resolve) => {
      finish = resolve;
    });
    const tracked = track("http://x/history/months", work);
    const since = epochNow();
    const stamp = stampNow("http://x/history/months");

    invalidateWhere((key) => key.includes("/lists"));
    expect(inFlight("http://x/history/months")).toBeDefined();

    finish("body");
    await tracked;
    remember("http://x/history/months", "body", Date.now(), since, stamp);
    expect(cached("http://x/history/months")).toBe("body");
  });

  it("keeps a stamp while any read of the key is still on its way", async () => {
    // R1 flies; a write stamps the key; R2 starts without joining R1 and settles
    // first. R1's older generation must still be refused when it lands, so the
    // stamp cannot be dropped when R2 settles.
    let finish1: (value: string) => void = () => undefined;
    let finish2: (value: string) => void = () => undefined;
    const work1 = new Promise<string>((resolve) => {
      finish1 = resolve;
    });
    const work2 = new Promise<string>((resolve) => {
      finish2 = resolve;
    });
    const tracked1 = track("http://x/lists/5", work1);
    const since1 = epochNow();
    const stamp1 = stampNow("http://x/lists/5");

    invalidateWhere((key) => key.includes("/lists/5"));
    const tracked2 = track("http://x/lists/5", work2);
    finish2("second");
    await tracked2;
    expect(stampSize()).toBe(1);

    // R1's pre-write body arrives now: its generation is stale, so it is dropped.
    remember("http://x/lists/5", "pre-write", Date.now(), since1, stamp1);
    expect(isCached("http://x/lists/5")).toBe(false);

    finish1("first");
    await tracked1;
    expect(stampSize()).toBe(0);
  });

  it("keeps the stamp map bounded by the store and the reads on their way", async () => {
    // A key with no body and no read on its way carries no stamp after a pass.
    invalidateWhere((key) => key.includes("/lists"));
    expect(stampSize()).toBe(0);

    // A key with a read on its way carries one exactly while the read flies.
    let finish: (value: string) => void = () => undefined;
    const work = new Promise<string>((resolve) => {
      finish = resolve;
    });
    const tracked = track("http://x/lists/5", work);
    invalidateWhere((key) => key.includes("/lists/5"));
    expect(stampSize()).toBe(1);

    // The read re-asks and remembers in the new generation before it settles:
    // the body keeps the stamp alive exactly as long as the body lives.
    remember(
      "http://x/lists/5",
      "post-write",
      Date.now(),
      epochNow(),
      stampNow("http://x/lists/5"),
    );
    finish("body");
    await tracked;
    expect(isCached("http://x/lists/5")).toBe(true);
    expect(stampSize()).toBe(1);
    forget("http://x/lists/5");
    expect(stampSize()).toBe(0);

    // A read that settles with nothing remembered takes its stamp with it.
    let finish2: (value: string) => void = () => undefined;
    const work2 = new Promise<string>((resolve) => {
      finish2 = resolve;
    });
    const tracked2 = track("http://x/lists/9", work2);
    invalidateWhere((key) => key.includes("/lists/9"));
    expect(stampSize()).toBe(1);
    finish2("stale");
    await tracked2;
    expect(stampSize()).toBe(0);

    // A full reset empties the map with the store.
    const work3 = new Promise<string>(() => undefined);
    void track("http://x/lists/7", work3);
    invalidateWhere((key) => key.includes("/lists/7"));
    expect(stampSize()).toBe(1);
    clear();
    expect(stampSize()).toBe(0);
  });
});
