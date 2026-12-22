import { useCallback, useEffect, useRef } from "react";

import { PREFETCH_REST_MS } from "../../lib/prefetch";
import { toTop } from "../../lib/viewTransition";
import { buttonSecondary, monoMuted } from "./kit";

/**
 * DESIGN.md, the skeleton: Prev / Next and `page 2 of 195` in mono.
 *
 * Prev is disabled on the first page and Next on the last; the label is the only
 * place a page number appears. The three sit in one tight row (D29) — spread across
 * the full width, the label read as a caption for the page instead of for the
 * control beside it.
 *
 * D198: a page change lands at the top of the new page. The owner's report was
 * "clicking next page leaves me at the bottom of the site" — the URL's `?page=` changes
 * but the route does not, so the router's own return-to-top never fired and the reader
 * stayed exactly where the old page ended. It is done here, once, in the control that
 * changes the page, so the library, the volume grid, Discover, Editions and Browse all
 * get it without a line of their own.
 */
export function Pagination({
  page,
  pageCount,
  onPage,
  prefetchNext,
}: {
  page: number;
  pageCount: number;
  onPage: (page: number) => void;
  /**
   * D92: called when a pointer comes to rest on Next — the reader has decided to ask
   * for the next page, so its fifty covers can start coming from the disk cache
   * before the click. Same tenth of a second as D59's cards, and cancelled the moment
   * the pointer moves: a sweep across the control is not a page turn.
   */
  prefetchNext?: () => void;
}) {
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const cancel = useCallback(() => {
    if (timer.current !== null) {
      clearTimeout(timer.current);
      timer.current = null;
    }
  }, []);

  useEffect(() => cancel, [cancel]);

  /**
   * D198: the page moves, then the window goes back to the top of it.
   *
   * `toTop` is the same call the router makes on a route change: `window.scrollTo({top:
   * 0, left: 0})` with the default `behavior`, never `smooth` — DESIGN.md forbids it.
   * The order matters only in that the new page is the thing the reader lands on; both
   * run in the click, before the browser paints the next frame.
   */
  const goTo = (next: number): void => {
    onPage(next);
    toTop();
  };

  const rest = (event: { pointerType?: string }): void => {
    if (!prefetchNext) return;
    // Touch skips the rest (D59): a tap enters and clicks in quick succession.
    if (event.pointerType && event.pointerType !== "mouse") return;
    cancel();
    timer.current = setTimeout(() => {
      timer.current = null;
      prefetchNext();
    }, PREFETCH_REST_MS);
  };

  return (
    <nav
      data-component="Pagination"
      aria-label="Pagination"
      className="mt-6 flex flex-wrap items-center gap-2"
    >
      <button
        type="button"
        // A disabled button has no click to land from, so it never scrolls (D198).
        disabled={page <= 1}
        onClick={() => goTo(page - 1)}
        className={buttonSecondary}
      >
        Prev
      </button>
      <span className={monoMuted}>
        page {page} of {pageCount}
      </span>
      <button
        type="button"
        disabled={page >= pageCount}
        onClick={() => {
          cancel();
          goTo(page + 1);
        }}
        onPointerEnter={rest}
        onPointerLeave={cancel}
        // Keyboard focus is intent too, and tabbing to Next is not a sweep (D59).
        onFocus={prefetchNext}
        onBlur={cancel}
        className={buttonSecondary}
      >
        Next
      </button>
    </nav>
  );
}
