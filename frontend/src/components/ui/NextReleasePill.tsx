import { IoCalendarOutline } from "react-icons/io5";

import type { GalleryVolume } from "../../api";
import { nextReleasePill } from "../../lib/library";
import { stateBadge } from "./kit";

/**
 * The next issue date belongs with the other state indicators in a volume caption.
 * `data-next-release` carries the source (`estimate` / `override`) for the tests to read.
 * The source is never printed: a source is plumbing (DESIGN.md pattern 12).
 */
export function NextReleasePill({ volume }: { volume: GalleryVolume }) {
  const label = nextReleasePill(volume);
  if (label === null) return null;
  return (
    <span
      data-next-release={volume.next_release.source}
      className={`${stateBadge} text-accent-soft`}
    >
      <IoCalendarOutline className="h-3.5 w-3.5" />
      {label}
    </span>
  );
}
