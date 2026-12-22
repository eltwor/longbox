/**
 * R8b done-check: the push toggle flips instantly (optimistic UI).
 *
 * Owner request, verbatim: "the button should turn on immediately after
 * clicking and not wait for response from database, bc i flicked it a few
 * times thinking it didnt register."
 *
 * The R8 spec (push_toggle.test.tsx) pins the flows end to end; this focused
 * spec pins the TIMING with controlled (deferred) promises, so every flip
 * assertion is made while the flow is still parked mid-flight:
 *
 * - the state flips synchronously on tap, before the permission prompt, the
 *   subscribe or the POST answer — in both directions (Enable and Disable);
 * - success keeps the flipped state and shows the success toast;
 * - a failure (permission denied, the subscribe POST rejecting, the browser
 *   refusing to unsubscribe) reverts to the previous state with the error
 *   toast;
 * - a second tap while a flow is in flight starts no second flow and does not
 *   flip the state back;
 * - the mount detection, when it answers late, does not paint over the state
 *   a tap settled.
 *
 * Same harness as the R8 spec: the real `LibraryPage` at `#/notifications`
 * against the real uvicorn the python half spawns (gate on, session token
 * rides along), with ONLY the browser push APIs mocked —
 * `navigator.serviceWorker`, `pushManager`, `Notification` — because jsdom
 * has none of them. Every API call is real. This spec lives in its own file
 * so the R8 spec, and the pytest wrapper that pins its test count, stay
 * untouched.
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
const ENDPOINT = "https://push.example.test/sub/r8b-optimistic";
const P256DH = "BP-r8b-optimistic-p256dh";
const AUTH = "r8b-optimistic-auth";

/**
 * A promise this test settles by hand, so a flow can be parked mid-flight and
 * the assertions about the flip run while nothing has answered yet.
 */
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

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

describe("R8b: the push toggle flips instantly (optimistic UI)", () => {
  it("flips on in the same tick as the tap — before the permission prompt answers — and keeps the state when the flow succeeds", async () => {
    const mocks = installPushMocks({ subscribed: false });
    const permission = deferred<string>();
    mocks.requestPermission.mockImplementation(() => permission.promise);
    const { view, toggle } = await renderNotificationsPage();
    await wait(() => expect(toggle.getAttribute("data-push-toggle")).toBe("off"));

    // The tap. The flow parks at the permission prompt — no mocked promise has
    // resolved — and the button must already read as on.
    await act(async () => {
      fireEvent.click(toggle);
    });
    expect(mocks.requestPermission).toHaveBeenCalledTimes(1);
    expect(toggle.getAttribute("data-push-toggle")).toBe("on");
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
    expect(toggle.textContent).toContain("Disable notifications");
    expect(toggle.className).toContain("bg-accent/10");
    expect(toggle.getAttribute("aria-busy")).toBe("true");
    expect(toggle.hasAttribute("disabled")).toBe(false);

    // Grant the permission and let the real flow finish (key fetch, subscribe,
    // POST). Success keeps the flipped state and toasts.
    await act(async () => {
      permission.resolve("granted");
    });
    await waitForToast(view, "success", "Notifications enabled");
    expect(toggle.getAttribute("data-push-toggle")).toBe("on");
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
    expect(toggle.getAttribute("aria-busy")).toBeNull();
    // The row really landed server-side; remove it through the public API.
    const removed = await unsubscribePush(ENDPOINT);
    expect(removed.unsubscribed).toBe(true);
  }, 180_000);

  it("reverts the flip and toasts the error when the permission prompt refuses", async () => {
    const mocks = installPushMocks({ subscribed: false });
    const permission = deferred<string>();
    mocks.requestPermission.mockImplementation(() => permission.promise);
    const { view, toggle } = await renderNotificationsPage();
    await wait(() => expect(toggle.getAttribute("data-push-toggle")).toBe("off"));

    await act(async () => {
      fireEvent.click(toggle);
    });
    // Flipped on while the prompt is still open.
    expect(toggle.getAttribute("data-push-toggle")).toBe("on");

    await act(async () => {
      permission.resolve("denied");
    });
    await waitForToast(view, "error", "Notification permission was not granted");
    // The revert: the previous off state, busy cleared, nothing subscribed.
    await wait(() => expect(toggle.getAttribute("data-push-toggle")).toBe("off"));
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    expect(toggle.textContent).toContain("Enable notifications");
    expect(toggle.getAttribute("aria-busy")).toBeNull();
    expect(mocks.subscribe).not.toHaveBeenCalled();
    expect(recorded.filter((call) => call.url.includes("/push/"))).toEqual([]);
  }, 120_000);

  it("reverts the flip when the subscribe POST fails, late in the flow", async () => {
    const mocks = installPushMocks({ subscribed: false });
    const { view, toggle } = await renderNotificationsPage();
    await wait(() => expect(toggle.getAttribute("data-push-toggle")).toBe("off"));

    // The subscribe POST is held, then answered with the server's own words.
    const held = deferred<void>();
    let postSeen = false;
    const recorder = globalThis.fetch;
    globalThis.fetch = (async (
      input: RequestInfo | URL,
      init?: RequestInit,
    ) => {
      if (String(input).endsWith("/push/subscribe")) {
        postSeen = true;
        await held.promise;
        return new Response(
          JSON.stringify({ detail: "the subscription could not be stored" }),
          {
            status: 500,
            headers: { "Content-Type": "application/json" },
          },
        );
      }
      return recorder(input, init);
    }) as typeof fetch;

    await act(async () => {
      fireEvent.click(toggle);
    });
    // The flip is immediate, while the flow is still running.
    expect(toggle.getAttribute("data-push-toggle")).toBe("on");

    // Park until the POST is genuinely in flight: permission, the key fetch
    // and pushManager.subscribe have all completed by now.
    await wait(() => expect(postSeen).toBe(true));
    expect(mocks.subscribe).toHaveBeenCalledTimes(1);
    expect(toggle.getAttribute("data-push-toggle")).toBe("on");
    expect(toggle.getAttribute("aria-busy")).toBe("true");

    // The failure arrives: the state reverts and the server's words toast.
    await act(async () => {
      held.resolve();
    });
    await waitForToast(view, "error", "the subscription could not be stored");
    await wait(() => expect(toggle.getAttribute("data-push-toggle")).toBe("off"));
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    expect(toggle.getAttribute("aria-busy")).toBeNull();
  }, 120_000);

  it("ignores a second tap while the first flow is still in flight", async () => {
    const mocks = installPushMocks({ subscribed: false });
    const permission = deferred<string>();
    mocks.requestPermission.mockImplementation(() => permission.promise);
    const { view, toggle } = await renderNotificationsPage();
    await wait(() => expect(toggle.getAttribute("data-push-toggle")).toBe("off"));

    await act(async () => {
      fireEvent.click(toggle);
    });
    expect(toggle.getAttribute("data-push-toggle")).toBe("on");

    // A second tap while the first flow is parked at the permission prompt:
    // no second flow starts, and the state does not flip back.
    await act(async () => {
      fireEvent.click(toggle);
    });
    expect(mocks.requestPermission).toHaveBeenCalledTimes(1);
    expect(toggle.getAttribute("data-push-toggle")).toBe("on");
    expect(toggle.getAttribute("aria-busy")).toBe("true");

    // The first flow still completes exactly once.
    await act(async () => {
      permission.resolve("granted");
    });
    await waitForToast(view, "success", "Notifications enabled");
    expect(mocks.subscribe).toHaveBeenCalledTimes(1);
    const posts = recorded.filter(
      (call) =>
        call.method === "POST" && call.url.endsWith("/push/subscribe"),
    );
    expect(posts).toHaveLength(1);
    const removed = await unsubscribePush(ENDPOINT);
    expect(removed.unsubscribed).toBe(true);
  }, 180_000);

  it("keeps the tap's settled state when the mount detection answers late", async () => {
    const mocks = installPushMocks({ subscribed: false });
    // Park the mount detection inside the browser read, so it answers only
    // when this test releases it — after the tap's flow has completed.
    const detection = deferred<null>();
    mocks.getSubscription.mockImplementation(() => detection.promise);
    const { view, toggle } = await renderNotificationsPage();

    await act(async () => {
      fireEvent.click(toggle);
    });
    await waitForToast(view, "success", "Notifications enabled");
    expect(toggle.getAttribute("data-push-toggle")).toBe("on");

    // The late detection reads "no subscription" — it asked before the flow
    // subscribed — and must not paint over the state the tap settled.
    await act(async () => {
      detection.resolve(null);
      // Let the whole detection chain (getSubscription -> detect -> the
      // effect's then) settle before the assertion.
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(toggle.getAttribute("data-push-toggle")).toBe("on");
    expect(toggle.getAttribute("aria-pressed")).toBe("true");

    const removed = await unsubscribePush(ENDPOINT);
    expect(removed.unsubscribed).toBe(true);
  }, 180_000);

  it("flips off in the same tick on a Disable tap and keeps the off state when the flow succeeds", async () => {
    // A previous subscribe left the row server-side, as the phone would have.
    const stored = await subscribePush({
      endpoint: ENDPOINT,
      keys: { p256dh: P256DH, auth: AUTH },
    });
    expect(stored.endpoint).toBe(ENDPOINT);

    const mocks = installPushMocks({ subscribed: true });
    // Hold the unsubscribe POST so the flow parks mid-flight.
    const held = deferred<void>();
    let postSeen = false;
    const recorder = globalThis.fetch;
    globalThis.fetch = (async (
      input: RequestInfo | URL,
      init?: RequestInit,
    ) => {
      if (String(input).endsWith("/push/unsubscribe")) {
        postSeen = true;
        await held.promise;
      }
      return recorder(input, init);
    }) as typeof fetch;

    const { view, toggle } = await renderNotificationsPage();
    // Mount detection finds the existing subscription: the toggle starts on.
    await wait(() => expect(toggle.getAttribute("data-push-toggle")).toBe("on"), 60_000);

    await act(async () => {
      fireEvent.click(toggle);
    });
    // Flipped off immediately, while the flow is still running.
    expect(toggle.getAttribute("data-push-toggle")).toBe("off");
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    expect(toggle.textContent).toContain("Enable notifications");
    expect(toggle.getAttribute("aria-busy")).toBe("true");

    await wait(() => expect(postSeen).toBe(true));
    expect(mocks.unsubscribe).toHaveBeenCalledTimes(1);
    expect(toggle.getAttribute("data-push-toggle")).toBe("off");

    // The POST completes against the real server: success keeps the off state.
    await act(async () => {
      held.resolve();
    });
    await waitForToast(view, "success", "Notifications disabled");
    expect(toggle.getAttribute("data-push-toggle")).toBe("off");
    expect(toggle.getAttribute("aria-busy")).toBeNull();
    // The row is really gone: a second delete finds nothing.
    const again = await unsubscribePush(ENDPOINT);
    expect(again.unsubscribed).toBe(false);
  }, 180_000);

  it("reverts to on when the browser refuses to unsubscribe", async () => {
    const mocks = installPushMocks({ subscribed: true });
    const removal = deferred<boolean>();
    mocks.unsubscribe.mockImplementation(() => removal.promise);
    const { view, toggle } = await renderNotificationsPage();
    await wait(() => expect(toggle.getAttribute("data-push-toggle")).toBe("on"), 60_000);

    await act(async () => {
      fireEvent.click(toggle);
    });
    // Flipped off optimistically while the browser removal is still pending.
    expect(toggle.getAttribute("data-push-toggle")).toBe("off");

    // The browser refuses: the flow errors and the state reverts to on.
    await act(async () => {
      removal.resolve(false);
    });
    await waitForToast(
      view,
      "error",
      "The browser could not remove the subscription",
    );
    await wait(() => expect(toggle.getAttribute("data-push-toggle")).toBe("on"));
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
    expect(toggle.textContent).toContain("Disable notifications");
    expect(toggle.getAttribute("aria-busy")).toBeNull();
    // No POST ever left: the removal failed before it.
    expect(recorded.filter((call) => call.method === "POST")).toEqual([]);
  }, 120_000);
});
