// R8: Web Push, phone side — the subscription endpoints R7 serves.
//
// The phone's browser holds the push subscription; these calls hand it to the
// API (which stores one row per endpoint) and take the VAPID public key the
// browser needs to create one. All three sit behind the same session gate as
// every other route, so the shared client's credentials ride along.

import { request } from "./client";

/** `GET /push/vapid-public-key` — the key `pushManager.subscribe` needs. */
export type VapidPublicKey = {
  public_key: string;
};

/**
 * The body of `POST /push/subscribe`: exactly the shape
 * `PushSubscription.toJSON()` carries, minus its `expirationTime` — the API's
 * `SubscriptionWrite` takes `endpoint` and `keys` and nothing else.
 */
export type PushSubscriptionWrite = {
  endpoint: string;
  keys: {
    p256dh: string;
    auth: string;
  };
};

/** The stored row `POST /push/subscribe` answers with. */
export type StoredPushSubscription = {
  id: number;
  endpoint: string;
  p256dh: string;
  auth: string;
  created_at: string;
};

/** `POST /push/unsubscribe` — idempotent: false when the row was already gone. */
export type UnsubscribeResult = {
  unsubscribed: boolean;
};

/** The VAPID public key, as the server configures it (503 when unconfigured). */
export function fetchVapidPublicKey(): Promise<VapidPublicKey> {
  return request<VapidPublicKey>("/push/vapid-public-key");
}

/** Store this browser's push subscription; a re-subscribe updates its keys. */
export function subscribePush(
  body: PushSubscriptionWrite,
): Promise<StoredPushSubscription> {
  return request<StoredPushSubscription>("/push/subscribe", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/** Delete exactly this endpoint's row. */
export function unsubscribePush(endpoint: string): Promise<UnsubscribeResult> {
  return request<UnsubscribeResult>("/push/unsubscribe", {
    method: "POST",
    body: JSON.stringify({ endpoint }),
  });
}
