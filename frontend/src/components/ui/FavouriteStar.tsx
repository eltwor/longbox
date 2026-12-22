import { useCallback, useEffect, useRef, useState } from "react";
import { IoStar, IoStarOutline } from "react-icons/io5";

import type { GalleryVolume } from "../../api";
import { durationMs } from "../../lib/motion";
import { glyphScale, motionPressColor, pressScale } from "./kit";

/**
 * The star on a card: the icon-circle allowance DESIGN.md gives the one control a
 * card is allowed to carry, holding the favourite it stores.
 *
 * It sits beside the card's link, not inside it — a button inside an anchor is
 * read as one thing — and it says what it is in its label, because a star alone
 * is a guess. D33: the Library card and the Discover card draw this same control,
 * so "a shelf volume behaves exactly like its Library card" is not a promise kept
 * by hand in two places.
 *
 * D58: the write is a press and a pop, and neither removes the button from the tab
 * order. `aria-busy` says the write is in flight (the handler ignores a second press
 * while it is), the press scales the control to 0.96 for `duration-press`, and the
 * star overshoots to 1.2 and settles back — two token legs, `press` out and `fast`
 * home, because the tokens have no 100ms and an arbitrary duration is forbidden.
 */
export function FavouriteStar({
  volume,
  busy,
  onToggle,
}: {
  volume: GalleryVolume;
  busy: boolean;
  onToggle: (volume: GalleryVolume) => void;
}) {
  const [popped, setPopped] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
      timer.current = null;
    },
    [],
  );

  const press = useCallback(() => {
    setPopped(true);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      timer.current = null;
      setPopped(false);
    }, durationMs("press"));
  }, []);

  return (
    <button
      type="button"
      data-favourite-toggle={volume.canonical_series_id}
      data-favourite={volume.favourite ? "true" : "false"}
      data-star-pop={popped ? "true" : "false"}
      aria-pressed={volume.favourite}
      aria-busy={busy || undefined}
      aria-label={
        volume.favourite
          ? `Remove ${volume.name} from favourites`
          : `Add ${volume.name} to favourites`
      }
      onClick={() => {
        press();
        onToggle(volume);
      }}
      className={`inline-flex h-9 w-9 items-center justify-center rounded-full bg-base/80 text-white/85 backdrop-blur hover:text-accent-soft ${motionPressColor} ${pressScale}`}
    >
      {/* The glyph is the thing that pops; the circle stays its size, because a
          control that grows and shrinks under the pointer is a control that moved. */}
      <span
        data-favourite-glyph
        className={`inline-flex ${glyphScale} ${popped ? "scale-[1.2]" : "scale-100"}`}
      >
        {volume.favourite ? (
          <IoStar className="h-4 w-4" />
        ) : (
          <IoStarOutline className="h-4 w-4" />
        )}
      </span>
    </button>
  );
}
