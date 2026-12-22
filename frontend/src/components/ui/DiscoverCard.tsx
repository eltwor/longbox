import { IoLibraryOutline } from "react-icons/io5";

import { type DiscoveryVolume, type GalleryVolume } from "../../api";
import { CoverEditor } from "./CoverEditor";
import { FavouriteStar } from "./FavouriteStar";
import { VolumeCard } from "./VolumeCard";
import { volumeHref } from "./EntityLink";
import { stateBadge } from "./kit";
import { cardFooter, volumeYear } from "../../lib/library";
import { pluralise } from "../../lib/text";

/**
 * One catalogue volume, drawn with the shelf's own card.
 *
 * D33: this is the shared `VolumeCard`, not a second card that happens to look
 * like it — so Discover gets the D18 cover fallback and its editor, the Ongoing
 * badge and the caption without keeping a copy of any of them.
 *
 * A **catalogue** volume is the card's one variant: it has no shelf row, so it
 * states the facts it owns (its issue count and its year, pluralised) and carries
 * no star, no read line and no cover editor — there is nothing to write a
 * favourite or a cover to. A **shelf** volume is the Library card exactly: its
 * year, `N of M read`, the star, the editor and the On shelf chip.
 *
 * The chip follows ownership, not the shelf row: three owned volumes have no
 * series row at all (`Batman 80-Page Giant`, `Detective Comics`, `Robin` at the
 * 2026-11-25 import), so they are on the shelf with nothing to favourite and no
 * cover to set. That is the D18 gap stated as a card, and silence is the honest
 * answer for the controls rather than a button that would 404.
 */
export function DiscoverCard({
  coverPriority,
  volume,
  shelf,
  busy,
  onOpen,
  onSaved,
  onFavourite,
}: {
  volume: DiscoveryVolume;
  /** The shelf's own row for this volume, or nothing for a catalogue-only one. */
  shelf: GalleryVolume | undefined;
  busy: boolean;
  onOpen: () => void;
  /** A cover was written: the page refetches rather than patching one card. */
  onSaved: () => void;
  onFavourite: (volume: GalleryVolume) => void;
  /** D199: `"high"` on the page's first screen. */
  coverPriority?: "high";
}) {
  const onShelf = volume.owned;
  const shelfRow = shelf;
  const issues =
    volume.count_of_issues === null
      ? "—"
      : pluralise(volume.count_of_issues, "issue");
  const year = volume.start_year === null ? "—" : String(volume.start_year);

  return (
    // The catalogue id and the enriched flag sit on a wrapper: the card's own root
    // belongs to the component, and a test that finds a volume by its catalogue id
    // needs somewhere of its own to look.
    <div
      data-cv-volume={volume.cv_volume_id}
      data-enriched={volume.enriched ? "true" : "false"}
    >
      <VolumeCard
        coverPriority={coverPriority}
        name={volume.name}
        subtitle={shelfRow ? volumeYear(shelfRow) : `${issues} · ${year}`}
        cover={volume.cover_url}
        progress={shelfRow ? { read: shelfRow.read_count, total: shelfRow.issue_count } : undefined}
        footer={shelfRow ? cardFooter(shelfRow) : undefined}
        ongoing={volume.ongoing}
        href={volumeHref(volume.cv_volume_id)}
        onOpen={onOpen}
        badge={
          onShelf ? (
            <span data-owned="true" className={`${stateBadge} text-accent-soft`}>
              <IoLibraryOutline className="h-3.5 w-3.5" />
              On shelf
            </span>
          ) : undefined
        }
        // D18: the editor writes by series, and a catalogue volume has none.
        coverCorner={
          volume.series_id === null ? undefined : (
            <CoverEditor
              id={volume.series_id}
              label={volume.name}
              onSaved={onSaved}
            />
          )
        }
        action={
          shelfRow ? (
            <FavouriteStar volume={shelfRow} busy={busy} onToggle={onFavourite} />
          ) : undefined
        }
      />
    </div>
  );
}
