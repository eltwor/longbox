/**
 * P5: a covered write keeps the bodies it did not change.
 *
 * The claim is about what the browser puts on the wire after a write, so the
 * recorder is a pass-through: every request still goes to the uvicorn process
 * the runner started, and the assertions read the URLs it saw, the bodies the
 * app got back, and the store itself. Nothing here is stubbed.
 *
 * What is pinned, against real client writes:
 *
 * 1. A notification read and a dismiss keep every cached body — those writes
 *    touch only `notification_event`, which no cached read draws — while the
 *    unread count and the stream stay fresh (they are never cached).
 * 2. An ordinary reading-list edit (create, rename, delete, add, remove,
 *    reorder, group) forgets exactly the reads its tables feed: the summaries,
 *    the previews, that list's own detail and candidates, and the Library
 *    payloads that embed the list counts. Every unrelated body — another
 *    list's detail included — stays, and a hover prefetch of a retained URL
 *    sends nothing.
 * 3. D73 now applies per key: an in-flight read of an affected key is neither
 *    joined nor remembered and re-asks once; an in-flight read of an
 *    unrelated key is still joined and is not retried.
 * 4. A failed write changes nothing; a session change still resets everything.
 *
 * The tests run as one story: the first creates the lists the later ones edit.
 * The measurement test prints one P5-MEASURE line and one P5-TOUCHED line per
 * row it writes; the python wrapper asserts the numbers and restores the rows.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import {
  addIssueToList,
  apiUrl,
  closeSession,
  createList,
  createListGroup,
  deleteList,
  deleteListGroup,
  dismissNotification,
  fetchDiscovery,
  fetchEditions,
  fetchHistoryMonths,
  fetchList,
  fetchListCandidates,
  fetchListPreviews,
  fetchLists,
  fetchNotifications,
  fetchLibrary,
  fetchLibraryGallery,
  fetchUnreadCount,
  fetchVolumePage,
  markNotificationRead,
  moveListGroupMembers,
  openSession,
  removeIssueFromList,
  renameList,
  renameListGroup,
  reorderList,
  setApiBaseUrl,
  setSessionToken,
} from "./api";
import { clear, intent, isCached, size } from "./lib/cache";
import { requireEnv, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const secret = process.env.LONGBOX_TEST_SECRET;
const tag = process.env.LONGBOX_TEST_TAG;
const eventId = Number(process.env.LONGBOX_TEST_EVENT_ID ?? "0");
const issueA = Number(process.env.LONGBOX_TEST_ISSUE_A ?? "0");
const issueB = Number(process.env.LONGBOX_TEST_ISSUE_B ?? "0");
const issueC = Number(process.env.LONGBOX_TEST_ISSUE_C ?? "0");

type Recorded = { method: string; url: string };

const recorded: Recorded[] = [];
const realFetch = globalThis.fetch.bind(globalThis);

/**
 * One response held back, so a write can land while a read is on its way.
 * Same gate as route_cache.test.tsx: the server answers first, then the
 * response is held between the answer and the caller.
 */
let gate: { match: string; until: Promise<void>; release?: () => void } | null = null;
let heldRelease: (() => void) | null = null;

const inflight = new Set<Promise<unknown>>();
let calls = 0;

function count(match: string): number {
  return recorded.filter((call) => call.url.includes(match)).length;
}

/** Calls that land on exactly this path: `/lists/5` is a prefix of `/lists/5/candidates`. */
function countPath(path: string): number {
  return recorded.filter((call) => call.url.endsWith(path)).length;
}

/** Wait until no request the wrapper started is still moving and none starts anew. */
async function drain(timeout = 15_000): Promise<void> {
  const started = Date.now();
  for (;;) {
    while (inflight.size > 0) {
      await Promise.allSettled([...inflight]);
      if (Date.now() - started > timeout) {
        throw new Error("drain: requests never settled");
      }
    }
    const mark = calls;
    await new Promise((resolve) => setTimeout(resolve, 100));
    if (inflight.size === 0 && calls === mark) return;
    if (Date.now() - started > timeout) {
      throw new Error("drain: requests keep starting");
    }
  }
}

beforeEach(() => {
  // `setApiBaseUrl` also clears the store, so every test starts cold.
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  if (token) setSessionToken(token);
  recorded.length = 0;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls += 1;
    recorded.push({ method: (init?.method ?? "GET").toUpperCase(), url });
    const work = (async () => {
      const response = await realFetch(input as RequestInfo, init);
      if (gate && url.endsWith(gate.match)) {
        const held = gate;
        gate = null;
        heldRelease = held.release ?? null;
        await held.until;
        heldRelease = null;
      }
      return response;
    })();
    inflight.add(work);
    void work.then(
      () => inflight.delete(work),
      () => inflight.delete(work),
    );
    return work;
  }) as typeof fetch;
});

afterEach(async () => {
  heldRelease?.();
  heldRelease = null;
  gate = null;
  await drain();
  clear();
  globalThis.fetch = realFetch;
  setSessionToken("");
});

/** Name a row this spec wrote, so the wrapper's restore puts it back (D42). */
function touch(table: string, ...key: number[]): void {
  process.stdout.write(`P5-TOUCHED ${JSON.stringify([[table, ...key]])}\n`);
}

// The story's own rows; the first test creates them, the later ones edit them.
let listA = 0;
let listB = 0;
let cvId = 0;

/**
 *  The first-page URLs the app's own views ask with: Discover page 1 at the real
 *  page size 50 (P6a removed the boot prefetch that used to ask an unused 48) and
 *  the Editions list at 50. The navigation sequence warms them explicitly.
 */
function discoveryPath(): string {
  const params = new URLSearchParams({ page: "1", page_size: "50" });
  params.set("on_shelf", "false");
  params.set("ongoing", "false");
  return `/discovery/volumes?${params.toString()}`;
}

function editionsPath(): string {
  const params = new URLSearchParams({ page: "1", page_size: "50", collection: "all" });
  return `/editions?${params.toString()}`;
}

/** Every path the navigation sequence warms, once the lists and volume are known. */
function warmedPaths(): string[] {
  return [
    "/library",
    "/library/gallery",
    "/lists",
    "/lists/previews",
    `/lists/${listA}`,
    `/lists/${listA}/candidates`,
    `/lists/${listB}`,
    "/history/months",
    discoveryPath(),
    editionsPath(),
    `/volumes/${cvId}/page`,
  ];
}

/** The reads a list edit must refresh: summaries, previews, this list's own
 *  detail and candidates, and the Library payloads that embed the counts. */
function affectedPaths(): string[] {
  return [
    "/library",
    "/library/gallery",
    "/lists",
    "/lists/previews",
    `/lists/${listA}`,
    `/lists/${listA}/candidates`,
  ];
}

/** The reads a list edit must not touch — another list's detail included. */
function unrelatedPaths(): string[] {
  return [
    `/lists/${listB}`,
    "/history/months",
    discoveryPath(),
    editionsPath(),
    `/volumes/${cvId}/page`,
  ];
}

/** The reproducible navigation sequence: the Library and Up Next reads plus
 *  the first-page reads the views ask with, warmed and drained. */
async function warmSequence(): Promise<void> {
  await fetchLibrary();
  await fetchLibraryGallery();
  await fetchLists();
  await fetchListPreviews();
  await fetchList(listA);
  await fetchListCandidates(listA);
  await fetchList(listB);
  await fetchHistoryMonths();
  await fetchDiscovery(1, 50, "", false, false);
  await fetchEditions(1, 50, "", "all");
  await fetchVolumePage(cvId);
  await drain();
}

describe("P5: covered writes keep unrelated bodies", () => {
  it("creates two lists, stocks them, and warms the navigation sequence", async () => {
    expect(eventId).toBeGreaterThan(0);
    expect(issueA).toBeGreaterThan(0);
    expect(issueB).toBeGreaterThan(0);
    expect(issueC).toBeGreaterThan(0);

    const a = await createList(`P5 ${tag} A`);
    listA = a.id;
    touch("user_reading_list", listA);
    const b = await createList(`P5 ${tag} B`);
    listB = b.id;
    touch("user_reading_list", listB);
    await addIssueToList(listA, issueA);
    touch("user_reading_list_issue", listA, issueA);
    await addIssueToList(listA, issueB);
    touch("user_reading_list_issue", listA, issueB);
    await addIssueToList(listB, issueA);
    touch("user_reading_list_issue", listB, issueA);

    const gallery = await fetchLibraryGallery();
    cvId = gallery.volumes[0].cv_volume_id;
    expect(cvId).toBeGreaterThan(0);

    await warmSequence();
    for (const path of warmedPaths()) {
      expect(isCached(apiUrl(path)), path).toBe(true);
    }
  }, 240_000);

  it("a create and a delete forget the summaries and the Library, and keep every other body", async () => {
    await warmSequence();

    const c = await createList(`P5 ${tag} C`);
    const listC = c.id;
    touch("user_reading_list", listC);
    for (const path of ["/lists", "/lists/previews", "/library", "/library/gallery"]) {
      expect(isCached(apiUrl(path)), path).toBe(false);
    }
    for (const path of [...unrelatedPaths(), `/lists/${listA}`, `/lists/${listA}/candidates`]) {
      expect(isCached(apiUrl(path)), path).toBe(true);
    }
    // The next summary read is fresh: the new list is in it.
    expect((await fetchLists()).some((l) => l.id === listC)).toBe(true);
    await drain();

    await deleteList(listC);
    for (const path of ["/lists", "/lists/previews", "/library", "/library/gallery"]) {
      expect(isCached(apiUrl(path)), path).toBe(false);
    }
    for (const path of [...unrelatedPaths(), `/lists/${listA}`]) {
      expect(isCached(apiUrl(path)), path).toBe(true);
    }
    await drain();
  }, 240_000);

  it("a notification read and a dismiss keep every cached body, and the count stays fresh", async () => {
    await warmSequence();
    const before = (await fetchUnreadCount()).unread_count;

    await markNotificationRead(eventId);
    for (const path of warmedPaths()) {
      expect(isCached(apiUrl(path)), path).toBe(true);
    }
    // The affected data is never cached, so it is fresh by construction.
    expect((await fetchUnreadCount()).unread_count).toBe(before - 1);
    const stream = await fetchNotifications();
    expect(stream.events.find((e) => e.id === eventId)?.read_at).not.toBeNull();

    // A hover prefetch of a retained URL sends nothing at all.
    recorded.length = 0;
    intent(() => fetchHistoryMonths());
    intent(() => fetchDiscovery(1, 50, "", false, false));
    intent(() => fetchEditions(1, 50, "", "all"));
    intent(() => fetchListPreviews());
    intent(() => fetchVolumePage(cvId));
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(recorded.length).toBe(0);

    await dismissNotification(eventId);
    for (const path of warmedPaths()) {
      expect(isCached(apiUrl(path)), path).toBe(true);
    }
    expect((await fetchUnreadCount()).unread_count).toBe(before - 1);
    expect((await fetchNotifications()).events.some((e) => e.id === eventId)).toBe(false);
    await drain();
  }, 240_000);

  it("a rename forgets the list reads and the Library, and keeps the rest", async () => {
    await warmSequence();
    const renamed = `P5 ${tag} A renamed`;
    await renameList(listA, renamed);

    for (const path of affectedPaths()) {
      expect(isCached(apiUrl(path)), path).toBe(false);
    }
    for (const path of unrelatedPaths()) {
      expect(isCached(apiUrl(path)), path).toBe(true);
    }

    // Every affected read is fresh on the next ask.
    expect((await fetchLists()).find((l) => l.id === listA)?.name).toBe(renamed);
    expect((await fetchListPreviews()).find((l) => l.id === listA)?.name).toBe(renamed);
    expect((await fetchList(listA)).name).toBe(renamed);
    expect((await fetchLibraryGallery()).lists.find((l) => l.id === listA)?.name).toBe(renamed);
    expect((await fetchLibrary()).lists.find((l) => l.id === listA)?.name).toBe(renamed);
    await drain();

    // The retained bodies still answer a prefetch with nothing.
    recorded.length = 0;
    intent(() => fetchList(listB));
    intent(() => fetchHistoryMonths());
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(recorded.length).toBe(0);
  }, 240_000);

  it("add, remove, reorder and group edits refresh the detail and keep the rest", async () => {
    // Add: the detail, the summary and the Library counts move; the rest stays.
    await warmSequence();
    await addIssueToList(listA, issueC);
    touch("user_reading_list_issue", listA, issueC);
    expect(isCached(apiUrl(`/lists/${listA}`))).toBe(false);
    expect(isCached(apiUrl("/lists"))).toBe(false);
    expect(isCached(apiUrl("/library/gallery"))).toBe(false);
    expect(isCached(apiUrl(`/lists/${listB}`))).toBe(true);
    expect(isCached(apiUrl("/history/months"))).toBe(true);
    let detail = await fetchList(listA);
    expect(detail.issues.map((i) => i.canonical_issue_id)).toEqual([issueA, issueB, issueC]);
    expect((await fetchLists()).find((l) => l.id === listA)?.issue_count).toBe(3);
    await drain();

    // Remove.
    await warmSequence();
    await removeIssueFromList(listA, issueC);
    expect(isCached(apiUrl(`/lists/${listA}`))).toBe(false);
    expect(isCached(apiUrl(`/lists/${listB}`))).toBe(true);
    detail = await fetchList(listA);
    expect(detail.issues.map((i) => i.canonical_issue_id)).toEqual([issueA, issueB]);
    await drain();

    // Reorder.
    await warmSequence();
    await reorderList(listA, [issueB, issueA]);
    expect(isCached(apiUrl(`/lists/${listA}`))).toBe(false);
    detail = await fetchList(listA);
    expect(detail.issues.map((i) => i.canonical_issue_id)).toEqual([issueB, issueA]);
    await drain();

    // Group: create over both entries, take one out, rename, delete.
    await warmSequence();
    const grouped = await createListGroup(listA, `P5 ${tag} group`, [issueA, issueB]);
    const groupId = grouped.groups[0].id;
    touch("user_reading_list_group", groupId);
    expect(isCached(apiUrl(`/lists/${listA}`))).toBe(false);
    detail = await fetchList(listA);
    expect(detail.groups.map((g) => g.name)).toEqual([`P5 ${tag} group`]);
    expect(detail.issues.find((i) => i.canonical_issue_id === issueA)?.group_id).toBe(groupId);
    await drain();

    await warmSequence();
    await moveListGroupMembers(listA, null, [issueA]);
    detail = await fetchList(listA);
    expect(detail.issues.find((i) => i.canonical_issue_id === issueA)?.group_id).toBeNull();
    expect(detail.issues.find((i) => i.canonical_issue_id === issueB)?.group_id).toBe(groupId);
    await drain();

    await renameListGroup(listA, groupId, `P5 ${tag} group renamed`);
    detail = await fetchList(listA);
    expect(detail.groups.map((g) => g.name)).toEqual([`P5 ${tag} group renamed`]);
    await drain();

    await deleteListGroup(listA, groupId);
    detail = await fetchList(listA);
    expect(detail.groups).toEqual([]);
    // Through every ordinary edit the unrelated bodies stayed.
    expect(isCached(apiUrl(`/lists/${listB}`))).toBe(true);
    expect(isCached(apiUrl("/history/months"))).toBe(true);
    await drain();
  }, 300_000);
});

describe("P5: D73 applies per key", () => {
  it("an unrelated in-flight read is still joined and is not retried", async () => {
    requireEnv(apiBase, "LONGBOX_API_BASE");
    clear();
    recorded.length = 0;

    let releaseHold = () => {};
    const until = new Promise<void>((resolve) => {
      releaseHold = resolve;
    });
    gate = { match: "/history/months", until, release: releaseHold };
    const slow = fetchHistoryMonths();
    await wait(() => expect(countPath("/history/months")).toBe(1));

    // The write lands while the read's body is on its way.
    await markNotificationRead(eventId);

    // A second mount still joins the read on its way: no new request.
    const joiner = fetchHistoryMonths();
    expect(countPath("/history/months")).toBe(1);

    releaseHold();
    await slow;
    await joiner;
    await drain();

    // No re-ask: the write never touched this key, so its generation held.
    expect(countPath("/history/months")).toBe(1);
    expect(isCached(apiUrl("/history/months"))).toBe(true);
  }, 240_000);

  it("an affected in-flight read is not joined, re-asks once, and delivers the post-write body", async () => {
    clear();
    recorded.length = 0;

    let releaseHold = () => {};
    const until = new Promise<void>((resolve) => {
      releaseHold = resolve;
    });
    gate = { match: `/lists/${listA}`, until, release: releaseHold };
    const slow = fetchList(listA);
    await wait(() => expect(countPath(`/lists/${listA}`)).toBe(1));

    // The edit lands while the detail read's body is on its way.
    await addIssueToList(listA, issueC);
    touch("user_reading_list_issue", listA, issueC);

    // A new read must not join the pre-write request: it sends its own.
    const fresh = fetchList(listA);
    expect(countPath(`/lists/${listA}`)).toBe(2);

    releaseHold();
    const slowBody = await slow;
    const freshBody = await fresh;
    await drain();

    // The held read re-asked exactly once (D73), and both bodies are post-write.
    expect(countPath(`/lists/${listA}`)).toBe(3);
    expect(slowBody.issues.map((i) => i.canonical_issue_id)).toContain(issueC);
    expect(freshBody.issues.map((i) => i.canonical_issue_id)).toContain(issueC);
    expect(isCached(apiUrl(`/lists/${listA}`))).toBe(true);

    // Leave the list as the story expects it.
    await removeIssueFromList(listA, issueC);
    await drain();
  }, 240_000);

  it("a failed write changes nothing", async () => {
    await warmSequence();
    recorded.length = 0;

    await expect(markNotificationRead(999_999_999)).rejects.toThrow();
    await expect(addIssueToList(listA, 999_999_999)).rejects.toThrow();
    await expect(reorderList(listA, [999_999_999])).rejects.toThrow();

    // Every warmed body is still there: a failure invalidates nothing.
    for (const path of warmedPaths()) {
      expect(isCached(apiUrl(path)), path).toBe(true);
    }
    await drain();
  }, 240_000);
});

describe("P5: session changes keep the full reset", () => {
  it("opening and closing a session still empties the store", async () => {
    await warmSequence();
    expect(size()).toBeGreaterThan(0);

    await openSession(requireEnv(secret, "LONGBOX_TEST_SECRET"));
    expect(size()).toBe(0);
    for (const path of warmedPaths()) {
      expect(isCached(apiUrl(path)), path).toBe(false);
    }

    await fetchHistoryMonths();
    await fetchLists();
    await drain();
    expect(size()).toBeGreaterThan(0);

    await closeSession();
    expect(size()).toBe(0);

    // Leave a working credential for the tests that follow.
    await openSession(requireEnv(secret, "LONGBOX_TEST_SECRET"));
    await drain();
  }, 240_000);
});

describe("P5: the measurement", () => {
  it("counts retained responses, avoided intent requests and ordinary revalidation separately", async () => {
    await warmSequence();
    const warmed = warmedPaths().length;
    const unrelated = unrelatedPaths().length;
    const affected = affectedPaths().length;

    // A retained response is served without a round trip: hold the revalidate
    // behind the gate and watch the read resolve anyway.
    await markNotificationRead(eventId);
    await drain();
    const retainedAfterNotification = warmedPaths().filter((path) =>
      isCached(apiUrl(path)),
    ).length;

    let releaseHold = () => {};
    const until = new Promise<void>((resolve) => {
      releaseHold = resolve;
    });
    gate = { match: "/history/months", until, release: releaseHold };
    let resolved = false;
    const served = fetchHistoryMonths().then((body) => {
      resolved = true;
      return body;
    });
    await new Promise((resolve) => setTimeout(resolve, 250));
    const servedWithoutRoundTrip = resolved;
    releaseHold();
    await served;
    await drain();

    // Avoided intent requests: intent over retained URLs sends nothing.
    recorded.length = 0;
    intent(() => fetchHistoryMonths());
    intent(() => fetchDiscovery(1, 50, "", false, false));
    intent(() => fetchEditions(1, 50, "", "all"));
    await new Promise((resolve) => setTimeout(resolve, 300));
    const avoidedIntentAfterNotification = recorded.length;

    // Ordinary revalidation is unchanged: one background refresh per re-read.
    recorded.length = 0;
    await fetchHistoryMonths();
    await fetchVolumePage(cvId);
    await fetchEditions(1, 50, "", "all");
    await drain();
    const ordinaryRevalidations = recorded.filter((c) => c.method === "GET").length;

    // A list edit retains only the unrelated bodies.
    await renameList(listA, `P5 ${tag} A measured`);
    await drain();
    const retainedAfterListEdit = warmedPaths().filter((path) =>
      isCached(apiUrl(path)),
    ).length;

    recorded.length = 0;
    intent(() => fetchList(listB));
    intent(() => fetchHistoryMonths());
    intent(() => fetchVolumePage(cvId));
    await new Promise((resolve) => setTimeout(resolve, 300));
    const avoidedIntentAfterListEdit = recorded.length;

    recorded.length = 0;
    await fetchLists();
    await fetchListPreviews();
    await fetchList(listA);
    await fetchListCandidates(listA);
    await fetchLibrary();
    await fetchLibraryGallery();
    await drain();
    const affectedRefetched = recorded.filter((c) => c.method === "GET").length;
    expect((await fetchLists()).find((l) => l.id === listA)?.name).toBe(`P5 ${tag} A measured`);

    const measure = {
      warmedCount: warmed,
      unrelatedCount: unrelated,
      affectedCount: affected,
      retainedAfterNotification,
      servedWithoutRoundTrip,
      avoidedIntentAfterNotification,
      ordinaryRevalidations,
      retainedAfterListEdit,
      avoidedIntentAfterListEdit,
      affectedRefetched,
    };
    process.stdout.write(`P5-MEASURE ${JSON.stringify(measure)}\n`);

    expect(retainedAfterNotification).toBe(warmed);
    expect(servedWithoutRoundTrip).toBe(true);
    expect(avoidedIntentAfterNotification).toBe(0);
    expect(ordinaryRevalidations).toBe(3);
    expect(retainedAfterListEdit).toBe(unrelated);
    expect(avoidedIntentAfterListEdit).toBe(0);
    expect(affectedRefetched).toBe(affected);
  }, 300_000);
});
