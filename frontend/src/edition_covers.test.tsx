/**
 * D37's browser-shaped half: a book's cover, on the real page against a real server.
 *
 * Three assertions, in the order a reader makes them:
 *
 * - the volume page's edition card draws the book's first-issue cover when the owner
 *   has set nothing;
 * - the D18 editor over that card — the same component, told it is an edition —
 *   saves a pasted URL and the card takes it;
 * - Clear hands the card back to the first issue, and the row is gone.
 *
 * No fetch is stubbed: `LibraryPage` is the real page and every request goes to the
 * uvicorn process the driver started. The recorder only reads back what it saw.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setEditionCover, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { coverSrc as proxiedCover } from "./lib/covers";
import { at, recordFetch, recorded, requireEnv, stopRecording, wait } from "./testUtils";

const realFetch = globalThis.fetch.bind(globalThis);

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const volumeId = Number(process.env.LONGBOX_TEST_VOLUME ?? "0");
const editionId = Number(process.env.LONGBOX_TEST_EDITION ?? "0");
const editionName = process.env.LONGBOX_TEST_EDITION_NAME ?? "";
const fallback = process.env.LONGBOX_TEST_FALLBACK ?? "";
const custom = process.env.LONGBOX_TEST_CUSTOM ?? "";

//: D206: set only by the python test that seeds the book's one unfetched issue.
const missingIssue = Number(process.env.LONGBOX_TEST_MISSING_ISSUE ?? "0");
const missingTotal = Number(process.env.LONGBOX_TEST_MISSING_TOTAL ?? "0");

//: D203: the contents issue whose cover the click-to-set pin uses, and its raw URL.
const coverIssue = Number(process.env.LONGBOX_TEST_COVER_ISSUE ?? "0");
const coverUrl = process.env.LONGBOX_TEST_COVER_URL ?? "";

/** The card the volume page draws for this book. */
async function card(root: HTMLElement): Promise<HTMLElement> {
  return wait(() => {
    const found = root.querySelector<HTMLElement>(`[data-edition-card="${editionId}"]`);
    if (!found) throw new Error(`${editionName} is not in Collected in`);
    return found;
  });
}

/** Nothing this page does may name a ComicVine route: a cover is a local read. */
function comicvineRoutes(): string[] {
  const forbidden = ["/enrich", "/fetch", "/deep-fetch", "/refresh"];
  return recorded
    .map((call) => call.url.replace(apiBase ?? "", ""))
    .filter((url) => forbidden.some((path) => url.includes(path)));
}

function coverSrc(root: HTMLElement): string | null {
  return (
    root
      .querySelector(`[data-edition-card="${editionId}"] [data-volume-cover]`)
      ?.getAttribute("src") ?? null
  );
}

/** Open the book's editor and type the address into it. */
async function openEditor(
  root: HTMLElement,
  user: ReturnType<typeof userEvent.setup>,
): Promise<HTMLInputElement> {
  const button = (await card(root)).querySelector<HTMLElement>(
    '[data-cover-edit][data-cover-target="edition"]',
  )!;
  expect(button).not.toBeNull();
  await user.click(button);
  return wait(() => {
    const field = document.querySelector<HTMLInputElement>("#cover-url");
    if (!field) throw new Error("the editor never opened");
    return field;
  });
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  if (token) setSessionToken(token);
  recordFetch();
});

afterEach(() => {
  cleanup();
  stopRecording();
});

describe("a book's cover, against the real API", () => {
  it("draws the first issue, takes the owner's URL, and hands it back", async () => {
    const user = userEvent.setup();
    at(`#/volumes/${volumeId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const opened = await card(view.container);

    // --- the fallback: the book's first issue -----------------------------
    expect(opened.querySelector("[data-cover-edit]")).not.toBeNull();
    await wait(() => expect(coverSrc(view.container)).toBe(proxiedCover(fallback)));

    // --- Save: the owner's address, and the card takes it -----------------
    const field = await openEditor(view.container, user);
    await user.clear(field);
    await user.type(field, custom);
    await user.click(document.querySelector<HTMLElement>("[data-cover-save]")!);
    await wait(() => expect(coverSrc(view.container)).toBe(custom));
    const writes = recorded.filter(
      (call) => call.url === `${apiBase}/editions/${editionId}/cover`,
    );
    expect(writes.map((call) => [call.method, call.status])).toEqual([["PUT", 200]]);

    // --- Clear: back to the first issue, and the row goes -----------------
    const again = await openEditor(view.container, user);
    expect(again.value).toBe("");
    await user.click(document.querySelector<HTMLElement>("[data-cover-clear]")!);
    await wait(() => expect(coverSrc(view.container)).toBe(proxiedCover(fallback)));
    const cleared = recorded.filter(
      (call) => call.url === `${apiBase}/editions/${editionId}/cover`,
    );
    expect(cleared.map((call) => [call.method, call.status])).toEqual([
      ["PUT", 200],
      ["PUT", 200],
    ]);
    expect(
      cleared.every((call) => call.method === "PUT"),
      "the clear is the same route with a null body",
    ).toBe(true);
    expect(comicvineRoutes()).toEqual([]);
    console.log(
      `REQUESTS ${JSON.stringify(recorded.map((call) => `${call.method} ${call.url.replace(apiBase ?? "", "")}`))}`,
    );
  }, 240_000);

  it("draws the book's cover in its Editions pane", async () => {
    const user = userEvent.setup();
    at(`#/editions?ed=${editionId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const pane = await wait(() => {
      const found = view.container.querySelector<HTMLElement>("[data-edition-pane]");
      if (!found) throw new Error("the book did not open");
      return found;
    });
    const cover = await wait(() => {
      const found = pane.querySelector<HTMLElement>("[data-edition-cover]");
      if (!found) {
        // A book with neither a jacket nor a first cover draws the monogram
        // instead; the fixture has one, so this is a real failure.
        throw new Error("the pane drew no cover");
      }
      return found;
    });
    expect(cover.getAttribute("src")).toBe(proxiedCover(fallback));
    // The editor is over the pane's cover too, and it is the book's own.
    const button = pane.querySelector<HTMLElement>(
      '[data-cover-edit][data-cover-target="edition"]',
    )!;
    expect(button.getAttribute("data-cover-edit")).toBe(String(editionId));
    await user.click(button);
    await wait(() => expect(document.querySelector("#cover-url")).not.toBeNull());
    await user.keyboard("{Escape}");
    await wait(() =>
      expect(document.querySelector("#cover-url")).toBeNull(),
    );
    expect(comicvineRoutes()).toEqual([]);
  }, 240_000);

  it("D203: clicking a contents issue's cover sets it as the book's cover", async () => {
    expect(coverIssue).not.toBe(0);
    expect(coverUrl).not.toBe("");

    const user = userEvent.setup();
    at(`#/editions?ed=${editionId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const pane = await wait(() => {
      const found = view.container.querySelector<HTMLElement>("[data-edition-pane]");
      if (!found) throw new Error("the book did not open");
      return found;
    });
    // The pane starts on the fallback.
    await wait(() => {
      const cover = pane.querySelector<HTMLElement>("[data-edition-cover]");
      if (!cover) throw new Error("the pane drew no cover");
      if (cover.getAttribute("src") !== proxiedCover(fallback))
        throw new Error("the pane cover is not the fallback yet");
    });

    // The contents row's cover is a button; rows without a cover are not.
    const button = await wait(() => {
      const found = pane.querySelector<HTMLButtonElement>(
        `[data-set-cover="${coverIssue}"]`,
      );
      if (!found) throw new Error("the contents cover is not a button");
      return found;
    });
    expect(button.getAttribute("title")).toBe("Set as book cover");

    await user.click(button);

    // One PUT to the existing route, carrying the issue's raw cover_url.
    await wait(() => {
      const writes = recorded.filter(
        (call) =>
          call.url === `${apiBase}/editions/${editionId}/cover` && call.method === "PUT",
      );
      if (writes.length !== 1) throw new Error(`expected one PUT, got ${writes.length}`);
      expect(writes[0]!.status).toBe(200);
      expect(JSON.parse(writes[0]!.body ?? "{}")).toEqual({ cover_url: coverUrl });
    });

    // The pane re-read, so its own cover is the clicked issue's now.
    await wait(() => {
      const cover = pane.querySelector<HTMLElement>("[data-edition-cover]");
      if (!cover || cover.getAttribute("src") !== proxiedCover(coverUrl))
        throw new Error("the pane cover did not move to the clicked issue's");
    });

    // Hand the book back to the first issue, so the run leaves no row behind.
    // (The pane only re-reads on its own writes, so the clear is asserted on the
    // route's answer rather than the pane's pixels.)
    await setEditionCover(editionId, null);
    const state = (await (
      await realFetch(`${apiBase}/editions/${editionId}/cover`, {
        headers: { "X-Longbox-Token": token ?? "" },
      })
    ).json()) as { source: string };
    expect(state.source).toBe("none");
    expect(comicvineRoutes()).toEqual([]);
  }, 240_000);

  // D206 runs only when the python half seeded the book's one unfetched issue
  // (LONGBOX_TEST_MISSING_ISSUE); the plain full-file run skips it.
  it.runIf(missingIssue !== 0)(
    "D206: the pane counts missing CV data, marks the row, and the button fetches it",
    async () => {
      const user = userEvent.setup();
      at(`#/editions?ed=${editionId}`);
      const view = render(<LibraryPage data={await fetchLibrary()} />);
      const pane = await wait(() => {
        const found = view.container.querySelector<HTMLElement>("[data-edition-pane]");
        if (!found) throw new Error("the book did not open");
        return found;
      });

      // The header states the count, and exactly one row carries the marker+badge.
      const count = await wait(() => {
        const found = view.container.querySelector<HTMLElement>(
          "[data-missing-cv-count]",
        );
        if (!found) throw new Error("the missing-CV count did not render");
        return found;
      });
      expect(count.textContent).toBe(`1 of ${missingTotal} issues missing CV data`);
      const marked = await wait(() => {
        const rows = view.container.querySelectorAll<HTMLElement>(
          '[data-issue-missing="true"]',
        );
        if (rows.length !== 1) throw new Error(`expected 1 marked row, got ${rows.length}`);
        return rows;
      });
      expect(marked[0]!.querySelector('[data-missing-cv-badge="true"]')).not.toBeNull();
      expect(marked[0]!.getAttribute("data-contents-issue")).not.toBeNull();

      // One click: exactly one POST to the new route, answered 202 with the plan.
      const button = await wait(() => {
        const found = pane.querySelector<HTMLButtonElement>("[data-fetch-missing]");
        if (!found) throw new Error("the fetch button is missing");
        return found;
      });
      expect(button.textContent).toBe("Fetch missing on ComicVine");
      await user.click(button);
      await wait(() => {
        const posts = recorded.filter(
          (call) =>
            call.url === `${apiBase}/editions/${editionId}/fetch-missing` &&
            call.method === "POST",
        );
        if (posts.length !== 1) throw new Error(`expected one POST, got ${posts.length}`);
        expect(posts[0]!.status).toBe(202);
      });

      // The pass ends, the pane re-reads, and the count is gone (missing_cv 0).
      await wait(() => {
        if (view.container.querySelector("[data-missing-cv-count]"))
          throw new Error("the count did not clear after the pass");
        if (view.container.querySelector('[data-issue-missing="true"]'))
          throw new Error("a marker survived the pass");
      });
      // The only write was the queue POST — "fetch-missing" names no ComicVine
      // route (the pass replays from the server's recorded fixture).
      const writes = recorded.filter((call) => call.method !== "GET");
      expect(writes.map((call) => `${call.method} ${call.url.replace(apiBase ?? "", "")}`))
        .toEqual([`POST /editions/${editionId}/fetch-missing`]);
    },
    240_000,
  );
});
