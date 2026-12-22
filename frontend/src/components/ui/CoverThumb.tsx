import { FadeImage } from "./FadeImage";
import { initials } from "./kit";

/**
 * D37: the row thumb — a list row's cover, or the pattern-11 monogram when the book
 * has no picture.
 *
 * A row that shifts left when a book has no jacket reads as a broken image rather than
 * as a book without one, so the slot is drawn either way: at the row’s chosen size, filled with the title's initials on the raised box.
 *
 * `monogram` is the rows that would rather draw nothing than a letter (`MasterRow`'s
 * own flag); `mark` pins the `data-cover-monogram` attribute the edition and volume
 * lists are read by — the two ListAddFlow groups never carried it, and a refactor is
 * not the place to start.
 */
export function CoverThumb({
  cover,
  name,
  monogram = true,
  mark = true,
  large = false,
}: {
  cover?: string | null;
  name: string;
  monogram?: boolean;
  mark?: boolean;
  large?: boolean;
}) {
  const size = large ? "w-10 aspect-[450/691]" : "h-[39px] w-[26px]";
  if (cover) {
    return <FadeImage src={cover} className={`${size} shrink-0 rounded`} />;
  }
  if (!monogram) return null;
  return (
    <span
      aria-hidden="true"
      {...(mark ? { "data-cover-monogram": "true" } : {})}
      className={`flex ${size} shrink-0 items-end justify-center rounded bg-raised pb-0.5 text-[0.5rem] font-semibold leading-none tracking-wide text-muted`}
    >
      {initials(name)}
    </span>
  );
}
