import { IoLibraryOutline } from "react-icons/io5";

import { stateBadge } from "./kit";

/**
 * The badge every page uses for shelf membership: stated, never implied. A
 * hidden volume is still on the shelf — it is out of the Library gallery only —
 * so the badge says which of the two it is.
 */
export function OnShelfBadge({ hidden }: { hidden: boolean }) {
  return (
    <span
      data-on-shelf
      data-hidden={hidden ? "true" : undefined}
      className={`${stateBadge} ${hidden ? "text-muted" : "text-accent"}`}
    >
      <IoLibraryOutline className="h-3.5 w-3.5" />
      {hidden ? "Hidden from Library" : "On shelf"}
    </span>
  );
}
