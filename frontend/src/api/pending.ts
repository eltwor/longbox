// D125's Pending page: what is waiting on a dump or on ComicVine.

import { request } from "./client";

/**
 * D125: the Pending page's three lists.
 *
 * A volume with a page and no pair, an issue with no GCD identity, and a read issue
 * whose pages would print an empty cast — the first is waiting on a dump, the second
 * and third on ComicVine. Every count comes from the server; the page adds none.
 */
export type PendingVolume = {
  cv_volume_id: number;
  name: string;
  start_year: number | null;
  cv_issue_count: number | null;
  canonical_issue_count: number;
  on_shelf: boolean;
};

export type PendingIssue = {
  canonical_issue_id: number;
  cv_issue_id: number | null;
  label: string;
  read: boolean;
  /**
   * D218: the ComicVine volume this issue's page belongs to, which is what the row's
   * "Ignore this volume" writes. `null` when the issue has no stored page at all, and
   * the row then offers no such action.
   */
  cv_volume_id?: number | null;
};

export type PendingPage = {
  cv_only_volumes: PendingVolume[];
  cv_only_issues: PendingIssue[];
  read_issues_missing_data: PendingIssue[];
};

export function fetchPending(): Promise<PendingPage> {
  return request<PendingPage>("/pending");
}
