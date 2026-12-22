import { useCallback, useEffect, useRef, useState } from "react";

import { durationMs } from "./motion";

/**
 * D58: what a control shows between the press and the server's answer.
 *
 * Two pieces, and they are separate because they answer different questions.
 *
 * **Optimism** (`useOptimisticReads`) is the mark already drawn: a read toggle flips
 * the card on the press, not when the request lands, because a check that waits for
 * a round trip reads as a control that did not notice. The caller renders
 * `shown(id, issue.read)`; `write` puts the guess in place, a failure takes it back
 * out (the card returns to exactly what it was), and a success keeps it until the
 * data the caller holds has caught up — see below.
 *
 * **D73: the guess outlives the settle, on purpose.** Dropping it when the PUT
 * resolved made the card render whatever body arrived next, and a fetch that started
 * *before* the write can arrive *after* it: the card then flipped back to the value
 * the press had already replaced, and stayed there until something else fetched —
 * which is the read → unread → read → unread the owner reported. So a guess records
 * when the server answered it (`answeredAt`; `null` while it is still in flight), and
 * the rule turns on that stamp: a guess not yet answered is simply authority, and an
 * answered one stays authority until a fetch that began in the world the write made
 * delivers the value it wrote (`read === guess.next`) — the only thing that clears it.
 * The read layer holds the other half: a body that crossed a write is re-asked, never
 * handed to a view (D73 in `api.ts`), so what reaches this hook after a write is a
 * post-write body.
 *
 * **The flash** (`useFailureFlash`) is the apology: the control that wrote takes a
 * rose border for one `slow` beat (300ms), the token the Motion rules name, and the
 * caller keeps its toast. It is keyed, because a page writes for many rows at once
 * and the row that failed is the row that has to say so.
 *
 * Neither hook shows a spinner or removes the control from the tab order: DESIGN.md's
 * Busy rule is `aria-busy` on a control that stays focusable, which `useBusy` already
 * implements. This module is only about state that floats between press and answer.
 */

/** Keys whose write failed recently, and the way to say one just did. */
export function useFailureFlash<K>(): {
  failed: ReadonlySet<K>;
  flash: (key: K) => void;
} {
  const [failed, setFailed] = useState<ReadonlySet<K>>(() => new Set<K>());
  const timers = useRef(new Map<K, ReturnType<typeof setTimeout>>());

  useEffect(() => {
    const pending = timers.current;
    return () => {
      for (const timer of pending.values()) clearTimeout(timer);
      pending.clear();
    };
  }, []);

  const flash = useCallback((key: K) => {
    const previous = timers.current.get(key);
    if (previous) clearTimeout(previous);
    setFailed((before) => new Set(before).add(key));
    // The border leaves on its own: a flash nobody clears is a permanent error state
    // on a page that has already moved on.
    timers.current.set(
      key,
      setTimeout(() => {
        timers.current.delete(key);
        setFailed((before) => {
          const next = new Set(before);
          next.delete(key);
          return next;
        });
      }, durationMs("slow")),
    );
  }, []);

  return { failed, flash };
}

/**
 * One key's write: what it said, and whether the server has answered it yet.
 *
 * `answeredAt` is milliseconds, `null` while the write is in flight.
 */
type Guess = {
  next: boolean;
  answeredAt: number | null;
};

/** Read marks drawn before the server answers, keyed by canonical issue id. */
export function useOptimisticReads(): {
  shown: (id: number | null, read: boolean) => boolean;
  write: (id: number | null, next: boolean, send: () => Promise<unknown>) => Promise<void>;
} {
  const [guesses, setGuesses] = useState<ReadonlyMap<number, Guess>>(
    () => new Map<number, Guess>(),
  );
  // The in-flight set is a ref, not the state: two clicks in the same tick both see
  // `guesses` before React re-renders, and DESIGN.md's Busy rule is one request per
  // press — the second one is what has to be dropped, not the control disabled.
  const inFlight = useRef(new Set<number>());
  // Keys whose write the data has caught up with. A ref, not state, because it is
  // cleared by the effect that follows the paint `shown` noticed it in.
  const caughtUp = useRef(new Set<number>());

  const shown = useCallback(
    (id: number | null, read: boolean) => {
      const guess = id === null ? undefined : guesses.get(id);
      if (!guess) return read;
      // D73: answered, and the data now says what the write said — a fetch that began
      // after the answer has applied. The guess has nothing left to add, so it is
      // retired after this paint rather than during it.
      if (guess.answeredAt !== null && read === guess.next) {
        caughtUp.current.add(id as number);
        return read;
      }
      return guess.next;
    },
    [guesses],
  );

  useEffect(() => {
    if (caughtUp.current.size === 0) return;
    const settled = [...caughtUp.current];
    caughtUp.current.clear();
    setGuesses((before) => {
      const after = new Map(before);
      for (const id of settled) {
        // Only an answered guess is retired: dropping a pending one here would take
        // the guess away from a write that has not been confirmed yet.
        if (after.get(id)?.answeredAt === null) continue;
        after.delete(id);
      }
      return after.size === before.size ? before : after;
    });
  });

  const write = useCallback(
    async (id: number | null, next: boolean, send: () => Promise<unknown>) => {
      if (id === null || inFlight.current.has(id)) return;
      inFlight.current.add(id);
      setGuesses((before) =>
        new Map(before).set(id, { next, answeredAt: null }),
      );
      try {
        await send();
        // D73: the answer does not clear the guess; it clocks it. A press that landed
        // while this one was in flight owns the key now, so only its own guess moves.
        setGuesses((before) => {
          const guess = before.get(id);
          if (!guess || guess.next !== next || guess.answeredAt !== null) return before;
          const after = new Map(before);
          after.set(id, { ...guess, answeredAt: Date.now() });
          return after;
        });
      } catch (reason) {
        // A failure is the one case the guess leaves on the answer: the card goes back
        // to what it showed before the press, and the caller flashes and says why.
        setGuesses((before) => {
          const after = new Map(before);
          after.delete(id);
          return after;
        });
        throw reason;
      } finally {
        inFlight.current.delete(id);
      }
    },
    [],
  );

  return { shown, write };
}
