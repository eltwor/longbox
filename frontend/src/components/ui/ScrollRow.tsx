import { useEffect, useRef, useState, type ReactNode } from "react";

import { IoChevronBackOutline, IoChevronForwardOutline } from "react-icons/io5";
import { prefersReducedMotion } from "../../lib/motion";
import { buttonIconRound } from "./kit";

/**
 * DESIGN.md pattern 13: the scroller every horizontal row uses.
 *
 * `snap-x` with a hidden scrollbar, arrows only when there is something to
 * scroll to, and arrows gone below `md` where the row scrolls by touch. The
 * overflow check measures the element, because a row of three cards does not
 * need two arrows.
 */
export function ScrollRow({
  children,
  count,
}: {
  children: ReactNode;
  /** Re-measure when the number of cards changes. */
  count?: number;
}) {
  const scroller = useRef<HTMLDivElement>(null);
  const [overflow, setOverflow] = useState(false);

  useEffect(() => {
    const element = scroller.current;
    if (!element) return;
    const measure = () => setOverflow(element.scrollWidth > element.clientWidth + 4);
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [count]);

  function scroll(direction: number) {
    const element = scroller.current;
    if (element) element.scrollBy({ left: direction * element.clientWidth * 0.85, behavior: prefersReducedMotion() ? "auto" : "smooth" });
  }

  return (
    <div data-component="ScrollRow" className="relative">
      {/* The arrows are centred by construction (D29): the overlay stops at the
          cards' bottom edge — the row carries `pb-2` so a card's shadow is not
          clipped — and each button is a full-height flex box, so the glyph sits on
          the row's centre line instead of on a number this file would have to keep
          in step with the card's height. The circle inside is the visible control;
          the button is a taller hit area around it. */}
      <div
        data-scroll-arrows
        className="pointer-events-none absolute inset-x-0 top-0 z-10 flex h-[calc(100%-0.5rem)] items-center justify-between"
      >
        {overflow ? (
          <button
            type="button"
            aria-label="Scroll left"
            onClick={() => scroll(-1)}
            className="pointer-events-auto hidden size-10 items-center justify-center rounded-full md:flex"
          >
            <span aria-hidden="true" className={buttonIconRound}>
              <IoChevronBackOutline className="size-4" />
            </span>
          </button>
        ) : null}
        {overflow ? (
          <button
            type="button"
            aria-label="Scroll right"
            onClick={() => scroll(1)}
            className="pointer-events-auto hidden size-10 items-center justify-center rounded-full md:flex"
          >
            <span aria-hidden="true" className={buttonIconRound}>
              <IoChevronForwardOutline className="size-4" />
            </span>
          </button>
        ) : null}
      </div>

      <div
        ref={scroller}
        className="flex snap-x gap-4 overflow-x-auto p-1 pb-3 [scrollbar-width:thin]"
      >
        {children}
      </div>
    </div>
  );
}
