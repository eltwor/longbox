// The volume page, D4's one read, and every fetch its overflow menu offers.

import { forgetWhere } from "../lib/cache";
import { apiUrl, request } from "./client";
import type { NextRelease, PairingOutcome, VolumeFetchPlan, VolumePairingChoice } from "./types";

export type VolumeIssue = {
  cv_issue_id: number;
  issue_number: string;
  issue_name: string | null;
  cover_url: string | null;
  store_date: string | null;
  shelf: boolean;
  read: boolean;
  canonical_issue_id: number | null;
};

export type VolumeDetail = {
  cv_volume_id: number;
  name: string;
  owned: boolean;
  enriched: boolean;
  ongoing: boolean | null;
  count_of_issues: number | null;
  start_year: number | null;
  cover_url: string | null;
  fetched: boolean;
  /** D121: a live `volume_crosswalk` row exists, so the volume has a GCD series. */
  paired?: boolean;
  issues: VolumeIssue[];
};

/**
 * The owner's Obsidian template, whole — his key names, his order.
 *
 * Longbox fills `title`, `cover` and `app_url`; `status`, `rating` and `tags` are his
 * own judgment written in the note afterwards, so they arrive `null` and the block
 * still prints them: the template is the shape a note has, not the shape this data
 * happens to fill.
 */
export type VolumeExportFields = {
  title: string;
  cover: string | null;
  status: string | null;
  rating: number | null;
  tags: string[] | null;
  app_url: string;
};

export type VolumeExport = {
  cv_volume_id: number;
  name: string;
  fields: VolumeExportFields;
  yaml: string;
};

/** D123: one volume the refresh found short, named and counted. */
export type QueuedVolume = {
  cv_volume_id: number;
  name: string;
  /** The queue's own wording: `count 4->228`, `last_issue 9 not stored`. */
  reasons: string[];
};

/** D11: what "Refresh ongoing" planned, or why it refused. */
export type VolumeRefreshPlan = {
  scope: "current" | "all";
  planned_calls: number;
  volumes: number;
  queued: boolean;
  queued_volumes: number;
  /** D123: the plan, kept. Empty when nothing differed. */
  queue?: QueuedVolume[];
  reason: string | null;
};

/** D123: what "Fetch queued issue lists" took on, or why it refused. */
export type QueueFetchPlan = {
  volumes: number;
  planned_calls: number;
  queued: boolean;
  reason: string | null;
};

/** D4: everything the volume page states, in one read. */
export type VolumePageIssue = {
  /**
   * D118: the ComicVine issue — null for a run row only the dump knows. The page keys
   * a row on `canonical_issue_id` first (`issueKey`), so a null here is not a hole.
   */
  cv_issue_id: number | null;
  canonical_issue_id: number | null;
  number: string;
  title: string | null;
  cover_url: string | null;
  store_date: string | null;
  read: boolean;
  /** D88: this issue's own page is stored, so the deep fetch's picker skips it. */
  page_stored?: boolean;
  /**
   * D118: `cv.issue` holds this issue, so the deep fetch can ask for its page. False
   * on a run row the volume's issue list was never fetched for: listed, not fetchable.
   */
  fetchable?: boolean;
};

export type VolumePageEdition = {
  edition_id: number;
  name: string;
  number: string | null;
  year: number | null;
  is_collection: boolean;
  owned: boolean;
  issue_count: number;
  /** D36: the kind word the card's badge prints, decided by the server. */
  kind_label: string;
  /** D36: the run this book reprints, in this volume's numbering. */
  first_number: string | null;
  last_number: string | null;
  /** D37: the owner's jacket, else the book's first issue, else `null`. */
  cover_url: string | null;
};

export type VolumePageCharacter = {
  character_id: number;
  name: string;
  disambiguation: string | null;
  issue_count: number;
  read_count: number;
};

/** One person in one of pattern 7's four groups. */
export type VolumePageCreator = {
  name: string;
  group: string;
  roles: string;
  issue_count: number;
  /**
   * D114: this person's creator page, or `null` when the index does not hold them —
   * the block prints a link only for the people it can name.
   */
  canonical_creator_id?: number | null;
};

export type VolumePageHeader = {
  cv_volume_id: number;
  name: string;
  start_year: number | null;
  cover_url: string | null;
  issue_total: number;
  shelf_total: number;
  read_total: number;
  first_read: string | null;
  last_read: string | null;
  on_shelf: boolean;
  series_id: number | null;
  reading: boolean;
  favourite: boolean;
  hidden: boolean;
  /**
   * D218: this volume is ignored — a wrong ComicVine pull the owner dismissed, so its
   * issues are off Pending and the catalogue. Keyed on the volume, not on a series:
   * the volumes this exists for have no series link at all.
   */
  cv_volume_hidden?: boolean;
  tags: string[];
  tag_suggestions: string[];
  /** D11: GCD's flag through the series link; `null` when nothing states it. */
  ongoing: boolean | null;
  /** D121: a live volume crosswalk exists, so the volume is not "CV only". */
  paired?: boolean;
  /**
   * D113: the owner's own on/off, or `null` when the catalogue answers. Kept beside
   * `ongoing` so the page can offer "clear" without guessing whether one exists.
   */
  ongoing_override: boolean | null;
  /** D14: the catalogue's one-line copy for the volume, or `null`. */
  deck: string | null;
  /**
   * D44: the line the page prints — the owner's override, else the first paragraph of
   * the catalogue's description, else the deck. Resolved by the server, so the page
   * never reads HTML.
   */
  prose: string | null;
  /** D15: the effective next-release date and where it came from. */
  next_release: NextRelease;
  /**
   * D103: the page's `--tint`, as the server stores it — `H S% L%`, read as `hsl(...)`
   * by the page. `null` when the volume has no cover (or was never tinted), and the
   * page wears `var(--color-accent)` instead.
   */
  tint?: string | null;
};

/** D44: what has been fetched for a volume, so the overflow menu can say so. */
export type VolumeCvState = {
  enriched: boolean;
  has_deck: boolean;
  has_description: boolean;
  /**
   * The volume's issues whose own page is stored: the deep fetch's queue, inverted, so
   * "all issues fetched" means "no detail page left to ask for".
   */
  issues_on_file: number;
  /** The catalogue's total, or the stub's when it was never enriched. */
  count_of_issues: number;
  /**
   * D118: the sentence the refresh item and the route's refusal both use — "volume
   * record fetched; issue pages 4 of 228 on file". Composed by the server so the menu
   * cannot promise something the route will not do.
   */
  refresh_hint?: string;
};

/**
 * D82: what the runtime matcher made of this volume after its last fetch. `paired` is
 * the crosswalk's answer; `candidates` is the evidence behind an unpaired verdict, so
 * the page can say "unpaired, N candidates" instead of leaving the series block empty
 * with no explanation. `null` means no fetch has decided one yet.
 */
export type VolumePairing = {
  decision: string;
  paired: boolean;
  candidates: VolumePairingCandidate[];
};

export type VolumePairingCandidate = {
  gcd_series_id: number;
  name: string;
  name_score: number;
};

export type VolumePageData = {
  header: VolumePageHeader;
  cv_state: VolumeCvState;
  pairing: VolumePairing | null;
  issues: VolumePageIssue[];
  editions: VolumePageEdition[];
  edition_total: number;
  characters: VolumePageCharacter[];
  character_total: number;
  creators: VolumePageCreator[];
  creator_total: number;
};

export type VolumeReadAll = {
  marked: number;
  read_total: number;
  issue_total: number;
};

/** D196: the same three numbers, with the deletions where `marked` was. */
export type VolumeUnreadAll = {
  unmarked: number;
  read_total: number;
  issue_total: number;
};

export function fetchVolume(cvVolumeId: number): Promise<VolumeDetail> {
  return request<VolumeDetail>(`/volumes/${cvVolumeId}`);
}

export function fetchVolumeExport(cvVolumeId: number): Promise<VolumeExport> {
  return request<VolumeExport>(`/volumes/${cvVolumeId}/export`);
}

export function fetchVolumeIssues(
  cvVolumeId: number,
): Promise<VolumeFetchPlan> {
  return request<VolumeFetchPlan>(`/volumes/${cvVolumeId}/fetch`, {
    method: "POST",
  });
}

/**
 * D14: ask for this volume's issue pages — the ones behind characters and copy.
 *
 * `planned_calls` is how many of the volume's issues still lack a page, so the
 * number shrinks with each click; `queued: false` carries the reason it made none.
 *
 * D88: `issueIds` narrows the pass to the issues the picker ticked. Leaving it out
 * sends no body at all, which is the click that has always meant "everything still
 * missing" — an empty array is a different statement, and the route refuses it.
 */
export function deepFetchVolume(
  cvVolumeId: number,
  issueIds?: number[],
): Promise<VolumeFetchPlan> {
  return request<VolumeFetchPlan>(`/volumes/${cvVolumeId}/deep-fetch`, {
    method: "POST",
    ...(issueIds === undefined
      ? {}
      : { body: JSON.stringify({ issue_ids: issueIds }) }),
  });
}

/**
 * D121: run the matcher for this volume, now.
 *
 * `already_paired` is the idempotence: a second click finds a live crosswalk row and
 * writes nothing. `issues_crosswalked` counts the issue identities this call added,
 * and `editions` is `sync_editions`' own report, because the books that reprint the
 * volume are re-projected in the same request. No ComicVine call is involved.
 */
export type VolumePairResult = {
  volume_paired: boolean;
  /** D127's name for the same boolean; the modal reads this one. */
  paired: boolean;
  issues_crosswalked: number;
  editions: Record<string, number>;
  already_paired: boolean;
  decision: string;
  /** D144: `pairing.describe`'s sentence for whichever decision came out. */
  reason: string | null;
  gcd_series_id: number | null;
  /** D144: the series' name, and the candidates that were weighed. */
  gcd_series_name: string | null;
  candidates: VolumePairingChoice[];
};

/**
 * D127: `gcdSeriesId` is the owner picking one of the candidates the read route lists.
 *
 * Absent, this is D121 exactly — the matcher proposes and the gate disposes, which on an
 * ambiguous volume writes nothing and says `ambiguous`. Present, the pair is written
 * through `matching.volumes.apply_candidate`, the same code a reviewed CLI apply runs,
 * and the verdict is recorded as `manual`.
 */
export function pairVolume(
  cvVolumeId: number,
  gcdSeriesId?: number,
): Promise<VolumePairResult> {
  return request<VolumePairResult>(`/volumes/${cvVolumeId}/pair`, {
    method: "POST",
    ...(gcdSeriesId === undefined
      ? {}
      : { body: JSON.stringify({ gcd_series_id: gcdSeriesId }) }),
  });
}

/**
 * D127: the volume's recorded pairing verdict with its candidates made legible.
 *
 * Read-only, and local: no ComicVine call, so this cannot spend the budget. An empty
 * `decision` means no fetch has paired the volume yet — an answer, not an error.
 */
export type VolumePairingChoices = {
  cv_volume_id: number;
  decision: string;
  paired: boolean;
  checked_at: string | null;
  gcd_series_id: number | null;
  candidates: VolumePairingChoice[];
};

/**
 * D144: forget every read of one volume, so the next visit asks again.
 *
 * A background pass pairs with its own connection after the POST has already cleared
 * the store, so a volume page drawn in that window keeps the CV-only badge nothing
 * refreshes. Called by the page that pressed the button, on the volume the verdict
 * named: the entry that just paired must not need a reload to say so.
 */
export function forgetVolume(cvVolumeId: number): void {
  forgetWhere((key) => {
    const path = key.slice(apiUrl("").length);
    const at = path.indexOf("/volumes/");
    if (at < 0) return false;
    const rest = path.slice(at + "/volumes/".length);
    const id = rest.split(/[/?#]/)[0];
    return id === String(cvVolumeId);
  });
}

export function fetchVolumePairing(
  cvVolumeId: number,
): Promise<VolumePairingChoices> {
  return request<VolumePairingChoices>(`/volumes/${cvVolumeId}/pairing`);
}

/** D18: one catalogue call for this volume — its cover, deck and counts. */
export function enrichVolume(cvVolumeId: number): Promise<VolumeFetchPlan> {
  return request<VolumeFetchPlan>(`/volumes/${cvVolumeId}/enrich`, {
    method: "POST",
  });
}

export function fetchVolumePage(cvVolumeId: number): Promise<VolumePageData> {
  return request<VolumePageData>(`/volumes/${cvVolumeId}/page`);
}

/** D11: re-check the owned volumes' issue counts, inside the rolling hour. */
export function refreshVolumes(
  only: "current" | "all" = "current",
): Promise<VolumeRefreshPlan> {
  return request<VolumeRefreshPlan>(`/volumes/refresh?only=${only}`, {
    method: "POST",
  });
}

/**
 * D123: drain the queue "Refresh ongoing" built — one click, one budget decision.
 *
 * The server re-reads the queue from local metadata and pulls each list in the
 * background; the answer is the plan, so a refusal reads the way every other fetch
 * refusal does.
 */
export function fetchQueuedIssueLists(): Promise<QueueFetchPlan> {
  return request<QueueFetchPlan>("/volumes/queue/fetch", { method: "POST" });
}

/** "Mark all read": every shelf issue of the volume, on one date. */
export function markVolumeReadAll(
  cvVolumeId: number,
  readAt: string,
): Promise<VolumeReadAll> {
  return request<VolumeReadAll>(`/volumes/${cvVolumeId}/read-all`, {
    method: "POST",
    body: JSON.stringify({ read_at: readAt }),
  });
}

/**
 * D208: mark the table's selected issues of one volume read, on the one date the
 * bulk-read bar holds.
 */
export function markVolumeRead(
  cvVolumeId: number,
  issueIds: number[],
  readAt: string,
): Promise<VolumeReadAll> {
  return request<VolumeReadAll>(`/volumes/${cvVolumeId}/read`, {
    method: "POST",
    body: JSON.stringify({ issue_ids: issueIds, read_at: readAt }),
  });
}

/**
 * D196: take back "Mark all read" for one volume.
 *
 * No date goes the other way: the volume's marks leave with their own dates, and the
 * question "which day did you unread these" has no answer worth storing.
 */
export function unmarkVolumeReadAll(
  cvVolumeId: number,
): Promise<VolumeUnreadAll> {
  return request<VolumeUnreadAll>(`/volumes/${cvVolumeId}/read-all`, {
    method: "DELETE",
  });
}

/**
 * D218: ignore this ComicVine volume, or stop ignoring it.
 *
 * A stored flag on the volume, not a delete: its issues leave Pending's two CV lists,
 * the Library's card and the catalogue, while its read marks, tags and History stay
 * exactly where they were. The route answers with the state it wrote, and the page
 * re-reads its payload rather than trusting the reply.
 */
export function setVolumeIgnored(
  cvVolumeId: number,
  ignored: boolean,
): Promise<{ cv_volume_id: number; hidden: boolean }> {
  return request<{ cv_volume_id: number; hidden: boolean }>(
    `/cv-volumes/${cvVolumeId}/hide`,
    { method: ignored ? "POST" : "DELETE" },
  );
}
