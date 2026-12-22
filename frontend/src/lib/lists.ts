/**
 * The rules the "add to a reading list" controls apply, as pure functions.
 *
 * Two surfaces append to a list — the issue page's `⋯` menu and the Lists tab's
 * modal — and both have to say the same thing afterwards. The sentence lives
 * here so the two cannot drift, and the picker's meta line lives here because it
 * is the only place an issue's year and read state are decided for a row that is
 * not the issue page.
 *
 * Nothing here talks to the API; the position the notice prints is the one the
 * server answered with (DESIGN.md: a count is stated, never derived twice).
 */

import type { ListGroup, ListIssue } from "../api";
import { displayNumber } from "./pills";
import { pluralise } from "./text";

/** "Added to Red Robin order at 7" — or, for an entry the list already held. */
export function appendNotice(
  listName: string,
  created: boolean,
  position: number,
): string {
  return created
    ? `Added to ${listName} at ${position}`
    : `Already in ${listName} at position ${position}`;
}

/**
 * D128: what a bulk append says — "added 12, skipped 3".
 *
 * Both numbers are the server's, and both are always printed: a run that added nothing
 * because the list already held it is a fact the reader asked for by pressing the button,
 * and hiding the zero would make it look like a failure.
 */
export function bulkNotice(result: { added: number; skipped: number }): string {
  return `added ${result.added}, skipped ${result.skipped}`;
}

/**
 * D150: one run row of a list's contents.
 *
 * A reading list is built across volumes — "Red Robin #1-6, Batman and Robin #1-10, Red
 * Robin #7-12" — so the pane prints *runs*: consecutive entries of one volume, in
 * position order, as one row with the volume's name, a `#1–#6` pill and its count. Read
 * state never splits a run: a run is a fact about positions, and the pills inside it
 * carry read state where the reader opens it.
 *
 * D210: a run is also *named* when the reader filed it under a group. A grouped run reads
 * the group's name — "Green Lantern Omnibus" — whatever volumes its entries come from, so
 * a book that reprints four series is one row and not four. That is the whole point of a
 * group: the block is the book, and the volume names live on the pills inside it.
 */
export type ListRun = {
  /** Stable within the list: the volume plus the position the run starts at. */
  key: string;
  seriesId: number | null;
  seriesName: string;
  coverUrl: string | null;
  entries: ListIssue[];
  /** `#1–#6`, or `#7` for a run of one. */
  label: string;
  readCount: number;
  /**
   * D210: the group this run belongs to, or null for an ordinary run. A grouped run's
   * title is `groupName`; `seriesName` is still the first entry's volume, which is what
   * the pill inside it names.
   */
  groupId: number | null;
  groupName: string | null;
  /**
   * D214: the book the group was made from, or null for a hand-named block. A linked
   * group's title is a link to `#/editions?ed=<id>`; an unlinked one is text. The
   * thumbnail comes along for free: a linked group's entries carry the book's jacket as
   * their cover, so `coverUrl` is already the right picture.
   */
  groupEditionId: number | null;
  /** D210: whether this run's entries span more than one volume — a book, not a run. */
  spansVolumes: boolean;
};

/** The numbers of a run, or its first one: `#1–#6` is the owner's shape. */
export function runLabel(first: string, last: string): string {
  // D189: display only — a run's ends print through the shared number helper, so an
  // unnumbered issue reads `#1`; the stored `[nn]` is what the run was grouped on.
  const from = displayNumber(first);
  const to = displayNumber(last);
  return first === last ? `#${from}` : `#${from}–#${to}`;
}

function newRun(issue: ListIssue, groupId: number | null, groupName: string | null): ListRun {
  return {
    key: `run:${groupId ?? issue.series_id ?? issue.series_name}:${issue.position}`,
    seriesId: issue.series_id,
    seriesName: issue.series_name,
    coverUrl: issue.cover_url,
    entries: [issue],
    label: runLabel(issue.issue_number, issue.issue_number),
    readCount: issue.read ? 1 : 0,
    groupId,
    groupName,
    groupEditionId: issue.group_edition_id ?? null,
    spansVolumes: false,
  };
}

function volumesIn(run: ListRun): number {
  return new Set(run.entries.map((entry) => entry.series_name)).size;
}

/**
 * Group consecutive entries into rows.
 *
 * Two entries share a row when they are in the same group — a group is the reader's
 * label and outranks the volume, so a book's contents stay one row across series — or,
 * with no group on either side, when they come from the same volume. That is D150's run
 * rule exactly, with D210's group laid over it. A group's entries that a reorder has
 * separated draw as two rows with one name: the order is the reader's, and a row that
 * silently rejoined would be the pane disagreeing with the list it drew.
 */
export function listRuns(issues: ListIssue[]): ListRun[] {
  const runs: ListRun[] = [];
  for (const issue of issues) {
    const last = runs[runs.length - 1];
    const sameGroup =
      last !== undefined &&
      issue.group_id !== null &&
      last.groupId === issue.group_id;
    const sameVolume =
      last !== undefined &&
      issue.group_id === null &&
      last.groupId === null &&
      issue.series_id !== null &&
      last.seriesId === issue.series_id;
    if (sameGroup || sameVolume) {
      last.entries.push(issue);
      last.label = runLabel(last.entries[0].issue_number, issue.issue_number);
      if (issue.read) last.readCount += 1;
      last.spansVolumes = volumesIn(last) > 1;
      continue;
    }
    runs.push(newRun(issue, issue.group_id, issue.group_name));
  }
  return runs;
}

/**
 * D215: which side of a row a pointer is on — the top half puts the block before it.
 *
 * The decision is taken from the pointer and the row's box, so the pane can ask it of a
 * real drag event and a test can ask it of two numbers.
 */
export type RunPlacement = "before" | "after";

export function insertionAt(
  clientY: number,
  box: { top: number; height: number },
): RunPlacement {
  return clientY < box.top + box.height / 2 ? "before" : "after";
}

/**
 * D215: the whole list's order after one run is dropped beside another.
 *
 * This is the one function that builds a reorder array, and the arrows and the drag both
 * land in it — so a run dragged two rows down sends the same `PUT /lists/{id}/order` body
 * as the same run clicked twice. The block moves whole and its entries keep their own
 * order: a run is a stretch of the order, and `#1–#6` is not `#6, #1–#5`.
 *
 * `null` means "nothing to write": the run would land where it already is — dropped on
 * itself, or dragged in the direction it already sits — or the target is not a row. A
 * pane that wrote anyway would rewrite the list to say what it already said.
 */
export function moveRunTo(
  issues: ListIssue[],
  runs: ListRun[],
  from: number,
  to: number,
  placement: RunPlacement,
): ListIssue[] | null {
  const run = runs[from];
  const target = runs[to];
  if (!run || !target) return null;
  const moving = new Set(run.entries.map((entry) => entry.canonical_issue_id));
  const anchor = new Set(target.entries.map((entry) => entry.canonical_issue_id));
  const rest = issues.filter((issue) => !moving.has(issue.canonical_issue_id));
  const at = rest.findIndex((issue) => anchor.has(issue.canonical_issue_id));
  // The target was part of the block being moved, so there is nowhere to put it.
  if (at < 0) return null;
  const spot = placement === "after" ? at + target.entries.length : at;
  const next = [...rest.slice(0, spot), ...run.entries, ...rest.slice(spot)];
  const unchanged = next.every(
    (issue, index) => issue.canonical_issue_id === issues[index]?.canonical_issue_id,
  );
  return unchanged ? null : next;
}

/**
 * D210: the groups a run can be moved into or out of, for the reorder controls.
 *
 * Every group the list holds is offered, because the reader may want to move a run from
 * one block into another — the second half of an omnibus joining the first. The list
 * arrives on the detail payload, so this is a name lookup and not a second request.
 */
export function groupOptions(groups: ListGroup[]): ListGroup[] {
  return [...groups].sort((left, right) =>
    left.name.localeCompare(right.name, undefined, { sensitivity: "base" }),
  );
}

/** D210: "5 issues in Green Lantern Omnibus" — a grouped row's mono count. */
export function groupMeta(count: number, name: string): string {
  return `${pluralise(count, "issue")} in ${name}`;
}

/**
 * D210c: one volume's issues inside a group — History's series block (D188), for a list.
 *
 * The owner's report: a grouped omnibus drew its 43 issues as one undifferentiated run
 * of pills, so "I have no idea what belongs where". History already answers exactly this
 * — a book that reprints many series lists one block per series, each with the volume's
 * name above its own pills — and a group is the same shape. This is that fold.
 */
export type GroupVolumeBlock = {
  /** Stable per block: the volume where the dump knows one, else the printed name. */
  key: string;
  seriesId: number | null;
  name: string;
  coverUrl: string | null;
  issues: ListIssue[];
  readCount: number;
};

/**
 * Fold a run's entries into one block per volume, in first-seen order.
 *
 * Keyed on `series_id` where there is one, so two different runs that share a printed
 * name stay two blocks (the DOMAIN's "Batman" problem) — and on the name only for an
 * entry the catalogue cannot place, which is the same fallback the run row already uses.
 * Order is the reader's: a block appears where its first entry does, so the blocks read
 * in the order the list is in, not alphabetically.
 */
export function volumeBlocks(issues: ListIssue[]): GroupVolumeBlock[] {
  const blocks: GroupVolumeBlock[] = [];
  const byKey = new Map<string, GroupVolumeBlock>();
  for (const issue of issues) {
    const key =
      issue.series_id !== null
        ? `series:${issue.series_id}`
        : `name:${issue.series_name}`;
    let block = byKey.get(key);
    if (block === undefined) {
      block = {
        key,
        seriesId: issue.series_id,
        name: issue.series_name,
        coverUrl: issue.cover_url,
        issues: [],
        readCount: 0,
      };
      byKey.set(key, block);
      blocks.push(block);
    }
    // An entry with no cover does not erase one the block already has.
    if (block.coverUrl === null && issue.cover_url !== null) {
      block.coverUrl = issue.cover_url;
    }
    block.issues.push(issue);
    if (issue.read) block.readCount += 1;
  }
  return blocks;
}

/** D210c: a block's mono line — "6 issues · 2 read", the row's own form. */
export function blockMeta(count: number, read: number): string {
  return `${pluralise(count, "issue")} · ${read} read`;
}


/** The detail header's mono line: "12 issues · 3 read". */
export function listMeta(count: number, read: number): string {
  return `${pluralise(count, "issue")} · ${read} read`;
}

/** The master row's mono line: "3 / 12 read". */
export function listRowMeta(read: number, count: number): string {
  return `${read} / ${count} read`;
}
