// D9/D11: the catalogue browser, and D91's reload.

import { request } from "./client";
import type { VolumeFetchPlan } from "./types";

export type DiscoveryVolume = {
  cv_volume_id: number;
  name: string;
  owned: boolean;
  enriched: boolean;
  count_of_issues: number | null;
  start_year: number | null;
  cover_url: string | null;
  date_last_updated: string | null;
  /** D11: GCD's flag through the series link; `null` when nothing states it. */
  ongoing: boolean | null;
  /** D18: the shelf series this volume is, or nothing for an unowned catalogue row. */
  series_id: number | null;
};

export type DiscoveryPage = {
  total: number;
  page: number;
  page_size: number;
  items: DiscoveryVolume[];
  /** How many volumes the "Ongoing" chip would show, for the same name filter. */
  ongoing_total: number;
};

export function fetchDiscovery(
  page: number,
  pageSize: number,
  q: string,
  onShelf = false,
  ongoing = false,
): Promise<DiscoveryPage> {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
  });
  if (q.trim()) params.set("q", q.trim());
  // D9's chip and D11's: sent even when false, so a trace (and a bug report) can
  // read them.
  params.set("on_shelf", onShelf ? "true" : "false");
  params.set("ongoing", ongoing ? "true" : "false");
  return request<DiscoveryPage>(`/discovery/volumes?${params.toString()}`);
}

/**
 * D91: what a catalogue reload planned, in the shape every fetch route answers with.
 *
 * The three numbers the block names are on it for completeness and are empty at the
 * plan: the publisher call is the only way to know how many volumes are new, and this
 * request does not wait for ComicVine. They arrive filled in on the job the page polls.
 */
export type CatalogueReloadPlan = VolumeFetchPlan & {
  new_volumes: number | null;
  enriched: number;
  calls: number;
};

/**
 * D91: re-read the DC catalogue's publisher page and enrich the volumes it added.
 *
 * The same two passes `python -m longbox.comicvine.discovery --load --enrich` runs —
 * one publisher call, then fifty-id batches for the ids that were not there before —
 * so a volume ComicVine released this week lands in Discover with its cover and year
 * without waiting for somebody to run the CLI.
 */
export function reloadCatalogue(): Promise<CatalogueReloadPlan> {
  return request<CatalogueReloadPlan>("/discovery/reload", { method: "POST" });
}
