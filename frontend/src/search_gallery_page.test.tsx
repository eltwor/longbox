import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { pluralise } from "./lib/text";
import { requireEnv, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
/** A query whose whole `/search` answer is one row: the "1 result" proof. */
const singleQuery = process.env.LONGBOX_TEST_SINGLE_QUERY ?? "";
const singleName = process.env.LONGBOX_TEST_SINGLE_NAME ?? "";
/** A series with counts the row has to repeat, pluralised. */
const seriesName = process.env.LONGBOX_TEST_SERIES_NAME ?? "";
const seriesIssues = Number(process.env.LONGBOX_TEST_SERIES_ISSUES ?? "0");
const seriesRead = Number(process.env.LONGBOX_TEST_SERIES_READ ?? "0");
/** A creator reached by the query, with a read count of its own. */
const creatorQuery = process.env.LONGBOX_TEST_CREATOR_QUERY ?? "";
const creatorName = process.env.LONGBOX_TEST_CREATOR_NAME ?? "";
const creatorRead = Number(process.env.LONGBOX_TEST_CREATOR_READ ?? "0");

type Recorded = { method: string; url: string; status: number | null };
const recorded: Recorded[] = [];
const realFetch = globalThis.fetch.bind(globalThis);
/**
 * D74: a call is recorded when it is *issued*, and its status is filled in when the
 * answer arrives.
 *
 * The read route refreshes the characters' counts inside its own transaction, which is
 * a scan of `v_character_issue` — 2.4s alone, and longer while anything else is reading
 * the same view. The recorder used to push only after the response, so the write the
 * page had already made was invisible to the pin for those seconds, and the pin failed
 * on a request that was on its way the whole time.
 */

function element(root: HTMLElement, selector: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(selector);
  if (!found) throw new Error(`no element for ${selector}`);
  return found;
}

function panel(root: HTMLElement, name: string): HTMLElement {
  return element(root, `[data-view-panel="${name}"]`);
}

/** No database id, no source word, no sync field: the milestone's Done-check. */function assertNoSourceWords(root: HTMLElement) {
  const text = root.textContent ?? "";
  expect(text).not.toMatch(/\bgcd\b/i);
  expect(text).not.toMatch(/comicvine/i);
  expect(text).not.toMatch(/\bcv\s*\d/i);
  expect(text).not.toMatch(/\bgcd_/i);
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  // M27's gate is live: every call but /health carries this cookie.
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  recorded.length = 0;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    // D74: the record exists the moment the call does; the answer fills in its status.
    const call: Recorded = {
      url: String(input),
      method: init?.method ?? "GET",
      status: null,
    };
    recorded.push(call);
    const answered = (async () => {
      try {
        const response = await realFetch(input as RequestInfo, init);
        call.status = response.status;
        return response;
      } catch (reason) {
        call.status = -1;
        throw reason;
      }
    })();
    return answered;
  }) as typeof fetch;
});

afterEach(() => {
  cleanup();
  globalThis.fetch = realFetch;
});

describe("D10: Search against the real API", () => {
  it("shows no ids and pluralises every count", async () => {
    expect(singleQuery, "the driver must hand a one-result query").not.toBe("");
    const user = userEvent.setup();
    const library = await fetchLibrary();
    const view = render(<LibraryPage data={library} />);

    // D55: the pin this file exists for is "a page does not fetch on its own — only
    // on intent". So the phase is named: what the page has asked for before a single
    // pointer event, which the Python side reads and checks.
    console.log(`RENDER_REQUESTS ${JSON.stringify(recorded)}`);

    // --- Search ----------------------------------------------------------
    await user.click(screen.getByRole("link", { name: "Search" }));
    const search = await wait(() => panel(view.container, "search"));
    const input = await wait(() => element(search, "#search-filter") as HTMLInputElement);

    // D30: the page's one sentence is the Prose line role — serif, italic — not
    // a paragraph in the body face.
    const subtitle = element(search, '[data-component="PageHeader"] p');
    expect(subtitle.className).toContain("font-display");
    expect(subtitle.className).toContain("italic");
    expect(subtitle.className).toContain("text-muted");

    // A single-row answer says "1 result", never "1 results" — and the page
    // below shows the row whose name it names.
    await user.type(input, singleQuery);
    await wait(() =>
      expect(search.textContent).toMatch(
        new RegExp(`1 result for “${singleQuery}”`),
      ),
    );
    expect(search.textContent).not.toMatch(/1 results/);
    const onlyRow = await wait(() => {
      const rows = Array.from(
        search.querySelectorAll<HTMLElement>("[data-result-name]"),
      );
      if (rows.length !== 1) throw new Error(`expected one row, saw ${rows.length}`);
      return rows[0];
    });
    expect(onlyRow.textContent).toContain(singleName);
    assertNoSourceWords(search);

    // A series row repeats its own counts, pluralised, and carries a 40px cover
    // cell (pattern 1) whether or not there is an image.
    await user.clear(input);
    await user.type(input, seriesName);
    const seriesRow = await wait(() => {
      const found = Array.from(
        search.querySelectorAll<HTMLElement>("[data-series-result]"),
      ).find((row) => row.dataset.resultName === seriesName);
      if (!found) throw new Error(`${seriesName} is not in the series group`);
      return found;
    });
    expect(seriesRow.textContent).toContain(pluralise(seriesIssues, "issue"));
    expect(seriesRow.textContent).toContain(`${seriesRead} read`);
    const coverCell = seriesRow.firstElementChild as HTMLElement;
    // D197: search is the one list that is not a page — a query can match any number
    // of rows — so its covers keep the defer while every wall is eager.
    const searchCovers = Array.from(
      search.querySelectorAll<HTMLElement>("[data-fade-image]"),
    );
    if (searchCovers.length === 0) {
      throw new Error("no search cover to pin the lazy default on");
    }
    for (const deferred of searchCovers) {
      expect(deferred.getAttribute("loading")).toBe("lazy");
    }
    expect(coverCell.className).toContain("w-10");
    expect(coverCell.className).toContain("aspect-[450/691]");
    expect(coverCell.className).toContain("rounded-md");

    // D116 (d): two rows — the name on its own, the count under it. The name used to
    // be `truncate` beside a right-aligned count, so the one thing the result is about
    // was the one thing cut off.
    const title = seriesRow.querySelector<HTMLElement>("[data-result-title]")!;
    expect(title.textContent).toBe(seriesName);
    expect(title.className).toContain("break-words");
    expect(title.className).not.toContain("truncate");
    const seriesMeta = seriesRow.querySelector<HTMLElement>("[data-result-meta]")!;
    expect(seriesMeta.className).toContain("block");
    // One block holds both, so the count is the second line rather than a column.
    expect(title.parentElement).toBe(seriesMeta.parentElement);
    expect(title.parentElement?.className).toContain("flex-1");

    // D116 (a): the page's own gutter. DESIGN.md's Layout recipe is `px-6 py-8`; a
    // 360px column cannot spend 24px a side, so the phone gets 16px and the recipe
    // stands from `md`. D149: Mobile density makes the phone's block `py-5`.
    const main = view.container.querySelector<HTMLElement>("main")!;
    for (const name of ["px-4", "py-5", "md:px-6", "md:py-8", "@container"]) {
      expect(main.className, `the page shell has no ${name}`).toContain(name);
    }
    expect(main.className).not.toMatch(/(^| )px-6/);

    // A creator row answers with how much of the shelf that person wrote.
    await user.clear(input);
    await user.type(input, creatorQuery);
    const creatorRow = await wait(() => {
      const found = Array.from(
        search.querySelectorAll<HTMLElement>("[data-creator-result]"),
      ).find((row) => row.dataset.resultName === creatorName);
      if (!found) throw new Error(`${creatorName} is not in the creator group`);
      return found;
    });
    expect(creatorRow.textContent).toContain(`${creatorRead} read`);
    expect(creatorRow.textContent).not.toMatch(/\bgcd\b/i);
    assertNoSourceWords(search);

    // The search endpoint answered once per settled query, not per keystroke.
    const searches = recorded.filter((call) => call.url.includes("/search?"));
    expect(searches.length).toBeGreaterThan(0);
    expect(searches.length).toBeLessThanOrEqual(3);
    expect(searches.every((call) => call.status === 200)).toBe(true);

    console.log(`REQUESTS ${JSON.stringify(recorded)}`);
  }, 240_000);
});
