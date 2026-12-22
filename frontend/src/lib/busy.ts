import { useCallback, useEffect, useRef, useState } from "react";

/** How long a control may be in flight before it admits it is waiting. */
export const PENDING_AFTER_MS = 300;

export type BusyState = {
  /** In flight right now. The control is `aria-busy` and ignores clicks. */
  busy: boolean;
  /** In flight for longer than `PENDING_AFTER_MS`: the moment a pending style may show. */
  pending: boolean;
  /** Runs the action once; a second call while busy resolves to `undefined`. */
  run: () => Promise<unknown>;
};

/**
 * D57: the busy contract for a control that writes.
 *
 * Three rules, and the third is the one that was wrong everywhere:
 *
 * 1. **`aria-busy`, not `disabled`.** A disabled button drops out of the tab order and
 *    takes the reader's focus with it, and a control that is busy for 80ms should not
 *    have moved at all. The control stays focusable and stays in the tab order; the
 *    click handler is what ignores the second press.
 * 2. **One request.** The `busy` flag is a ref, not the state, so a double click in the
 *    same tick — before React has re-rendered — still produces one request.
 * 3. **No styling for sub-second work.** `pending` only turns true after 300ms, so a
 *    local write that settles in 40ms never flickers a spinner or dims the label.
 *
 * The timer is cleared when the action settles and when the component unmounts, so a
 * page left mid-write leaves nothing to fire.
 */
export function useBusy(action: () => Promise<unknown>): BusyState {
  const inFlight = useRef(false);
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      if (timer.current) clearTimeout(timer.current);
      timer.current = null;
    };
  }, []);

  const run = useCallback(async () => {
    if (inFlight.current) return undefined;
    inFlight.current = true;
    setBusy(true);
    setPending(false);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      if (mounted.current) setPending(true);
    }, PENDING_AFTER_MS);
    try {
      return await action();
    } finally {
      inFlight.current = false;
      if (timer.current) clearTimeout(timer.current);
      timer.current = null;
      if (mounted.current) {
        setBusy(false);
        setPending(false);
      }
    }
  }, [action]);

  return { busy, pending, run };
}
