/**
 * D201, the page half: History's "Missing CV details (N)" fold — what it renders,
 * that it hides at zero, and that the button POSTs the re-check.
 *
 * Three behaviours, all provable in jsdom with the fetch layer answered by hand:
 *
 * - with two issues missing credit rows the section renders, titled with its
 *   count, one linked entry per issue saying what is missing and when it was read;
 * - the "Re-check on ComicVine" button POSTs `/reads/missing-cv/fetch` once, and
 *   when the pass ends the list is re-read — here to zero, so the section hides;
 * - a list that arrives empty renders no section at all.
 *
 * The months payload is empty on purpose: the section is the thing under test, and
 * an empty history keeps the render to the section and the empty state.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { cleanup, render, waitFor } from "@testing-library/react";

import userEvent from "@testing-library/user-event";

import { setApiBaseUrl, setSessionToken, type MissingCvPage } from "./api";

import { HistoryView } from "./HistoryView";

import { clear as clearCache } from "./lib/cache";
import { wait } from "./testUtils";

type Call = { method: string; path: string; status: number };

const calls: Call[] = [];

/** The missing-cv list the stub serves; the re-check flow empties it. */
let missingCv: MissingCvPage;

/** The fetch status the stub serves, in order: a running pass, then its end. */
let statusQueue: unknown[];

const TWO_MISSING: MissingCvPage = {
  count: 2,
  issues: [
    {
      canonical_issue_id: 11,
      cv_issue_id: 101,
      issue_number: "5",
      cv_volume_id: 900,
      volume_name: "Test Volume",
      read_at: "2026-11-26",
      missing_credits: true,
      missing_characters: true,
    },
    {
      canonical_issue_id: 12,
      cv_issue_id: 102,
      issue_number: "44",
      cv_volume_id: 901,
      volume_name: "Other Volume",
      read_at: "2026-11-25",
      missing_credits: true,
      missing_characters: false,
    },
  ],
};

function body(payload: unknown, status = 200) {
  return {
    ok: status < 300,
    status,
    json: async () => JSON.parse(JSON.stringify(payload)),
    text: async () => JSON.stringify(payload),
  };
}

function stubFetch() {
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input).replace(/^https?:\/\/[^/]+/, "");
    const method = (init?.method ?? "GET").toUpperCase();
    let response;
    if (method === "GET" && path === "/history/months") {
      response = body({ total_issues: 0, month_count: 0, months: [] });
    } else if (method === "GET" && path === "/reads/missing-cv") {
      response = body(missingCv);
    } else if (method === "POST" && path === "/reads/missing-cv/fetch") {
      response = body({ planned_calls: missingCv.count, queued: true, reason: null, fetched: 0 }, 202);
    } else if (method === "GET" && path === "/fetches/status") {
      response = body(statusQueue.length > 0 ? statusQueue.shift() : { current: null, last: null });
    } else {
      response = body({ detail: `unstubbed ${method} ${path}` }, 404);
    }
    calls.push({ method, path, status: response.status });
    return response;
  });
}

function element(root: HTMLElement, selector: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(selector);
  if (!found) throw new Error(`no element matching ${selector}`);
  return found;
}

beforeEach(() => {
  setApiBaseUrl("http://test.local");
  setSessionToken("d201-test-token");
  clearCache();
  calls.length = 0;
  missingCv = structuredClone(TWO_MISSING);
  statusQueue = [
    {
      current: {
        scope: "reads",
        label: "missing CV details",
        state: "running",
        total: 2,
        done: 1,
        fetched: 1,
        failed: 0,
        reason: null,
        started_at: "2026-12-02T00:00:00Z",
        finished_at: null,
      },
      last: null,
    },
    {
      current: null,
      last: {
        scope: "reads",
        label: "missing CV details",
        state: "done",
        total: 2,
        done: 2,
        fetched: 2,
        failed: 0,
        reason: null,
        started_at: "2026-12-02T00:00:00Z",
        finished_at: "2026-12-02T00:00:01Z",
      },
    },
  ];
  stubFetch();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  setSessionToken("");
  clearCache();
});

describe("D201: the Missing CV details section on History", () => {
  it("renders its count and one linked entry per issue, and the button posts the re-check", async () => {
    const user = userEvent.setup();
    const view = render(<HistoryView />);

    const section = await wait(() => element(view.container, "[data-missing-cv-section]"));
    expect(section.getAttribute("data-missing-cv-count")).toBe("2");
    expect(element(view.container, "[data-missing-cv-toggle]").textContent).toContain(
      "Missing CV details",
    );
    expect(element(view.container, "[data-missing-cv-toggle]").textContent).toContain("(2)");

    // Open the fold: the entries and the button are in the body.
    await user.click(element(view.container, "[data-missing-cv-toggle]"));
    await wait(() => {
      const entries = view.container.querySelectorAll("[data-missing-cv-entry]");
      if (entries.length !== 2) throw new Error(`expected 2 entries, got ${entries.length}`);
    });
    const first = element(view.container, '[data-missing-cv-entry="11"]');
    const link = first.querySelector<HTMLAnchorElement>("a");
    expect(link?.getAttribute("href")).toBe("#/issues/11");
    expect(link?.textContent).toBe("#5");
    expect(first.textContent).toContain("Test Volume");
    expect(first.textContent).toContain("no credits and characters");
    expect(first.textContent).toContain("Read 26 November 2026");
    const second = element(view.container, '[data-missing-cv-entry="12"]');
    expect(second.textContent).toContain("no credits");
    expect(second.textContent).not.toContain("characters");

    const button = element(view.container, "[data-missing-cv-fetch]");
    expect(button.textContent).toBe("Re-check on ComicVine");
    await user.click(button);

    // Exactly one POST to the re-check route, answered 202 with the plan.
    await wait(() => {
      const posted = calls.filter((call) => call.path === "/reads/missing-cv/fetch");
      if (posted.length !== 1) throw new Error("the re-check was not posted once");
      expect(posted[0]!.method).toBe("POST");
      expect(posted[0]!.status).toBe(202);
    });

    // The pass ends, the list is re-read — here to zero — and the section hides.
    missingCv = { count: 0, issues: [] };
    await wait(() => {
      if (view.container.querySelector("[data-missing-cv-section]") !== null) {
        throw new Error("the section did not hide at zero");
      }
    });
    const rereads = calls.filter(
      (call) => call.method === "GET" && call.path === "/reads/missing-cv",
    );
    expect(rereads.length).toBe(2);
    const toast = element(view.container, '[data-toast="success"]');
    expect(toast.textContent).toContain("Re-checked 2 of 2");
  });

  it("renders no section at all when nothing is missing", async () => {
    missingCv = { count: 0, issues: [] };
    const view = render(<HistoryView />);
    await wait(() => element(view.container, '[data-view-panel="history"]'));
    // Let the missing-cv read land.
    await wait(() => {
      const reads = calls.filter(
        (call) => call.method === "GET" && call.path === "/reads/missing-cv",
      );
      if (reads.length === 0) throw new Error("the missing-cv list was not read");
    });
    expect(view.container.querySelector("[data-missing-cv-section]")).toBeNull();
    expect(view.container.querySelector("[data-missing-cv-fetch]")).toBeNull();
  });
});
