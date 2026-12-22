/**
 * R4: Up next's pure rules.
 *
 * The page is three lists built from data the app already has: recently read
 * Reading volumes from the gallery, manual reading lists with their own stored
 * position order, and the visible R2 notification stream. Everything that
 * decides which rows appear — and in what order — lives here, without React.
 *
 * The ordering is always borrowed, never invented: `orderVolumes` for the
 * wall, the server's list order and `position` for reading lists, and the
 * server's `created_at desc, id desc` stream order for new releases.
 */

import type {
  GalleryVolume,
  ListPreview,
  ListPreviewIssue,
  ListSummary,
  NotificationEvent,
} from "../api";
import { orderVolumes } from "./library";

/** The Continue reading cap: the newest-read Reading volumes, at most twelve. */
export const CONTINUE_LIMIT = 12;

/** The Reading lists cap: the first six lists in the server's own order. */
export const LIST_LIMIT = 6;

/** The Library's Lists tab address, without a list open. */
export const ALL_LISTS_HREF = "#/library?tab=lists";

/**
 * R4 Continue reading: derived `in_reading` volumes only, in the wall's own
 * order (`last_read` descending, nulls last, the existing tie-breaks), capped.
 * The filter does not disturb the order, and no read state is written here.
 */
export function continueReading(volumes: GalleryVolume[]): GalleryVolume[] {
  return orderVolumes(volumes)
    .filter((volume) => volume.in_reading)
    .slice(0, CONTINUE_LIMIT);
}

/**
 * R4 Reading lists: preserve the server's order and show at most six. The
 * server already bounds the preview read to six; the slice keeps the cap
 * true for any list-shaped answer, summaries included.
 */
export function visibleLists<T>(lists: T[]): T[] {
  return lists.slice(0, LIST_LIMIT);
}

/** A list's address in the Library's Lists tab. */
export function listHref(listId: number): string {
  return `#/library?tab=lists&list=${listId}`;
}

/**
 * The unfinished-list predicate the contract names: a list with at least one
 * unread issue (`read_count < issue_count`). A fully read list (or an empty
 * one) shows caught up / empty; an unfinished one prints its first unread.
 */
export function listUnfinished(
  list: Pick<ListSummary, "read_count" | "issue_count">,
): boolean {
  return list.read_count < list.issue_count;
}

/** What a preview row prints under its counts. */
export type ListRowState =
  | { kind: "empty" }
  | { kind: "caught-up" }
  | { kind: "issue"; issue: ListPreviewIssue };

/**
 * P4: the row's state from the preview alone. An unfinished list prints its
 * first unread issue — the server picked it in stored position order — or
 * "Caught up" when it has none; a finished list prints "No issues yet." when
 * empty and "Caught up" otherwise. These are exactly the states the per-list
 * detail reads produced, now without the reads.
 */
export function listRowState(
  list: Pick<ListPreview, "issue_count" | "read_count" | "first_unread">,
): ListRowState {
  if (listUnfinished(list)) {
    return list.first_unread === null
      ? { kind: "caught-up" }
      : { kind: "issue", issue: list.first_unread };
  }
  return list.issue_count === 0 ? { kind: "empty" } : { kind: "caught-up" };
}

/**
 * R4 New releases: the visible stream keeps read and unread events alike and
 * hides dismissed ones; the incoming (server) order is preserved as-is.
 */
export function visibleReleases(events: NotificationEvent[]): NotificationEvent[] {
  return events.filter((event) => event.dismissed_at === null);
}

/**
 * The issue numbers in a new-release payload as plain mono text. The payload
 * carries ComicVine issue ids, which are not canonical issue ids, so these are
 * printed, never linked.
 */
export function releaseIssueNumbers(
  event: Pick<NotificationEvent, "payload">,
): string {
  const issues = event.payload?.new_issues ?? [];
  return issues.map((issue) => `#${issue.issue_number}`).join(", ");
}

/** A notification's timestamp as the reader says it: `19 Dec 2026`, UTC. */
export function eventDate(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  }).format(date);
}
