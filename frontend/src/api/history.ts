// The reading history: months, groups, D23's read-via credit, D201's missing CVs.

import { apiUrl, request } from "./client";
import type { ReadsFetchPlan } from "./types";

export type HistoryIssue = {
  canonical_issue_id: number;
  series_name: string;
  issue_number: string;
  read_at: string;
  /**
   * D188: the ComicVine volume this issue's series is addressed by, so a book group's
   * series block links to the volume page. Null when nobody has a volume for the series.
   */
  cv_volume_id?: number | null;
};

export type HistoryGroup = {
  kind: "edition" | "volume";
  id: number;
  label: string;
  issue_count: number;
  // True when the group is a user edition (M24). A custom edition id lives in a
  // different id space from a canonical edition id, so the flag decides which
  // ownership endpoint the toggle calls.
  custom: boolean;
  // D23: whether the book this group is grouped under is one the owner marked
  // Owned. A book group reads `Owned` or `Read via` from this; a volume group is
  // neither, so the server sends null.
  owned?: boolean | null;
  // C2: an edition group prints `display_title` and the mono `subtitle`. A volume
  // group has neither and prints its series name instead.
  display_title?: string | null;
  subtitle?: string | null;
  // D2: the row's thumbnail, which is its first issue's cover.
  cover?: string | null;
  // D39: the volume page a series group's row opens. The route `#/volumes/<id>`
  // carries the ComicVine volume id while the group is keyed by its canonical
  // series, so the server sends both. D24's unlisted volume carries the id too
  // (D71): its group key is that volume's, negated, and the page is addressed by
  // the ComicVine id. Null only when the catalogue never named a volume at all.
  // A book group opens `?ed=` instead.
  cv_volume_id?: number | null;
  issues: HistoryIssue[];
};

/** D23: a book one History group's reads could be credited to. */
export type ReadViaCandidate = {
  kind: "edition" | "custom";
  id: number;
  title: string;
  owned: boolean;
  /** How many of the group's reads the book actually holds. */
  issues: number;
};

export type ReadViaOptions = {
  group: string;
  candidates: ReadViaCandidate[];
};

export type ReadViaResult = {
  month: string;
  group: string;
  book: string | null;
  moved: number;
  kept: number;
};

export type HistoryData = {
  month: string;
  groups: HistoryGroup[];
};

/** One month of the reading history, as D2's accordion needs it. */
export type HistoryMonth = {
  month: string;
  issue_count: number;
  group_count: number;
  groups: HistoryGroup[];
};

export type HistoryMonthsData = {
  total_issues: number;
  month_count: number;
  months: HistoryMonth[];
};

export function fetchHistory(month: string): Promise<HistoryData> {
  const params = new URLSearchParams({ month });
  return request<HistoryData>(`/history?${params.toString()}`);
}

/** D2: every month at once, newest first, with the totals the header states. */
export function fetchHistoryMonths(): Promise<HistoryMonthsData> {
  return request<HistoryMonthsData>("/history/months");
}

/** D23: the books one History group's reads could be credited to. */
export function fetchReadViaOptions(
  month: string,
  group: string,
): Promise<ReadViaOptions> {
  const params = new URLSearchParams({ month, group });
  return request<ReadViaOptions>(`/history/read-via?${params.toString()}`);
}

/**
 * D23: credit a whole History group to one book (`edition:7469`), or hand it back
 * to the rule with `null`.
 */
export function setGroupReadVia(
  month: string,
  group: string,
  book: string | null,
): Promise<ReadViaResult> {
  return request<ReadViaResult>("/history/read-via", {
    method: "PUT",
    body: JSON.stringify({ month, group, book }),
  });
}

/** The header's Export CSV: a plain link, so the browser does the downloading. */
export function historyExportUrl(): string {
  return apiUrl("/history/export.csv");
}

/** D201: one read issue whose ComicVine page has not filled in a credit table. */
export type MissingCvIssue = {
  /** The page the entry links to (`#/issues/<id>`). */
  canonical_issue_id: number;
  /** The id the re-fetch asks ComicVine for. */
  cv_issue_id: number;
  issue_number: string;
  cv_volume_id: number;
  volume_name: string;
  read_at: string;
  /** No `cv.issue_person` rows: the creators are missing. */
  missing_credits: boolean;
  /** No `cv.issue_character` rows: the cast is missing. */
  missing_characters: boolean;
};

/** D201: what History's "Missing CV details" section lists, and how many there are. */
export type MissingCvPage = {
  issues: MissingCvIssue[];
  count: number;
};

/**
 * D201: the read issues ComicVine has not credited yet, newest read first.
 *
 * Computed live on every call, so an issue that a re-fetch filled is gone from the
 * next answer — the section hides itself when `count` reaches 0.
 */
export function fetchMissingCv(): Promise<MissingCvPage> {
  return request<MissingCvPage>("/reads/missing-cv");
}

/**
 * D201: re-check exactly the listed issues on ComicVine, through the fetch queue.
 *
 * Same shape as every fetch: the POST answers with the plan, and the pass runs on
 * the server — `planned_calls` is the whole missing list, and `queued: false`
 * carries the reason when it made none.
 */
export function recheckMissingCv(): Promise<ReadsFetchPlan> {
  return request<ReadsFetchPlan>("/reads/missing-cv/fetch", { method: "POST" });
}
