import { IoStar, IoStarOutline } from "react-icons/io5";

/**
 * The one favourite toggle, shared by the Creators list and the creator page.
 *
 * A favourite is a user row (M10), never a derived column: the button writes it
 * and the view re-reads, so nothing optimistic is ever shown.
 */
const favouriteToggleBase =
  "inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs transition-colors disabled:opacity-40";

function favouriteToggleClass(favourite: boolean): string {
  return favourite
    ? `${favouriteToggleBase} border-accent/60 bg-accent/10 text-accent-soft hover:border-accent`
    : `${favouriteToggleBase} border-line bg-surface text-body hover:border-muted hover:bg-raised`;
}

export function FavouriteToggle({
  creatorId,
  favourite,
  busy,
  onToggle,
}: {
  creatorId: number;
  favourite: boolean;
  busy: boolean;
  onToggle: (creatorId: number, favourite: boolean) => void;
}) {
  return (
    <button
      type="button"
      data-favourite-toggle={creatorId}
      data-favourite={favourite ? "true" : "false"}
      aria-pressed={favourite}
      aria-label={favourite ? "Remove favourite" : "Add favourite"}
      disabled={busy}
      onClick={() => onToggle(creatorId, !favourite)}
      className={favouriteToggleClass(favourite)}
    >
      {favourite ? (
        <IoStar className="h-3.5 w-3.5" />
      ) : (
        <IoStarOutline className="h-3.5 w-3.5" />
      )}
      Favourite
    </button>
  );
}
