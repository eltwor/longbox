import { isValidElement, useEffect, useState, type ReactNode } from "react";

import { Collapse } from "./Collapse";

/** Twelve is the cap, and it is not a per-page choice (DESIGN.md pattern 8). */
export const CHIP_CAP = 12;

/**
 * DESIGN.md pattern 8: never more than twelve chips unprompted.
 *
 * The first twelve render; the button carries the exact total and collapses back
 * to "Show fewer". A list of twelve or fewer has no button at all, and the
 * expansion is page-local — a modal for twelve names is worse than the names.
 */
/**
 * D61: the rest of the list opens its rows.
 *
 * The first twelve chips are the pattern; the ones behind the button were previously
 * appended, which is a jump. They now live in a `Collapse` that opens over one `base`
 * beat. They are still *unmounted* while closed — pattern 8's cap is a DOM fact here,
 * not only a visual one, and a page that ships fifty hidden chips to show twelve is
 * paying for names nobody asked for. So the reveal mounts first and folds open on the
 * next frame, and the close is instant, because a chip list that took 200ms to shrink
 * would be slower than the click that asked for it.
 *
 * D57: a position is not an identity.
 *
 * The chips arrive keyed by their caller (`<Chip key={name}>`), and a React element
 * carries its key, so the wrapper uses that rather than the loop index. With index
 * keys, collapsing from twelve chips to three handed React the wrong span for a name
 * that had moved — the kind of bug that shows up as the wrong chip animating or a
 * stale one staying.
 */
function chipKey(item: ReactNode, index: number): string {
  if (isValidElement(item) && item.key !== null) return String(item.key);
  return `chip-${index}`;
}

export function ChipOverflow({
  items,
  cap = CHIP_CAP,
  renderChip,
  noun = "chip",
}: {
  items: ReactNode[];
  cap?: number;
  /** Optional custom chip renderer; defaults to a plain chip. */
  renderChip?: (item: ReactNode, index: number) => ReactNode;
  noun?: string;
}) {
  const [expanded, setExpanded] = useState(false);
  const [revealed, setRevealed] = useState(false);
  const shown = items.slice(0, cap);
  const rest = items.slice(cap);
  const total = items.length;

  useEffect(() => {
    if (!expanded) {
      setRevealed(false);
      return;
    }
    const frame = requestAnimationFrame(() => setRevealed(true));
    return () => cancelAnimationFrame(frame);
  }, [expanded]);

  return (
    <div
      data-component="ChipOverflow"
      className="flex gap-1 overflow-x-auto pb-1 [scrollbar-width:none] snap-x md:flex-wrap md:overflow-visible md:pb-0"
    >
      {shown.map((item, index) => (
        <span key={chipKey(item, index)} className="contents">
          {renderChip ? renderChip(item, index) : item}
        </span>
      ))}
      {total > cap ? (
        <button
          type="button"
          onClick={() => setExpanded((value) => !value)}
          className="px-1 text-sm text-muted transition-colors hover:text-accent"
        >
          {expanded ? "Show fewer" : `Show all ${total} ${noun}${total === 1 ? "" : "s"}`}
        </button>
      ) : null}
      {expanded ? (
        <Collapse open={revealed} count={rest.length}>
          <div className="flex gap-1 overflow-x-auto pb-1 [scrollbar-width:none] snap-x md:flex-wrap md:overflow-visible md:pb-0">
            {rest.map((item, index) => (
              <span key={chipKey(item, index + cap)} className="contents">
                {renderChip ? renderChip(item, index + cap) : item}
              </span>
            ))}
          </div>
        </Collapse>
      ) : null}
    </div>
  );
}
