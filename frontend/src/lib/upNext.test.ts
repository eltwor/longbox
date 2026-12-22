/**
 * R4: pure rules for Up next.
 *
 * The page's ordering is borrowed from three existing places — the wall's
 * `orderVolumes`, the server's list order / stored `position`, and the R2
 * notification stream — so these cases pin what "borrowed" means: the 12 cap,
 * the tie-breaks and nulls last, the six list cap, the preview row's
 * empty/caught-up/issue states, read events staying while dismissed ones
 * hide, and plain mono issue numbers.
 */
import { describe, expect, it } from "vitest";

import type {
  GalleryVolume,
  ListSummary,
  NotificationEvent,
} from "../api";
import {
  ALL_LISTS_HREF,
  CONTINUE_LIMIT,
  LIST_LIMIT,
  continueReading,
  eventDate,
  listHref,
  listRowState,
  listUnfinished,
  releaseIssueNumbers,
  visibleLists,
  visibleReleases,
} from "./upNext";

function volume(over: Partial<GalleryVolume> & { name: string }): GalleryVolume {
  return {
    canonical_series_id: 1,
    cv_volume_id: 1000,
    start_year: 2000,
    cover_url: null,
    tint: null,
    issue_count: 10,
    read_count: 1,
    reading: true,
    in_reading: true,
    to_read: false,
    favourite: false,
    finished: false,
    caught_up: false,
    partial: false,
    ongoing: false,
    tags: [],
    last_read: "2026-11-01",
    next_release: { date: null, source: "none" },
    ...over,
  };
}

function summary(over: Partial<ListSummary> & { id: number; name: string }): ListSummary {
  return {
    issue_count: 2,
    read_count: 0,
    created_at: "2026-12-01T00:00:00Z",
    ...over,
  };
}

function event(
  over: Partial<NotificationEvent> & { id: number },
): NotificationEvent {
  return {
    kind: "new_issues",
    cv_volume_id: 1000 + over.id,
    canonical_series_id: null,
    payload: {
      cv_volume_id: 1000 + over.id,
      volume_name: `Volume ${over.id}`,
      canonical_series_id: null,
      new_issues: [{ cv_issue_id: 9000 + over.id, issue_number: "1" }],
    },
    created_at: "2026-12-19T12:00:00Z",
    read_at: null,
    dismissed_at: null,
    unread: true,
    ...over,
  };
}

describe("R4: Continue reading selection", () => {
  it("caps derived in_reading volumes at 12 and drops every other status", () => {
    expect(CONTINUE_LIMIT).toBe(12);
    const volumes: GalleryVolume[] = [];
    for (let day = 1; day <= 15; day += 1) {
      volumes.push(
        volume({
          canonical_series_id: day,
          cv_volume_id: 1000 + day,
          name: `Reading ${String(day).padStart(2, "0")}`,
          last_read: `2026-11-${String(day).padStart(2, "0")}`,
        }),
      );
    }
    // Newer reads that are not derived in_reading must never take a slot.
    volumes.push(
      volume({
        canonical_series_id: 99,
        cv_volume_id: 1099,
        name: "Finished Newer",
        in_reading: false,
        finished: true,
        reading: false,
        last_read: "2026-12-01",
      }),
      volume({
        canonical_series_id: 98,
        cv_volume_id: 1098,
        name: "Partial Newer",
        in_reading: false,
        partial: true,
        reading: false,
        last_read: "2026-12-02",
      }),
    );

    const picked = continueReading(volumes);
    expect(picked).toHaveLength(12);
    expect(picked.map((entry) => entry.name)).toEqual([
      "Reading 15",
      "Reading 14",
      "Reading 13",
      "Reading 12",
      "Reading 11",
      "Reading 10",
      "Reading 09",
      "Reading 08",
      "Reading 07",
      "Reading 06",
      "Reading 05",
      "Reading 04",
    ]);
    expect(picked.every((entry) => entry.in_reading)).toBe(true);
  });

  it("keeps orderVolumes' tie-breaks and sinks nulls last", () => {
    const volumes = [
      volume({
        name: "Same Day",
        canonical_series_id: 5,
        last_read: null,
      }),
      volume({
        name: "Beta",
        canonical_series_id: 4,
        last_read: "2026-11-20",
      }),
      volume({
        name: "Alpha",
        canonical_series_id: 3,
        start_year: 2016,
        last_read: "2026-11-20",
      }),
      volume({
        name: "Alpha",
        canonical_series_id: 2,
        start_year: 1940,
        last_read: "2026-11-20",
      }),
      volume({
        name: "Alpha",
        canonical_series_id: 1,
        start_year: 1940,
        last_read: "2026-11-20",
      }),
      volume({
        name: "Oldest Read",
        canonical_series_id: 6,
        last_read: "2026-11-19",
      }),
      volume({
        name: "Never Read",
        canonical_series_id: 7,
        last_read: null,
      }),
    ];

    const picked = continueReading(volumes);
    expect(picked.map((entry) => entry.canonical_series_id)).toEqual([
      1, 2, 3, 4, 6, 7, 5,
    ]);
    // Nulls last, and the two null-last entries keep the alphabetical order.
    expect(picked.slice(-2).map((entry) => entry.name)).toEqual([
      "Never Read",
      "Same Day",
    ]);
  });
});

describe("R4: Reading lists rules", () => {
  it("keeps the server's summary order and takes at most 6 without re-sorting", () => {
    expect(LIST_LIMIT).toBe(6);
    const lists = [
      summary({ id: 8, name: "Zebra" }),
      summary({ id: 2, name: "Alpha" }),
      summary({ id: 7, name: "Yak" }),
      summary({ id: 4, name: "Delta" }),
      summary({ id: 1, name: "Omega" }),
      summary({ id: 6, name: "X-ray" }),
      summary({ id: 3, name: "Gamma" }),
      summary({ id: 5, name: "Epsilon" }),
    ];
    expect(visibleLists(lists).map((entry) => entry.id)).toEqual([
      8, 2, 7, 4, 1, 6,
    ]);
  });

  it("marks only read_count < issue_count as unfinished", () => {
    expect(listUnfinished({ read_count: 0, issue_count: 3 })).toBe(true);
    expect(listUnfinished({ read_count: 2, issue_count: 3 })).toBe(true);
    expect(listUnfinished({ read_count: 3, issue_count: 3 })).toBe(false);
    expect(listUnfinished({ read_count: 0, issue_count: 0 })).toBe(false);
  });

  it("prints an unfinished list's first unread issue from the preview", () => {
    const issue = {
      canonical_issue_id: 10,
      series_name: "Series",
      issue_number: "10",
      cover_url: "https://example.test/10.jpg",
    };
    expect(
      listRowState({ issue_count: 3, read_count: 1, first_unread: issue }),
    ).toEqual({ kind: "issue", issue });
  });

  it("maps the preview to empty, caught-up and issue rows", () => {
    // A finished list is caught up; an empty one says so; an unfinished list
    // with no first unread (the server found none) is caught up too.
    expect(
      listRowState({ issue_count: 2, read_count: 2, first_unread: null }),
    ).toEqual({ kind: "caught-up" });
    expect(
      listRowState({ issue_count: 0, read_count: 0, first_unread: null }),
    ).toEqual({ kind: "empty" });
    expect(
      listRowState({ issue_count: 3, read_count: 1, first_unread: null }),
    ).toEqual({ kind: "caught-up" });
  });

  it("builds the Library Lists-tab destinations", () => {
    expect(ALL_LISTS_HREF).toBe("#/library?tab=lists");
    expect(listHref(42)).toBe("#/library?tab=lists&list=42");
  });
});

describe("R4: New releases rules", () => {
  it("keeps read and unread events, hides dismissed ones, and preserves server order", () => {
    const events = [
      event({ id: 30, read_at: null, unread: true }),
      event({ id: 20, read_at: "2026-12-19T12:30:00Z", unread: false }),
      event({ id: 10, dismissed_at: "2026-12-19T12:40:00Z", unread: false }),
      event({
        id: 5,
        read_at: "2026-12-19T12:10:00Z",
        dismissed_at: "2026-12-19T12:50:00Z",
        unread: false,
      }),
    ];
    const visible = visibleReleases(events);
    expect(visible.map((entry) => entry.id)).toEqual([30, 20]);
    expect(visible.some((entry) => entry.unread)).toBe(true);
    expect(visible.some((entry) => !entry.unread)).toBe(true);
  });

  it("prints issue numbers as plain text, preserving decimals and letters", () => {
    expect(
      releaseIssueNumbers(
        event({
          id: 1,
          payload: {
            cv_volume_id: 1001,
            volume_name: "Volume",
            canonical_series_id: null,
            new_issues: [
              { cv_issue_id: 901, issue_number: "1" },
              { cv_issue_id: 902, issue_number: "23.1" },
              { cv_issue_id: 903, issue_number: "616a" },
            ],
          },
        }),
      ),
    ).toBe("#1, #23.1, #616a");
    expect(releaseIssueNumbers(event({ id: 2 }))).toBe("#1");
    expect(
      releaseIssueNumbers(
        event({
          id: 3,
          payload: {
            cv_volume_id: 1003,
            volume_name: "Volume",
            canonical_series_id: null,
            new_issues: [],
          },
        }),
      ),
    ).toBe("");
  });

  it("formats event dates in UTC as the inbox does", () => {
    expect(eventDate("2026-12-19T23:30:00Z")).toBe("19 Dec 2026");
    expect(eventDate("not a date")).toBe("not a date");
  });
});
