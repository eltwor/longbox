// A series' own state: reading, favourite, tags, progress, description, release.

import { request } from "./client";
import type { NextRelease } from "./types";

export type ReadingState = {
  canonical_series_id: number;
  reading: boolean;
};

export type SeriesFavouriteState = {
  canonical_series_id: number;
  favourite: boolean;
};

export type TagsState = {
  canonical_series_id: number;
  tags: string[];
};

export type ProgressState = {
  canonical_series_id: number;
  through: string;
  marked: number;
  cleared: number;
  read_count: number;
  issue_count: number;
};

export function setSeriesReading(
  seriesId: number,
  reading: boolean,
): Promise<ReadingState> {
  return request<ReadingState>(`/series/${seriesId}/reading`, {
    method: reading ? "PUT" : "DELETE",
  });
}

export function setSeriesFavourite(
  seriesId: number,
  favourite: boolean,
): Promise<SeriesFavouriteState> {
  return request<SeriesFavouriteState>(`/series/${seriesId}/favourite`, {
    method: favourite ? "PUT" : "DELETE",
  });
}

/** Tags replace the whole list; an empty array clears them. */
export function setSeriesTags(
  seriesId: number,
  tags: string[],
): Promise<TagsState> {
  return request<TagsState>(`/series/${seriesId}/tags`, {
    method: "PUT",
    body: JSON.stringify({ tags }),
  });
}

export function setSeriesProgress(
  seriesId: number,
  through: string,
): Promise<ProgressState> {
  return request<ProgressState>(`/series/${seriesId}/progress`, {
    method: "PUT",
    body: JSON.stringify({ through }),
  });
}

/**
 * D44: the owner's description for a series, which is the only stored part of the
 * volume page's prose line.
 */
export type DescriptionState = {
  canonical_series_id: number;
  text: string | null;
  /** `custom` when the owner wrote it, `none` when the catalogue decides. */
  source: string;
};

export function fetchSeriesDescription(seriesId: number): Promise<DescriptionState> {
  return request<DescriptionState>(`/series/${seriesId}/description`);
}

/** D44: write the owner's line; `null` clears it and hands the volume back. */
export function setSeriesDescription(
  seriesId: number,
  text: string | null,
): Promise<DescriptionState> {
  return request<DescriptionState>(`/series/${seriesId}/description`, {
    method: "PUT",
    body: JSON.stringify({ text }),
  });
}

/** D113: the owner's word on whether the run is still going; `null` clears it. */
export function setSeriesOngoing(
  seriesId: number,
  ongoing: boolean | null,
): Promise<{ canonical_series_id: number; ongoing: boolean | null; override: boolean | null }> {
  return request<{
    canonical_series_id: number;
    ongoing: boolean | null;
    override: boolean | null;
  }>(`/series/${seriesId}/ongoing`, {
    method: ongoing === null ? "DELETE" : "PUT",
    ...(ongoing === null ? {} : { body: JSON.stringify({ ongoing }) }),
  });
}

export function setSeriesHidden(
  seriesId: number,
  hidden: boolean,
): Promise<{ canonical_series_id: number; hidden: boolean }> {
  return request<{ canonical_series_id: number; hidden: boolean }>(
    `/series/${seriesId}/hidden`,
    { method: hidden ? "PUT" : "DELETE" },
  );
}

/** D15: the owner's date for a series' next release; `null` clears it back. */
export function setSeriesNextRelease(
  seriesId: number,
  date: string | null,
): Promise<NextRelease> {
  return request<NextRelease>(`/series/${seriesId}/next-release`, {
    method: "PUT",
    body: JSON.stringify({ date }),
  });
}

/** D15: roll what the page shows forward and keep it as the owner's date. */
export function advanceSeriesNextRelease(seriesId: number): Promise<NextRelease> {
  return request<NextRelease>(`/series/${seriesId}/next-release/advance`, {
    method: "POST",
  });
}
