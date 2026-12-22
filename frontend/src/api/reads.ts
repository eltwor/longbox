// Read marks, and D25/D201's passes over the issues already read.

import { request } from "./client";
import type { ReadsFetchPlan } from "./types";

export type ReadState = {
  canonical_issue_id: number;
  read: boolean;
  read_at: string | null;
};

export function markIssueRead(issueId: number): Promise<ReadState> {
  return request<ReadState>(`/issues/${issueId}/read`, { method: "PUT" });
}

/** A read mark on a stated day: the History page groups by the date it carries. */
export function markIssueReadAt(issueId: number, readAt: string): Promise<ReadState> {
  return request<ReadState>(`/issues/${issueId}/read`, {
    method: "PUT",
    body: JSON.stringify({ read_at: readAt }),
  });
}

export function unmarkIssueRead(issueId: number): Promise<ReadState> {
  return request<ReadState>(`/issues/${issueId}/read`, { method: "DELETE" });
}

/**
 * D25: give every read issue its own page, so History can always name it.
 *
 * `planned_calls` is the whole remaining job — the reads with no page of their
 * own — so it shrinks with each click; `fetched` is how many this click stored,
 * which the toast needs because the denominator is the whole reading history
 * rather than one volume. `queued: false` carries the reason it made none.
 */
export function deepFetchReads(): Promise<ReadsFetchPlan> {
  return request<ReadsFetchPlan>("/reads/deep-fetch", { method: "POST" });
}
