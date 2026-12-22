/**
 * R8 done-check, the service-worker half: `public/sw.js` itself, executed.
 *
 * The real file is read from disk and run in a `node:vm` sandbox whose global
 * is a mocked worker scope — `self.addEventListener` captures the handlers,
 * `self.registration.showNotification` and `self.clients.openWindow` record
 * what the worker would show and open. No browser, no network: the push event
 * and the notification click are dispatched by hand, exactly as the push
 * service and the phone would deliver them.
 *
 * The payload shape is R7's server payload: `{title, body, data}` with
 * `data.url` RELATIVE (`/#/volumes/<id>`), which the click handler must
 * resolve against the app origin before opening it. R10 adds the optional
 * `data.cover_url`: an absolute URL shown as the notification's large image,
 * passed through as `image` only when present.
 * R10b: the same cover URL also becomes the notification's `icon` (Android
 * Chrome's right-hand image), falling back to the app icon when absent.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { createContext, runInContext } from "node:vm";
import { describe, expect, it, vi } from "vitest";

const code = readFileSync(join(process.cwd(), "public", "sw.js"), "utf8");

const ORIGIN = "https://longbox.example";
const SCOPE = `${ORIGIN}/`;

type Listener = (event: {
  data?: { json: () => unknown };
  notification?: { data?: unknown; close: () => void };
  waitUntil: (promise: Promise<unknown>) => void;
}) => void;

/** Run the real sw.js against a fake worker scope and return the recordings. */
function loadWorker() {
  const listeners: Record<string, Listener> = {};
  const showNotification = vi.fn().mockResolvedValue(undefined);
  const openWindow = vi.fn().mockResolvedValue(null);
  const sandbox = {
    self: {
      addEventListener: (type: string, listener: Listener) => {
        listeners[type] = listener;
      },
      registration: { scope: SCOPE, showNotification },
      clients: { openWindow },
    },
    URL,
  };
  runInContext(code, createContext(sandbox));
  return { listeners, showNotification, openWindow };
}

/** A push event as the push service delivers it, with its waitUntil promises. */
function pushEvent(payload: unknown) {
  const waits: Promise<unknown>[] = [];
  const event = {
    data: {
      json: () => {
        if (payload instanceof Error) throw payload;
        return payload;
      },
    },
    waitUntil: (promise: Promise<unknown>) => {
      waits.push(promise);
    },
  };
  return { event, waits };
}

/** A notificationclick event as the phone delivers it. */
function clickEvent(data: unknown) {
  const waits: Promise<unknown>[] = [];
  const close = vi.fn();
  const event = {
    notification: { data, close },
    waitUntil: (promise: Promise<unknown>) => {
      waits.push(promise);
    },
  };
  return { event, waits, close };
}

describe("R8: the push service worker", () => {
  it("maps a push payload to showNotification with its title, body, data, the app icon or cover icon, and an optional cover image", async () => {
    const worker = loadWorker();
    const payload = {
      title: "Synthetic Volume #12 +1 more",
      body: "2 new issues available",
      data: {
        event_id: 7,
        kind: "new_issues",
        cv_volume_id: 42,
        volume_name: "Synthetic Volume",
        canonical_series_id: null,
        new_issues: [{ cv_issue_id: 1, issue_number: "12" }],
        url: "/#/volumes/42",
      },
    };
    const { event, waits } = pushEvent(payload);

    worker.listeners["push"](event);
    await Promise.all(waits);

    expect(worker.showNotification).toHaveBeenCalledTimes(1);
    expect(worker.showNotification).toHaveBeenCalledWith(payload.title, {
      body: payload.body,
      data: payload.data,
      icon: "/pwa-192.png",
    });

    const coverUrl =
      "https://api.example.test/covers?src=https%3A%2F%2Fcomicvine.gamespot.com%2Fa%2Fuploads%2Fscale_small%2Fx.jpg";
    const covered = {
      ...payload,
      data: { ...payload.data, cover_url: coverUrl },
    };
    const second = pushEvent(covered);

    worker.listeners["push"](second.event);
    await Promise.all(second.waits);

    expect(worker.showNotification).toHaveBeenCalledTimes(2);
    expect(worker.showNotification).toHaveBeenLastCalledWith(covered.title, {
      body: covered.body,
      data: covered.data,
      icon: coverUrl,
      image: coverUrl,
    });

    const emptyCover = {
      ...payload,
      data: { ...payload.data, cover_url: "" },
    };
    const third = pushEvent(emptyCover);

    worker.listeners["push"](third.event);
    await Promise.all(third.waits);

    expect(worker.showNotification).toHaveBeenCalledTimes(3);
    expect(worker.showNotification).toHaveBeenLastCalledWith(emptyCover.title, {
      body: emptyCover.body,
      data: emptyCover.data,
      icon: "/pwa-192.png",
    });
  });

  it("shows nothing, and does not break, for a push whose data is not JSON", () => {
    const worker = loadWorker();
    const { event, waits } = pushEvent(new Error("not json"));

    expect(() => worker.listeners["push"](event)).not.toThrow();
    expect(waits).toHaveLength(0);
    expect(worker.showNotification).not.toHaveBeenCalled();
  });

  it("listens to push and notificationclick only — no fetch handler, so it never intercepts a request", () => {
    const worker = loadWorker();
    expect(Object.keys(worker.listeners).sort()).toEqual([
      "notificationclick",
      "push",
    ]);
  });

  it("closes the notification and opens the app url, resolved against the app origin", async () => {
    const worker = loadWorker();
    const { event, waits, close } = clickEvent({
      event_id: 7,
      url: "/#/volumes/42",
    });

    worker.listeners["notificationclick"](event);
    await Promise.all(waits);

    expect(close).toHaveBeenCalledTimes(1);
    expect(worker.openWindow).toHaveBeenCalledTimes(1);
    expect(worker.openWindow).toHaveBeenCalledWith(`${ORIGIN}/#/volumes/42`);
  });

  it("opens the app root when the notification carries no url", async () => {
    const worker = loadWorker();
    const { event, waits, close } = clickEvent(null);

    worker.listeners["notificationclick"](event);
    await Promise.all(waits);

    expect(close).toHaveBeenCalledTimes(1);
    expect(worker.openWindow).toHaveBeenCalledWith(`${ORIGIN}/`);
  });

  it("passes an absolute url through untouched", async () => {
    const worker = loadWorker();
    const { event, waits } = clickEvent({ url: "https://elsewhere.example/x" });

    worker.listeners["notificationclick"](event);
    await Promise.all(waits);

    expect(worker.openWindow).toHaveBeenCalledWith("https://elsewhere.example/x");
  });
});
