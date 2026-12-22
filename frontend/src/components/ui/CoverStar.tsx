import { IoStar, IoStarOutline } from "react-icons/io5";

/** The star: the one control the header's cover carries. */
export function CoverStar({
  favourite,
  busy,
  onToggle,
}: {
  favourite: boolean;
  busy: boolean;
  onToggle: () => void;
}) {
  return (
    <button
      type="button"
      data-favourite-toggle
      data-favourite={favourite ? "true" : "false"}
      aria-pressed={favourite}
      aria-label={favourite ? "Remove from favourites" : "Add to favourites"}
      disabled={busy}
      onClick={onToggle}
      className="inline-flex h-9 w-9 items-center justify-center rounded-full bg-base/80 text-white/85 backdrop-blur transition-colors hover:text-accent-soft disabled:opacity-40"
    >
      {favourite ? <IoStar className="h-4 w-4" /> : <IoStarOutline className="h-4 w-4" />}
    </button>
  );
}
