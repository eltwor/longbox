import { useEffect, useState } from "react";

import { motionEnter } from "./components/ui/kit";
import { durationMs, useReducedMotion } from "./lib/motion";
import { useLastDefined, usePresence, type Presence } from "./lib/presence";

export type ToastState = { kind: "success" | "error"; message: string };

export function useToast() {
  const [toast, setToast] = useState<ToastState | null>(null);

  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(null), 2000);
    return () => clearTimeout(timer);
  }, [toast]);

  return {
    toast,
    show: (kind: ToastState["kind"], message: string) =>
      setToast({ kind, message }),
  };
}

/**
 * DESIGN.md Motion, Toast row: 8px up plus a fade in, a fade out.
 *
 * The 8px is `translate-y-2`, and the box keeps its fixed slot for the whole exit, so
 * a toast leaving never nudges the one after it — there is one slot, not a stack of
 * boxes that reflow.
 */
export function toastMotion(presence: Presence, reduced: boolean): string {
  if (presence.leaving) return "pointer-events-none opacity-0 transition-opacity duration-fast ease-in";
  if (reduced) {
    return `transition-opacity duration-base ease-out ${presence.entered ? "opacity-100" : "opacity-0"}`;
  }
  // D106: opacity at `fast`, `translate` at `move`, one shorthand. The lift is
  // DESIGN.md's Toast row — 28px, which reads as a rise rather than as a fade with a
  // wobble in it.
  return `${motionEnter} ${
    presence.entered ? "translate-y-0 opacity-100" : "translate-y-7 opacity-0"
  }`;
}

export function Toast({ toast }: { toast: ToastState | null }) {
  // D60: the message outlives the state by one exit, or the box would empty as it leaves.
  const shown = useLastDefined(toast);
  const reduced = useReducedMotion();
  const presence = usePresence(toast !== null, durationMs("fast"));

  if (!shown || !presence.mounted) return null;
  return (
    <div
      role={shown.kind === "error" ? "alert" : "status"}
      aria-live={shown.kind === "error" ? "assertive" : "polite"}
      data-toast={shown.kind}
      data-state={presence.phase}
      data-motion={reduced ? "instant" : "animate"}
      onTransitionEnd={presence.onTransitionEnd}
      className={`fixed bottom-[calc(var(--nav-clearance)+1.5rem)] right-6 max-w-[calc(100vw-3rem)] z-50 rounded-lg bg-raised px-4 py-2 text-sm shadow-lg ${
        shown.kind === "error" ? "text-rose-400" : "text-accent-soft"
      } ${toastMotion(presence, reduced)}`}
    >
      {shown.message}
    </div>
  );
}
