/**
 * R8 done-check, the page half: the Notifications page's push toggle.
 *
 * The real `LibraryPage` at `#/notifications` against the real uvicorn the
 * Python half spawns (the gate is on, the session token rides along), with
 * ONLY the browser push APIs mocked — `navigator.serviceWorker`,
 * `pushManager`, `Notification` — because jsdom has none of them. Every API
 * call is real: the VAPID key comes from the server's own endpoint, the
 * subscribe POST stores a row in the test copy, and the unsubscribe POST
 * deletes it; the spec proves both through the public API.
 *
 * Covered: the toggle's render and placement (page-header actions, secondary
 * button off / accent-tint on, Ionic bell, aria-pressed), the subscribe flow
 * (permission -> key fetch -> pushManager.subscribe with the served key as
 * bytes -> POST with the exact toJSON shape), the unsubscribe flow, the
 * permission-denied, no-service-worker and unconfigured-server states, and
 * the same-tick double-press guard (one POST, aria-busy, never disabled).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render } from "@testing-library/react";

import {
  fetchLibrary,
  setApiBaseUrl,
  setSessionToken,
  subscribePush,
  unsubscribePush,
} from "./api";
import { LibraryPage } from "./LibraryPage";
import {
  at,
  recordFetch,
  recorded,
  requireEnv,
  stopRecording,
  wait,
} from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;

/** The synthetic subscription this spec's mocked browser hands to the API. */
const ENDPOINT = "https://push.example.test/sub/r8-phone";
const P256DH = "BP-r8-phone-p256dh";
const AUTH = "r8-phone-auth";

const originalFetch = globalThis.fetch.bind(globalThis);

/**
 * Independent base64url encoder: re-encodes the bytes `subscribe` received so
 * the spec compares them against the served key without reusing the app's own
 * decoder (which would make the check tautological).
 */
function toBase64Url(bytes: Uint8Array): string {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

type PushMocks = ReturnType<typeof installPushMocks>;

/** Install the mocked browser push surface; every test names its own state. */
function installPushMocks({
  permission = "granted",
  serviceWorker = true,
  hasRegistration = true,
  subscribed = false,
}: {
  permission?: string;
  serviceWorker?: boolean;
  hasRegistration?: boolean;
  subscribed?: boolean;
} = {}) {
  const requestPermission = vi.fn().mockResolvedValue(permission);
  vi.stubGlobal("Notification", { requestPermission, permission });

  const unsubscribe = vi.fn().mockResolvedValue(true);
  const subscription = {
    endpoint: ENDPOINT,
    toJSON: () => ({
      endpoint: ENDPOINT,
      expirationTime: null,
      keys: { p256dh: P256DH, auth: AUTH },
    }),
    unsubscribe,
  };
  const subscribe = vi.fn().mockResolvedValue(subscription);
  const getSubscription = vi
    .fn()
    .mockResolvedValue(subscribed ? subscription : null);
  const registration = { pushManager: { subscribe, getSubscription } };
  const getRegistration = vi
    .fn()
    .mockResolvedValue(hasRegistration ? registration : undefined);

  if (serviceWorker) {
    Object.defineProperty(navigator, "serviceWorker", {
      configurable: true,
      value: { getRegistration, ready: Promise.resolve(registration) },
    });
  }
  return {
    requestPermission,
    getRegistration,
    getSubscription,
    subscribe,
    unsubscribe,
    subscription,
    registration,
  };
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  recordFetch();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  stopRecording();
  delete (navigator as { serviceWorker?: unknown }).serviceWorker;
  setSessionToken("");
});

/** Mount the real page at #/notifications and find the toggle. */
async function renderNotificationsPage() {
  at("#/notifications");
  const view = render(<LibraryPage data={await fetchLibrary()} />);
  const toggle = await wait(() => {
    const found = view.container.querySelector<HTMLButtonElement>(
      "[data-push-toggle]",
    );
    if (!found) throw new Error("the push toggle did not render");
    return found;
  }, 60_000);
  return { view, toggle };
}

/** The page's toast, once it shows a message containing `text`. */
async function waitForToast(
  view: { container: HTMLElement },
  kind: "success" | "error",
  text: string,
) {
  return wait(() => {
    const toast = view.container.querySelector<HTMLElement>(
      `[data-toast="${kind}"]`,
    );
    if (!toast) throw new Error(`no ${kind} toast yet`);
    expect(toast.textContent).toContain(text);
    return toast;
  }, 60_000);
}

describe("R8: the Notifications page push toggle", () => {
  it("renders Enable notifications in the page header's actions, off when this browser holds no subscription", async () => {
    const mocks = installPushMocks({ subscribed: false });
    const { view, toggle } = await renderNotificationsPage();

    // Mount detection reads the browser's own subscription state and settles off.
    await wait(() => expect(toggle.getAttribute("data-push-toggle")).toBe("off"));
    expect(mocks.getSubscription).toHaveBeenCalled();
    expect(toggle.textContent).toContain("Enable notifications");
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    expect(toggle.hasAttribute("disabled")).toBe(false);
    expect(toggle.getAttribute("aria-busy")).toBeNull();
    expect(toggle.querySelector("svg")).not.toBeNull();
    // The secondary button skin — not the on-state tint.
    expect(toggle.className).toContain("border-line");
    expect(toggle.className).toContain("bg-transparent");
    expect(toggle.className).toContain("text-body");
    expect(toggle.className).not.toContain("bg-accent/10");
    // Placement: the page header's actions slot (DESIGN.md, title block).
    const header = view.container.querySelector('[data-component="PageHeader"]');
    const actions = header?.querySelector("[data-page-actions]");
    expect(actions?.contains(toggle)).toBe(true);
    // Mount detection is a browser read, not a network read: no push call.
    expect(recorded.filter((call) => call.url.includes("/push/"))).toEqual([]);
  }, 120_000);

  it("subscribes on tap: permission, the key fetch, pushManager.subscribe with the served key, then the exact POST", async () => {
    const expectedKey = requireEnv(
      process.env.LONGBOX_TEST_VAPID_PUBLIC_KEY,
      "LONGBOX_TEST_VAPID_PUBLIC_KEY",
    );
    const mocks = installPushMocks({ subscribed: false });
    const { view, toggle } = await renderNotificationsPage();
    await wait(() => expect(toggle.getAttribute("data-push-toggle")).toBe("off"));

    await act(async () => {
      fireEvent.click(toggle);
    });

    await waitForToast(view, "success", "Notifications enabled");

    // The permission was asked, once.
    expect(mocks.requestPermission).toHaveBeenCalledTimes(1);
    // The key fetch came before the subscribe POST, both real and answered.
    const keyIndex = recorded.findIndex(
      (call) =>
        call.method === "GET" && call.url.endsWith("/push/vapid-public-key"),
    );
    const postIndex = recorded.findIndex(
      (call) =>
        call.method === "POST" && call.url.endsWith("/push/subscribe"),
    );
    expect(keyIndex).toBeGreaterThanOrEqual(0);
    expect(postIndex).toBeGreaterThan(keyIndex);
    expect(recorded[keyIndex].status).toBe(200);
    expect(recorded[postIndex].status).toBe(200);
    // The POST body is exactly the toJSON shape: endpoint + keys, nothing else.
    expect(JSON.parse(recorded[postIndex].body ?? "")).toEqual({
      endpoint: ENDPOINT,
      keys: { p256dh: P256DH, auth: AUTH },
    });
    // pushManager.subscribe took the served key as raw bytes.
    expect(mocks.subscribe).toHaveBeenCalledTimes(1);
    const options = mocks.subscribe.mock.calls[0][0] as {
      userVisibleOnly: boolean;
      applicationServerKey: Uint8Array;
    };
    expect(options.userVisibleOnly).toBe(true);
    const key = options.applicationServerKey;
    expect(key).toBeInstanceOf(Uint8Array);
    expect(key.length).toBe(65); // an uncompressed P-256 point
    expect(key[0]).toBe(4);
    expect(toBase64Url(key)).toBe(expectedKey);
    // The button flipped to its on state.
    await wait(() => expect(toggle.getAttribute("data-push-toggle")).toBe("on"));
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
    expect(toggle.textContent).toContain("Disable notifications");
    expect(toggle.className).toContain("bg-accent/10");
    expect(toggle.className).toContain("text-accent-soft");
    expect(toggle.className).toContain("border-accent/60");
    // The row really landed server-side: the public API can delete it, once.
    const removed = await unsubscribePush(ENDPOINT);
    expect(removed.unsubscribed).toBe(true);
    const again = await unsubscribePush(ENDPOINT);
    expect(again.unsubscribed).toBe(false);
  }, 180_000);

  it("unsubscribes on tap: getSubscription, unsubscribe, the POST — and the row is really gone", async () => {
    // A previous subscribe left the row server-side, as the phone would have.
    const stored = await subscribePush({
      endpoint: ENDPOINT,
      keys: { p256dh: P256DH, auth: AUTH },
    });
    expect(stored.endpoint).toBe(ENDPOINT);

    const mocks = installPushMocks({ subscribed: true });
    const { view, toggle } = await renderNotificationsPage();
    // Mount detection finds the existing subscription: the toggle starts on.
    await wait(() => expect(toggle.getAttribute("data-push-toggle")).toBe("on"), 60_000);
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
    expect(toggle.textContent).toContain("Disable notifications");

    await act(async () => {
      fireEvent.click(toggle);
    });

    await waitForToast(view, "success", "Notifications disabled");
    expect(mocks.unsubscribe).toHaveBeenCalledTimes(1);
    const post = recorded.find(
      (call) =>
        call.method === "POST" && call.url.endsWith("/push/unsubscribe"),
    );
    expect(post).toBeDefined();
    expect(post?.status).toBe(200);
    expect(JSON.parse(post?.body ?? "")).toEqual({ endpoint: ENDPOINT });
    // The button is off again.
    await wait(() => expect(toggle.getAttribute("data-push-toggle")).toBe("off"));
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    expect(toggle.textContent).toContain("Enable notifications");
    // And the server row is really gone: a second delete finds nothing.
    const again = await unsubscribePush(ENDPOINT);
    expect(again.unsubscribed).toBe(false);
  }, 180_000);

  it("toasts the refusal and subscribes nothing when permission is denied", async () => {
    const mocks = installPushMocks({ permission: "denied", subscribed: false });
    const { view, toggle } = await renderNotificationsPage();
    await wait(() => expect(toggle.getAttribute("data-push-toggle")).toBe("off"));

    await act(async () => {
      fireEvent.click(toggle);
    });

    await waitForToast(view, "error", "Notification permission was not granted");
    expect(mocks.requestPermission).toHaveBeenCalledTimes(1);
    expect(mocks.subscribe).not.toHaveBeenCalled();
    expect(recorded.filter((call) => call.url.includes("/push/"))).toEqual([]);
    expect(toggle.getAttribute("data-push-toggle")).toBe("off");
  }, 120_000);

  it("toasts the unsupported state when the browser has no service worker registration", async () => {
    const mocks = installPushMocks({ hasRegistration: false, subscribed: false });
    const { view, toggle } = await renderNotificationsPage();
    await wait(() => expect(toggle.getAttribute("data-push-toggle")).toBe("off"));

    await act(async () => {
      fireEvent.click(toggle);
    });

    await waitForToast(view, "error", "This browser cannot receive notifications");
    expect(mocks.subscribe).not.toHaveBeenCalled();
    expect(
      recorded.filter((call) => call.method === "POST"),
    ).toEqual([]);
    expect(toggle.getAttribute("data-push-toggle")).toBe("off");
  }, 120_000);

  it("toasts the unsupported state when the browser has no service worker at all", async () => {
    const mocks = installPushMocks({ serviceWorker: false, subscribed: false });
    const { view, toggle } = await renderNotificationsPage();
    await wait(() => expect(toggle.getAttribute("data-push-toggle")).toBe("off"));

    await act(async () => {
      fireEvent.click(toggle);
    });

    await waitForToast(view, "error", "This browser cannot receive notifications");
    expect(mocks.subscribe).not.toHaveBeenCalled();
    expect(toggle.getAttribute("data-push-toggle")).toBe("off");
  }, 120_000);

  it("toasts the server's own words when push is not configured", async () => {
    const mocks = installPushMocks({ subscribed: false });
    // R3's error-state pattern: stub one URL, pass every other call through.
    const recorder = globalThis.fetch;
    globalThis.fetch = (async (
      input: RequestInfo | URL,
      init?: RequestInit,
    ) => {
      if (String(input).endsWith("/push/vapid-public-key")) {
        return new Response(
          JSON.stringify({ detail: "push is not configured" }),
          {
            status: 503,
            headers: { "Content-Type": "application/json" },
          },
        );
      }
      return recorder(input, init);
    }) as typeof fetch;

    const { view, toggle } = await renderNotificationsPage();
    await wait(() => expect(toggle.getAttribute("data-push-toggle")).toBe("off"));

    await act(async () => {
      fireEvent.click(toggle);
    });

    await waitForToast(view, "error", "push is not configured");
    expect(mocks.subscribe).not.toHaveBeenCalled();
    expect(toggle.getAttribute("data-push-toggle")).toBe("off");
  }, 120_000);

  it("sends one subscribe for a same-tick double press and stays focusable while busy", async () => {
    const mocks = installPushMocks({ subscribed: false });
    const { view, toggle } = await renderNotificationsPage();
    await wait(() => expect(toggle.getAttribute("data-push-toggle")).toBe("off"));

    // Hold the key response so the busy state is observable mid-flight.
    let release = () => {};
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    const recorder = globalThis.fetch;
    globalThis.fetch = (async (
      input: RequestInfo | URL,
      init?: RequestInit,
    ) => {
      const response = await recorder(input, init);
      if (String(input).endsWith("/push/vapid-public-key")) await held;
      return response;
    }) as typeof fetch;

    await act(async () => {
      fireEvent.click(toggle);
      fireEvent.click(toggle);
      await Promise.resolve();
    });
    expect(toggle.getAttribute("aria-busy")).toBe("true");
    expect(toggle.hasAttribute("disabled")).toBe(false);
    release();

    await waitForToast(view, "success", "Notifications enabled");
    const posts = recorded.filter(
      (call) =>
        call.method === "POST" && call.url.endsWith("/push/subscribe"),
    );
    expect(posts).toHaveLength(1);
    expect(mocks.subscribe).toHaveBeenCalledTimes(1);
    // The row landed once; clean it up through the public API.
    const removed = await unsubscribePush(ENDPOINT);
    expect(removed.unsubscribed).toBe(true);
  }, 180_000);
});
