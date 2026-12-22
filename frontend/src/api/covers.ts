// D18/D37/D47: the cover the owner set, on a series, a book or a person.

import { request } from "./client";

/** What the owner has set as a cover, which is the only part of one that is stored. */
export type CoverState = {
  canonical_series_id: number;
  cover_url: string | null;
  /** `custom` when a row holds a URL, `none` when the sources decide. */
  source: string;
};

/**
 * Set or clear this series' cover (D18).
 *
 * A URL the owner pasted wins over both source covers; `null` deletes the row and
 * hands the volume back to the catalogue's cover and then to its first issue's.
 */
/** D37: what the owner has set on a book; `source` says whether a row exists. */
export type EditionCoverState = {
  canonical_edition_id: number;
  cover_url: string | null;
  source: "custom" | "none";
};

export function setSeriesCover(
  seriesId: number,
  coverUrl: string | null,
): Promise<CoverState> {
  return request<CoverState>(`/series/${seriesId}/cover`, {
    method: "PUT",
    body: JSON.stringify({ cover_url: coverUrl }),
  });
}

/** D47: what the owner has set on a person; `source` says whether a row exists. */
export type CharacterCoverState = {
  canonical_character_id: number;
  cover_url: string | null;
  source: "custom" | "none";
};

/** D37: the same write for a book, with the same null-means-clear rule. */
export function setEditionCover(
  editionId: number,
  coverUrl: string | null,
): Promise<EditionCoverState> {
  return request<EditionCoverState>(`/editions/${editionId}/cover`, {
    method: "PUT",
    body: JSON.stringify({ cover_url: coverUrl }),
  });
}

/**
 * D47: the same write for a person, with the same null-means-clear rule — which
 * here hands the character back to its own ComicVine picture and then to the best
 * portrait among the personas merged into it.
 */
export function setCharacterCover(
  characterId: number,
  coverUrl: string | null,
): Promise<CharacterCoverState> {
  return request<CharacterCoverState>(`/characters/${characterId}/cover`, {
    method: "PUT",
    body: JSON.stringify({ cover_url: coverUrl }),
  });
}
