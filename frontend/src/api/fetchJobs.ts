// D43: the job the page polls while a pass runs.

import { request } from "./client";
import type { PairingOutcome, VolumeFetchPlan } from "./types";

/**
 * D43: one deep fetch, as the page polls it.
 *
 * The POST now answers with the plan and returns; the pass runs on the server, one
 * item per commit, and these are the numbers it moves. `total` is the calls *this
 * pass* plans (one slice), not the whole queue — the plan's `planned_calls` says
 * that — so "3 of 25" is the pass and "175 still queued" is the rest.
 */
export type FetchJobState = {
  scope: string;
  label: string;
  state: "running" | "done" | "failed";
  total: number;
  done: number;
  fetched: number;
  failed: number;
  reason: string | null;
  /**
   * D91: how many catalogue volumes a reload found that the catalogue did not have.
   * `null` on every other scope — the question belongs to that pass — and `null` while
   * a reload is still in its publisher call, which is the only call that knows.
   */
  new_volumes?: number | null;
  /** D91: volumes whose details the reload stored, which is `new_volumes` unless a
   * chunk was refused mid-way. */
  enriched?: number;
  /** D144: the pass's pairing verdict, on the scopes that cover one volume. */
  pairing?: PairingOutcome | null;
  /** D144: a queue drain covers many volumes, so it counts them instead. */
  paired_volumes?: number | null;
  unpaired_volumes?: number | null;
  started_at: string;
  finished_at: string | null;
};

/** The running job and the last finished one. */
export type FetchStatus = {
  current: FetchJobState | null;
  last: FetchJobState | null;
};

/**
 * D43: what the server is fetching, and how far it got.
 *
 * Open like `/health`: the page polls it every couple of seconds while a pass runs,
 * and the numbers are a record of the process, not the owner's data.
 */
export function fetchStatus(): Promise<FetchStatus> {
  return request<FetchStatus>("/fetches/status");
}
