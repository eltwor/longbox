import { Skeleton } from "./Skeleton";
import { cardGrid } from "./kit";

/**
 * D59: the shape of a grid, before the first answer.
 *
 * This is the *only* place a grid draws a skeleton — a swap keeps its previous cards
 * (see `ResultsSwap`) and dims them instead, because a skeleton on a filter change
 * throws away results the reader can still read and puts a blank grid where they were.
 *
 * The boxes carry the card's own ratio, so the real covers land in the same place and
 * the page does not reflow when they arrive.
 */
export function GridSkeleton({
  count = 10,
  ratio = "450 / 691",
  className = cardGrid,
  label = "Loading",
}: {
  count?: number;
  ratio?: string;
  className?: string;
  label?: string;
}) {
  return (
    <div data-component="GridSkeleton" data-skeleton-count={count} className={className}>
      {Array.from({ length: count }, (_, index) => (
        // The ratio is inline because it is the caller's card geometry, exactly as
        // `FadeImage` takes it: a box whose height comes from a class cannot match a
        // cover whose height comes from an aspect-ratio.
        <div key={index} style={{ aspectRatio: ratio }} className="relative">
          <Skeleton label={label} className="absolute inset-0 h-full w-full" />
        </div>
      ))}
    </div>
  );
}
