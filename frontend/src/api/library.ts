// The Library: its cards, its tags and its reading lists.

import { forgetWhere } from "../lib/cache";
import type { LibraryData } from "../types";
import { apiUrl, request } from "./client";
import type { NextRelease } from "./types";

/**
 * One Library card (D3). `finished`, `caught_up` and `partial` arrive decided —
 * the SQL derives them from the read counts and GCD's currency flag, so the page
 * never recomputes a state and can never disagree with the tab that filtered it.
 */
export type GalleryVolume = {
  canonical_series_id: number;
  cv_volume_id: number;
  name: string;
  start_year: number | null;
  cover_url: string | null;
  /**
   * D98: the cover's dominant colour as an `hsl()` argument list — `"49 70% 44%"` —
   * or null when it has not been computed. A surface that shows it wraps it in
   * `hsl(...)`; a card with no tint falls back to the accent. Only the kitchen's
   * prototype reads this today.
   */
  tint: string | null;
  issue_count: number;
  read_count: number;
  /**
   * D123: ComicVine's own count for this volume, or null when its metadata has never
   * been pulled. Nothing derives a status from it — the Caught-up badge is
   * canonical-derived and a metadata refresh can never move it.
   */
  cv_count_of_issues?: number | null;
  /** D123: how many of those we do not hold — the "N new on ComicVine" marker. */
  new_issues?: number;
  reading: boolean;
  /** D20: the Reading flag with something read and something left. */
  in_reading: boolean;
  to_read: boolean;
  favourite: boolean;
  finished: boolean;
  caught_up: boolean;
  partial: boolean;
  /** D11: GCD's flag through the series link; `null` when nothing states it. */
  ongoing: boolean | null;
  tags: string[];
  /**
   * D115: the newest read mark this volume carries, as `YYYY-MM-DD`, or null when
   * nobody has read it. The wall's sort key, stated by the server.
   */
  last_read: string | null;
  /**
   * D229: when the next issue lands — the same answer the volume page's header prints,
   * from `next_release.resolve`: the owner's override, else the estimate from the
   * book's own dates, else `none`. Read for the whole shelf in one pass, and a
   * statement rather than a status: nothing here moves `caught_up` (D123).
   */
  next_release: NextRelease;
};

/** A reading list as the Library's Lists tab needs it: a name and two counts. */
export type GalleryList = {
  id: number;
  name: string;
  issue_count: number;
  /** D150: the read half of "3 / 12 read". */
  read_count: number;
};

export type GalleryData = {
  volumes: GalleryVolume[];
  tags: { tag: string; series_count: number }[];
  lists: GalleryList[];
  total_issues: number;
  total_read: number;
};

export function fetchLibrary(): Promise<LibraryData> {
  return request<LibraryData>("/library");
}

export function fetchLibraryGallery(): Promise<GalleryData> {
  return request<GalleryData>("/library/gallery");
}

/**
 * D166: forget every read of the Library, so the next visit asks again.
 *
 * The gallery's status words are the server's arithmetic — `caught_up` is
 * `read_count = issue_count` on a current volume, `in_reading` the same with a gap
 * between them (GALLERY_SQL) — so a volume that gains issues flips by itself the moment
 * the gallery is queried again. What did not move was this store: a pass stores issues
 * some seconds after its POST cleared the cache, and every `/library` body read in that
 * window is older than the run. The Library then paints those bodies — the old count,
 * "Caught up" on a volume that is no longer — and the owner sees the volume page and the
 * Library disagree until something else happens to revalidate. A pass that can grow a
 * run calls this when it settles, exactly as `forgetVolume` is called for the volume.
 */
export function forgetLibrary(): void {
  forgetWhere((key) => {
    const path = key.slice(apiUrl("").length);
    return path.startsWith("/library");
  });
}
