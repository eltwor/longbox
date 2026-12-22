// R8: Web Push, phone side — the browser half of the subscription.
//
// The service worker itself is `public/sw.js` (registered from `main.tsx`);
// this module holds the page-side helpers: registering it, reading the VAPID
// key into the bytes `pushManager.subscribe` wants, and the two tap flows the
// Notifications page's toggle runs. The API calls go through `api/push.ts`, so
// the session cookie rides along like every other request.

import {
  fetchVapidPublicKey,
  subscribePush,
  unsubscribePush,
} from "../api";
import { errorMessage } from "./errors";

/** What a tap on the toggle can end in, as plain words for the page's toast. */
export type PushTapResult =
  | { kind: "subscribed" }
  | { kind: "unsubscribed" }
  | { kind: "already-unsubscribed" }
  | { kind: "error"; message: string };

/** The words for a browser that cannot do push at all. */
const UNSUPPORTED = "This browser cannot receive notifications";

/**
 * Register the service worker. Run always, not only in production builds:
 * `sw.js` declares no `fetch` handler, so it cannot cache or serve a stale
 * asset in dev — the classic service-worker dev hazard cannot occur — and one
 * code path means the dev server, the preview and the phone all exercise the
 * registration the claim depends on. A browser that refuses the registration
 * simply never gets push; the toggle reports the unsupported state on tap.
 */
export function registerPushServiceWorker(): void {
  if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) {
    return;
  }
  void navigator.serviceWorker.register("/sw.js").catch(() => undefined);
}

/**
 * The active registration, or null when this browser has no service worker.
 *
 * `getRegistration()` answers now (undefined when none exists, which is the
 * unsupported state the toggle must be able to see); `ready` then waits for
 * the worker to activate, so a first-visit tap cannot race the install.
 */
export async function getPushRegistration(): Promise<ServiceWorkerRegistration | null> {
  if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) {
    return null;
  }
  const registration = await navigator.serviceWorker.getRegistration();
  if (!registration) return null;
  return navigator.serviceWorker.ready;
}

/**
 * The VAPID public key as the bytes `pushManager.subscribe` takes.
 *
 * The key travels base64url-encoded without padding; the Web Push API wants
 * the raw unsigned bytes of the uncompressed P-256 point.
 */
export function urlBase64ToUint8Array(
  base64String: string,
): Uint8Array<ArrayBuffer> {
  const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(base64);
  const output = new Uint8Array(new ArrayBuffer(raw.length));
  for (let index = 0; index < raw.length; index += 1) {
    output[index] = raw.charCodeAt(index);
  }
  return output;
}

/** Is this browser already subscribed? The toggle's on/off state on mount. */
export async function detectPushSubscription(): Promise<boolean> {
  try {
    const registration = await getPushRegistration();
    if (!registration || !registration.pushManager) return false;
    const subscription = await registration.pushManager.getSubscription();
    return subscription !== null;
  } catch {
    return false;
  }
}

/**
 * The Enable tap: permission -> VAPID key -> subscribe -> store the row.
 *
 * Every refusal ends in a result the page toasts, never a thrown error: the
 * permission denied, the browser with no service worker, the unconfigured
 * server (the API's own 503 words), and a subscribe the browser itself
 * refuses.
 */
export async function enablePushNotifications(): Promise<PushTapResult> {
  if (typeof Notification === "undefined") {
    return { kind: "error", message: UNSUPPORTED };
  }
  const permission = await Notification.requestPermission();
  if (permission !== "granted") {
    return { kind: "error", message: "Notification permission was not granted" };
  }
  const registration = await getPushRegistration();
  if (!registration || !registration.pushManager) {
    return { kind: "error", message: UNSUPPORTED };
  }
  let publicKey: string;
  try {
    const key = await fetchVapidPublicKey();
    publicKey = key.public_key;
  } catch (reason: unknown) {
    return { kind: "error", message: errorMessage(reason) };
  }
  let subscription: PushSubscription;
  try {
    subscription = await registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: urlBase64ToUint8Array(publicKey),
    });
  } catch {
    return { kind: "error", message: "The browser could not create the subscription" };
  }
  const json = subscription.toJSON();
  const p256dh = json.keys?.p256dh;
  const auth = json.keys?.auth;
  if (!json.endpoint || !p256dh || !auth) {
    return { kind: "error", message: "The browser returned an incomplete subscription" };
  }
  try {
    await subscribePush({ endpoint: json.endpoint, keys: { p256dh, auth } });
  } catch (reason: unknown) {
    return { kind: "error", message: errorMessage(reason) };
  }
  return { kind: "subscribed" };
}

/**
 * The Disable tap: read the subscription -> remove it in the browser ->
 * delete the row. Idempotent like the API: no subscription means the state
 * the owner asked for already holds.
 */
export async function disablePushNotifications(): Promise<PushTapResult> {
  const registration = await getPushRegistration();
  if (!registration || !registration.pushManager) {
    return { kind: "error", message: UNSUPPORTED };
  }
  const subscription = await registration.pushManager.getSubscription();
  if (!subscription) {
    return { kind: "already-unsubscribed" };
  }
  let removed = false;
  try {
    removed = await subscription.unsubscribe();
  } catch {
    removed = false;
  }
  if (!removed) {
    return { kind: "error", message: "The browser could not remove the subscription" };
  }
  try {
    await unsubscribePush(subscription.endpoint);
  } catch (reason: unknown) {
    return { kind: "error", message: errorMessage(reason) };
  }
  return { kind: "unsubscribed" };
}
