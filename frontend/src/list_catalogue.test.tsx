/**
 * D157, at step 1: the add flow searches the whole ComicVine catalogue, not only the
 * shelf.
 *
 * The owner's question was "how do I search for a volume in the add-issues menu — it's
 * not all of DC, is it?", and the answer was no: `GET /lists/{id}/candidates` matched
 * the shelf's 124 volume names and nothing else, and `/search` was local too. So step 1
 * now answers two groups — the shelf, then ComicVine's own volume search — and a row in
 * the second group carries the fetch that makes it addable.
 *
 * What this file pins, in the order the owner walks it:
 *
 * 1. an empty query is local only: no catalogue row, no "searching" line, and one
 *    request whose URL carries no `q` at all;
 * 2. the query is debounced: three keystrokes land as one request, for the settled
 *    term, not as three;
 * 3. the catalogue group is a second list under the shelf's, capped, each row saying
 *    `not on your shelf`;
 * 4. its button posts the volume page's own fetch — `/volumes/{id}/fetch`, never a
 *    second route — and on the answer the flow reloads step 1 and continues into step 2
 *    for the volume that now has a series, ending in the list's own bulk append;
 * 5. a fetch that leaves the volume without a series says so and stays in step 1,
 *    because the bulk routes name canonical series and a CV-only volume has none.
 *
 * **Where the stub sits.** Only `fetch` is replaced: the real `ListAddFlow`, the real
 * `api.ts`, the real route paths and response shapes. What the stub stands in for is the
 * server's *post-fetch* answer — the paired volume coming back in the shelf group — which
 * is the server's fact, decided by D144's pairing against the GCD dump. Reproducing that
 * verdict from a recorded ComicVine page is not possible without a real GCD series behind
 * it, so the walk from "fetched" to "added" is driven here and the pairing itself is
 * pinned where it lives (`tests/test_story_characters.py`, `tests/test_volume_pages.py`).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { setApiBaseUrl } from "./api";
import { ListAddFlow } from "./components/ui/ListAddFlow";

const LIST_ID = 7;
const SHELF_VOLUME = 501;
const CATALOGUE_VOLUME = 900001;
/** The canonical series the stub pretends the fetch paired the volume with. */
const PAIRED_SERIES = 4242;

type Call = { method: string; url: string; body: string | null };

/**
 * A transport that answers the flow's three routes and counts the calls, so a test can
 * say "one search" or "one fetch" as a number rather than as a hope.
 */
function server({ pairs = true }: { pairs?: boolean } = {}) {
  const calls: Call[] = [];
  let paired = false;

  const shelfRow = {
    canonical_series_id: PAIRED_SERIES,
    cv_volume_id: CATALOGUE_VOLUME,
    name: "Batman: Year One",
    start_year: 1988,
    cover_url: null,
    issue_count: 4,
    read_count: 3,
    in_list: 0,
  };

  const catalogueRows = Array.from({ length: 22 }, (_, index) => ({
    cv_volume_id: CATALOGUE_VOLUME + index,
    name: index === 0 ? "Batman: Year One" : `Batman: Oddity Vol. ${index}`,
    start_year: 1988 + index,
    publisher: "DC Comics",
    issue_count: 4 + index,
    cover_url: null,
    on_shelf: false,
  }));

  function json(body: unknown, status = 200) {
    const text = JSON.stringify(body);
    return {
      ok: status >= 200 && status < 300,
      status,
      json: async () => JSON.parse(text),
      text: async () => text,
    };
  }

  const fetchStub = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    calls.push({ method, url, body: (init?.body as string | undefined) ?? null });

    const path = url.replace(/^https?:\/\/[^/]+/, "");

    if (method === "POST" && path === `/volumes/${CATALOGUE_VOLUME}/fetch`) {
      // The volume page's own route. `pairs` decides which of the route's two real
      // answers comes back: a volume the matcher settled, or a CV-only one.
      paired = pairs;
      return json({
        planned_calls: 1,
        queued: true,
        reason: null,
        pairing: {
          cv_volume_id: CATALOGUE_VOLUME,
          decision: pairs ? "paired" : "unmatched",
          paired: pairs,
          reason: pairs
            ? "name and year agree"
            : "no GCD series scores close enough",
          gcd_series_id: pairs ? 7321 : null,
          gcd_series_name: pairs ? "Batman: Year One" : null,
          candidates: [],
        },
      });
    }

    if (method === "GET" && path.split("?")[0] === `/lists/${LIST_ID}/candidates`) {
      // The route's shape: shelf always, catalogue only for a non-empty term, and never
      // more than CATALOGUE_LIMIT rows. The cap is the server's (`CATALOGUE_LIMIT` in
      // `api/library.py`, pinned by `tests/test_list_catalogue.py`); the stub serves what
      // the route would serve so the pane is pinned against a real answer.
      const term = new URL(url).searchParams.get("q") ?? "";
      return json({
        shelf: [
          {
            canonical_series_id: SHELF_VOLUME,
            cv_volume_id: 796,
            name: "Batman",
            start_year: 1940,
            cover_url: null,
            issue_count: 713,
            read_count: 700,
            in_list: 2,
          },
          ...(paired ? [shelfRow] : []),
        ],
        // D168: the third group is local data, so the route always carries it.
        editions: [],
        catalogue: term ? catalogueRows.slice(0, 20) : [],
      });
    }

    if (method === "GET" && path === `/lists/${LIST_ID}/series/${PAIRED_SERIES}/issues`) {
      return json([
        {
          canonical_issue_id: 11,
          issue_number: "1",
          year: "1988",
          read: false,
          in_list: false,
        },
        {
          canonical_issue_id: 12,
          issue_number: "2",
          year: "1988",
          read: false,
          in_list: false,
        },
      ]);
    }

    if (method === "POST" && path === `/lists/${LIST_ID}/series/${PAIRED_SERIES}/all`) {
      return json({
        list_id: LIST_ID,
        added: 2,
        skipped: 0,
        positions: [1, 2],
      });
    }

    throw new Error(`the stub has no answer for ${method} ${path}`);
  });

  vi.stubGlobal("fetch", fetchStub);
  return { calls, fetch: fetchStub };
}

function flow(overrides: Partial<Parameters<typeof ListAddFlow>[0]> = {}) {
  const props = {
    listId: LIST_ID,
    listName: "Gotham Read",
    busy: false,
    onAdded: vi.fn(async () => undefined),
    onNotice: vi.fn(),
    ...overrides,
  };
  const view = render(<ListAddFlow {...props} />);
  return { view, props };
}

/** The search box, once step 1 has settled. */
async function searchBox(): Promise<HTMLElement> {
  return waitFor(() => {
    const box = document.querySelector<HTMLElement>("[data-add-volume-search]");
    if (!box) throw new Error("step 1's search box is not drawn");
    return box;
  });
}

beforeEach(() => {
  setApiBaseUrl("http://api.invalid");
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("D157: step 1 searches the catalogue", () => {
  it("asks the shelf alone while the box is empty, and says nothing about ComicVine", async () => {
    const stub = server();
    flow();
    await waitFor(() => {
      expect(document.querySelectorAll("[data-add-candidate]").length).toBeGreaterThan(0);
    });

    const asked = stub.calls.filter((call) => call.url.includes("/candidates"));
    expect(asked).toHaveLength(1);
    expect(asked[0].url).not.toContain("q=");
    expect(document.querySelector("[data-add-catalogue]")).toBeNull();
    expect(document.querySelector("[data-add-searching]")).toBeNull();
  });

  it("debounces the typing into one search, for the settled term", async () => {
    const stub = server();
    const { view } = flow();
    const user = userEvent.setup();
    const box = await searchBox();

    await user.type(box, "batman");

    await waitFor(() => {
      expect(document.querySelectorAll("[data-add-catalogue-row]").length).toBeGreaterThan(0);
    });

    const searches = stub.calls.filter(
      (call) => call.url.includes("/candidates") && call.url.includes("q="),
    );
    // Six keystrokes, one call: the 300ms timer is reset by the effect's cleanup, so
    // only the settled value is ever asked of ComicVine.
    expect(searches).toHaveLength(1);
    expect(decodeURIComponent(searches[0].url)).toContain("q=batman");
    expect(view.container.querySelector("[data-add-searching]")).toBeNull();
  });

  it("draws the catalogue as its own group: capped, labelled, and below the shelf", async () => {
    server();
    const { view } = flow();
    const user = userEvent.setup();
    await user.type(await searchBox(), "batman");

    await waitFor(() => {
      expect(view.container.querySelector("[data-add-catalogue]")).not.toBeNull();
    });

    const rows = Array.from(
      view.container.querySelectorAll<HTMLElement>("[data-add-catalogue-row]"),
    );
    // Twenty-two came back from the stub, over the route's own cap: the page draws
    // twenty and the other two are not drawn at all.
    expect(rows).toHaveLength(20);
    expect(rows[0].querySelector("[data-add-catalogue-name]")?.textContent).toBe(
      "Batman: Year One",
    );
    expect(rows[0].querySelector("[data-add-catalogue-label]")?.textContent).toBe(
      "not on your shelf",
    );
    expect(rows[0].querySelector("[data-add-catalogue-fetch]")).not.toBeNull();

    // The shelf's group is still above it, unchanged: the catalogue is an addition to
    // step 1's answer, not a replacement for it.
    const shelf = view.container.querySelector("[data-add-volumes]");
    expect(shelf).not.toBeNull();
    expect(
      (shelf as HTMLElement).compareDocumentPosition(
        view.container.querySelector("[data-add-catalogue]") as HTMLElement,
      ) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it("fetches the row through the volume page's route, then continues into step 2 and adds", async () => {
    const stub = server();
    const { view, props } = flow();
    const user = userEvent.setup();
    await user.type(await searchBox(), "batman");

    await waitFor(() => {
      expect(view.container.querySelector("[data-add-catalogue-row]")).not.toBeNull();
    });
    await user.click(
      view.container.querySelector(
        `[data-add-catalogue-fetch="${CATALOGUE_VOLUME}"]`,
      ) as HTMLElement,
    );

    // Step 2, addressed by the series the pairing gave the volume.
    await waitFor(() => {
      expect(view.container.querySelector('[data-list-add-step="volume"]')).not.toBeNull();
    });
    expect(view.container.querySelector("[data-add-title]")?.textContent).toBe(
      "Batman: Year One",
    );

    const fetched = stub.calls.filter((call) => call.method === "POST");
    expect(fetched).toHaveLength(1);
    expect(new URL(fetched[0].url).pathname).toBe(`/volumes/${CATALOGUE_VOLUME}/fetch`);

    await user.click(view.container.querySelector("[data-add-submit]") as HTMLElement);

    await waitFor(() => {
      expect(props.onNotice).toHaveBeenCalledWith("added 2, skipped 0");
    });
    const writes = stub.calls.filter(
      (call) => call.method === "POST" && call.url.includes("/series/"),
    );
    expect(writes).toHaveLength(1);
    expect(new URL(writes[0].url).pathname).toBe(
      `/lists/${LIST_ID}/series/${PAIRED_SERIES}/all`,
    );
    // Back at step 1, with the fetched volume now a shelf row and no catalogue under it.
    await waitFor(() => {
      expect(view.container.querySelector('[data-list-add-step="volumes"]')).not.toBeNull();
    });
    expect(props.onAdded).toHaveBeenCalled();
  });

  it("turns a volume the fetch route does not know into a notice, not a fault", async () => {
    // A whole-catalogue search can name a volume outside the DC catalogue, and the fetch
    // route answers 404 for it. That is the shelf's edge, not a broken page.
    const stub = server();
    vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input).replace(/^https?:\/\/[^/]+/, "");
      const method = (init?.method ?? "GET").toUpperCase();
      const text = (body: unknown, status = 200) => ({
        ok: status < 300,
        status,
        json: async () => JSON.parse(JSON.stringify(body)),
        text: async () => JSON.stringify(body),
      });
      if (method === "POST" && path === `/volumes/${CATALOGUE_VOLUME}/fetch`) {
        return text({ detail: "unknown volume" }, 404);
      }
      return text({
        shelf: [],
        editions: [],
        catalogue: [
          {
            cv_volume_id: CATALOGUE_VOLUME,
            name: "Some Marvel Volume",
            start_year: 2001,
            publisher: "Marvel",
            issue_count: 6,
            cover_url: null,
            on_shelf: false,
          },
        ],
      });
    });

    const { view } = flow();
    const user = userEvent.setup();
    await waitFor(() => {
      expect(view.container.querySelector("[data-add-volume-search]")).not.toBeNull();
    });
    await user.type(
      view.container.querySelector("[data-add-volume-search]") as HTMLElement,
      "batman",
    );
    await waitFor(() => {
      expect(view.container.querySelector("[data-add-catalogue-row]")).not.toBeNull();
    });
    await user.click(
      view.container.querySelector(
        `[data-add-catalogue-fetch="${CATALOGUE_VOLUME}"]`,
      ) as HTMLElement,
    );

    await waitFor(() => {
      const notice = view.container.querySelector("[data-add-catalogue-notice]");
      expect(notice?.textContent ?? "").toContain("not in the DC catalogue");
    });
    expect(view.container.querySelector("[data-add-error]")).toBeNull();
    expect(stub.calls).toHaveLength(0);
  });

  it("says so when the fetch leaves the volume without a series", async () => {
    // The same flow against the route's other real answer: a volume fetched and still
    // unpaired. Nothing local addresses its run, so step 2 must not open empty.
    const stub = server({ pairs: false });
    const { view } = flow();
    const user = userEvent.setup();
    await waitFor(() => {
      expect(view.container.querySelector("[data-add-volume-search]")).not.toBeNull();
    });
    await user.type(
      view.container.querySelector("[data-add-volume-search]") as HTMLElement,
      "batman",
    );
    await waitFor(() => {
      expect(view.container.querySelector("[data-add-catalogue-row]")).not.toBeNull();
    });
    await user.click(
      view.container.querySelector(
        `[data-add-catalogue-fetch="${CATALOGUE_VOLUME}"]`,
      ) as HTMLElement,
    );

    await waitFor(() => {
      const notice = view.container.querySelector("[data-add-catalogue-notice]");
      expect(notice?.textContent ?? "").toContain("no series yet");
    });
    expect(stub.calls.some((call) => call.method === "POST")).toBe(true);
    expect(view.container.querySelector('[data-list-add-step="volume"]')).toBeNull();
  });
});
