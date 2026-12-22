/**
 * A search result carries its URL (M29).
 *
 * The owner's report, from the Search tab: click a series in the results and the volume
 * page arrives while the address bar still says `#/search?q=...`, so there is nothing to
 * copy and Back has nowhere to go. The cause was local: `SearchView` kept the open target
 * in its own state and drew the opened page inline, so the one place in the app that
 * opens a thing without navigating was the search result.
 *
 * What this pins, one walk per group:
 *
 * 1. a plain click on a series result sets `#/volumes/<cv_volume_id>`;
 * 2. the same for a character (`#/characters/<id>`) and a creator (`#/creators/<id>`);
 * 3. a ctrl- or meta-click is left to the browser — the app does not prevent it and
 *    the address does not move in this tab;
 * 4. Browser Back returns to the results, query and all;
 * 5. the search itself still works: typing syncs `q` to `/search` and draws rows.
 *
 * **Where the stub sits.** Only `fetch` is replaced. The real `LibraryPage`, the real
 * `SearchView` and the real hash router are mounted, so the address the click writes is
 * the app's own. `/search` is answered with one row per group; everything a destination
 * would read is left in flight, because no walk here is about what the opened page says.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { setApiBaseUrl } from "./api";
import type { SearchResponse } from "./api";
import { LibraryPage } from "./LibraryPage";
import type { LibraryData } from "./types";

const VOLUME = 166619;
const SERIES = 12;
const CHARACTER = 42;
const CREATOR = 9;
const QUERY = "52";

const SHELF: LibraryData = { series: [], issues: [], lists: [] };

const RESULTS: SearchResponse = {
  series: [
    {
      canonical_series_id: SERIES,
      cv_volume_id: VOLUME,
      name: "52",
      issue_count: 52,
      read_count: 13,
      cover_url: null,
    },
  ],
  characters: [
    {
      canonical_character_id: CHARACTER,
      name: "Robin",
      disambiguation: "Damian Wayne",
      matched_alias: null,
    },
  ],
  creators: [
    {
      canonical_creator_id: CREATOR,
      name: "Mark Waid",
      matched_alias: null,
      cv_creator_id: null,
      gcd_creator_id: null,
      read_issues: 168,
    },
  ],
};

function json(body: unknown) {
  const text = JSON.stringify(body);
  return {
    ok: true,
    status: 200,
    json: async () => JSON.parse(text),
    text: async () => text,
  };
}

/** The queries `/search` was asked for, in order. */
let searched: string[] = [];

function stubServer(): void {
  searched = [];
  setApiBaseUrl("");
  globalThis.fetch = ((input: RequestInfo | URL) => {
    const url = String(input);
    if (url.split("?")[0] === "/search") {
      searched.push(new URL(url, "http://localhost").searchParams.get("q") ?? "");
      return Promise.resolve(json(RESULTS));
    }
    // An opened page's own reads stay in flight: this spec is about the address the
    // click writes, not about what the destination then prints.
    return new Promise(() => {});
  }) as typeof fetch;
}

/** Mount the app at an address, the way a bookmark or a reload does. */
function at(hash: string) {
  window.history.replaceState(null, "", `/index.html${hash}`);
  return render(<LibraryPage data={SHELF} />);
}

function row(selector: string): HTMLAnchorElement {
  const found = document.querySelector<HTMLAnchorElement>(selector);
  if (!found) throw new Error(`no result for ${selector}`);
  return found;
}

/** Wait for the search's own answer, so a click has something to click. */
async function results(): Promise<void> {
  await waitFor(
    () => {
      row(`[data-series-result="${SERIES}"]`);
      row(`[data-character-result="${CHARACTER}"]`);
      row(`[data-creator-result="${CREATOR}"]`);
    },
    { timeout: 10_000 },
  );
}

/** A click with a modifier held: the reader asking for a new tab. */
function modifiedClick(
  element: HTMLAnchorElement,
  modifier: "ctrlKey" | "metaKey",
): MouseEvent {
  const event = new MouseEvent("click", {
    bubbles: true,
    cancelable: true,
    button: 0,
    [modifier]: true,
  });
  element.dispatchEvent(event);
  return event;
}

beforeEach(() => {
  stubServer();
});

afterEach(() => {
  cleanup();
  window.history.replaceState(null, "", "/index.html#/library");
});

describe("a search result carries its URL", () => {
  it("opens a series at #/volumes/<cv_volume_id>", async () => {
    const user = userEvent.setup();
    at(`#/search?q=${QUERY}`);
    await results();
    expect(window.location.hash).toBe(`#/search?q=${QUERY}`);

    const series = row(`[data-series-result="${SERIES}"]`);
    expect(series.getAttribute("href")).toBe(`#/volumes/${VOLUME}`);
    await user.click(series);

    await waitFor(() => {
      expect(window.location.hash).toBe(`#/volumes/${VOLUME}`);
    });
  }, 30_000);

  it("opens a character at #/characters/<id>", async () => {
    const user = userEvent.setup();
    at(`#/search?q=${QUERY}`);
    await results();

    const character = row(`[data-character-result="${CHARACTER}"]`);
    expect(character.getAttribute("href")).toBe(`#/characters/${CHARACTER}`);
    await user.click(character);

    await waitFor(() => {
      expect(window.location.hash).toBe(`#/characters/${CHARACTER}`);
    });
  }, 30_000);

  it("opens a creator at #/creators/<id>", async () => {
    const user = userEvent.setup();
    at(`#/search?q=${QUERY}`);
    await results();

    const creator = row(`[data-creator-result="${CREATOR}"]`);
    expect(creator.getAttribute("href")).toBe(`#/creators/${CREATOR}`);
    await user.click(creator);

    await waitFor(() => {
      expect(window.location.hash).toBe(`#/creators/${CREATOR}`);
    });
  }, 30_000);

  it("leaves a ctrl- or meta-click to the browser", async () => {
    at(`#/search?q=${QUERY}`);
    await results();

    // The app does not take the click: no `preventDefault`, so the browser follows the
    // raw href — which in a real browser is the new tab the reader asked for.
    const ctrl = modifiedClick(row(`[data-series-result="${SERIES}"]`), "ctrlKey");
    expect(ctrl.defaultPrevented).toBe(false);
    expect(window.location.hash).toBe(`#/search?q=${QUERY}`);

    const meta = modifiedClick(
      row(`[data-character-result="${CHARACTER}"]`),
      "metaKey",
    );
    expect(meta.defaultPrevented).toBe(false);
    expect(window.location.hash).toBe(`#/search?q=${QUERY}`);

    // And the plain click on those same rows is still the app's, so the pair is not two
    // ways of saying "nothing happens".
    const plain = new MouseEvent("click", {
      bubbles: true,
      cancelable: true,
      button: 0,
    });
    row(`[data-creator-result="${CREATOR}"]`).dispatchEvent(plain);
    expect(plain.defaultPrevented).toBe(true);
    await waitFor(() => {
      expect(window.location.hash).toBe(`#/creators/${CREATOR}`);
    });
  }, 30_000);

  it("comes back to the results on Back", async () => {
    const user = userEvent.setup();
    at(`#/search?q=${QUERY}`);
    await results();

    await user.click(row(`[data-series-result="${SERIES}"]`));
    await waitFor(() => {
      expect(window.location.hash).toBe(`#/volumes/${VOLUME}`);
    });

    window.history.back();
    await waitFor(
      () => {
        expect(window.location.hash).toBe(`#/search?q=${QUERY}`);
        row(`[data-series-result="${SERIES}"]`);
      },
      { timeout: 10_000 },
    );
  }, 30_000);

  it("still searches: the typed query syncs and the rows arrive", async () => {
    const user = userEvent.setup();
    at("#/search");
    await waitFor(() => {
      document.querySelector("#search-filter");
    });
    expect(window.location.hash).toBe("#/search");

    await user.type(document.querySelector("#search-filter")!, QUERY);
    await waitFor(
      () => {
        expect(window.location.hash).toBe(`#/search?q=${QUERY}`);
        row(`[data-series-result="${SERIES}"]`);
      },
      { timeout: 10_000 },
    );
    // One read for the settled query, not one per keystroke.
    expect(searched).toEqual([QUERY]);
  }, 30_000);
});
