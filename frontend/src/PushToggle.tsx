import { useEffect, useRef, useState } from "react";
import { IoNotifications, IoNotificationsOutline } from "react-icons/io5";

import { buttonSecondary } from "./components/ui/kit";
import {
  detectPushSubscription,
  disablePushNotifications,
  enablePushNotifications,
} from "./lib/push";

/**
 * R8: the "Enable notifications" toggle, on the Notifications page.
 *
 * Built only from DESIGN.md's existing shapes: the secondary button for the
 * off state, the house toggle's active colours (the Chips active fill
 * `bg-accent/10 text-accent-soft` on an accent border, the same on-state
 * FavouriteToggle and OwnedToggle wear) for the on state, an Ionic bell
 * outline/filled glyph, and the page's own toast for every outcome. The state
 * is carried four ways — the label, the skin, the glyph and `aria-pressed` —
 * so subscribed vs not is never ambiguous.
 *
 * The busy contract is DESIGN.md's: `aria-busy`, never `disabled`, and a ref
 * guard that ignores a second press in the same tick.
 *
 * R8b: the visual state flips synchronously on tap, before anything is
 * awaited, so the press registers immediately even on a slow connection; the
 * flow then reconciles — success keeps the flip, an error reverts it. The
 * mount detection never paints over a state a tap has settled.
 */

/**
 * The on-state skin: the secondary button's own size and shape with the house
 * toggle's active colours. Every value is quoted from DESIGN.md (Buttons,
 * Chips active) — nothing is re-derived here.
 */
const buttonSecondaryOn =
  "rounded-md border border-accent/60 bg-accent/10 px-3 py-1.5 text-sm text-accent-soft transition-colors hover:border-accent disabled:opacity-40";

export function PushToggle({
  show,
}: {
  /** The page's own toast — one toast slot per page, as every view keeps. */
  show: (kind: "success" | "error", message: string) => void;
}) {
  const [subscribed, setSubscribed] = useState(false);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  /** Set once a tap has happened: a late mount detection must not paint over it. */
  const tapped = useRef(false);

  useEffect(() => {
    let cancelled = false;
    void detectPushSubscription().then((found) => {
      // R8b: this read predates any tap's flow. Once a tap has happened the
      // toggle's state belongs to the tap's reconciliation, so a late
      // detection answer must not paint over it.
      if (!cancelled && !tapped.current) setSubscribed(found);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  async function tap() {
    if (inFlight.current) return;
    inFlight.current = true;
    tapped.current = true;
    const previous = subscribed;
    // R8b: flip the visual state synchronously, before anything is awaited.
    setSubscribed(!previous);
    setBusy(true);
    try {
      const result = previous
        ? await disablePushNotifications()
        : await enablePushNotifications();
      switch (result.kind) {
        case "subscribed":
          setSubscribed(true);
          show("success", "Notifications enabled");
          break;
        case "unsubscribed":
          setSubscribed(false);
          show("success", "Notifications disabled");
          break;
        case "already-unsubscribed":
          setSubscribed(false);
          show("success", "Notifications are already off");
          break;
        case "error":
          // The flow did not happen: revert the optimistic flip.
          setSubscribed(previous);
          show("error", result.message);
          break;
      }
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  return (
    <button
      type="button"
      data-push-toggle={subscribed ? "on" : "off"}
      aria-pressed={subscribed}
      aria-busy={busy || undefined}
      onClick={() => void tap()}
      className={subscribed ? buttonSecondaryOn : buttonSecondary}
    >
      {subscribed ? (
        <IoNotifications aria-hidden="true" className="h-4 w-4" />
      ) : (
        <IoNotificationsOutline aria-hidden="true" className="h-4 w-4" />
      )}
      {subscribed ? "Disable notifications" : "Enable notifications"}
    </button>
  );
}
