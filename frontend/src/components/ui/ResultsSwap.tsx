import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";

import {
  SWAP_DIM_AFTER_MS,
  SWAP_FADE_MS,
  type SwapPhase,
  swapContainerClass,
} from "../../lib/swapping";

/**
 * D59: the box a grid of results lives in while it waits for the next set.
 *
 * `pending` is the request; `shown` says there is already content on screen, which is
 * the difference between a **swap** (dim what is there) and a **first load** (the page
 * draws its skeleton instead, outside this component).
 *
 * Nothing here decides what the page fetches or what it draws — the wrapper only says
 * *how* the previous results leave: after 150ms of waiting they dim to 60%, and when
 * the new ones land they brighten back over 150ms. A response inside 150ms never
 * dims at all, which is the case the local API is in almost all the time.
 *
 * The phase is on `data-swap-phase` as well as in the class list, because a class name
 * is a rendering detail and the assertion that matters ("the old grid stayed and
 * dimmed") should be readable without decoding Tailwind.
 */
export function ResultsSwap({
  pending,
  shown,
  children,
  className = "",
  surface = "results",
}: {
  pending: boolean;
  /** Is there content from a previous answer on screen right now? */
  shown: boolean;
  children: ReactNode;
  className?: string;
  /** A name for the region, so a page with two of them can be told apart. */
  surface?: string;
}) {
  const [phase, setPhase] = useState<SwapPhase>("idle");
  // The dim is only honest if something is under it: a region that never had content
  // is a first load, and the skeleton is that case.
  const hadContent = useRef(shown);
  if (shown) hadContent.current = true;

  useEffect(() => {
    if (!pending) return;
    if (!hadContent.current) return;
    const timer = setTimeout(() => setPhase("dim"), SWAP_DIM_AFTER_MS);
    return () => clearTimeout(timer);
  }, [pending]);

  useEffect(() => {
    if (pending) return;
    // Arrival. Only a request that was actually waited on crossfades: an answer that
    // landed inside the dim's own delay never changed anything on screen, so there is
    // nothing to brighten.
    setPhase((was) => (was === "dim" ? "arriving" : was));
  }, [pending]);

  useEffect(() => {
    if (phase !== "arriving") return;
    // One frame at 60% with the transition already on the element, then back to full:
    // that pair is what the browser turns into a 150ms fade.
    const frame = requestAnimationFrame(() => setPhase("idle"));
    return () => cancelAnimationFrame(frame);
  }, [phase]);

  return (
    <div
      data-component="ResultsSwap"
      data-swap-surface={surface}
      data-swap-phase={phase}
      className={`${swapContainerClass(phase)} ${className}`}
    >
      {children}
    </div>
  );
}

export { SWAP_DIM_AFTER_MS, SWAP_FADE_MS };
