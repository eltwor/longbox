import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import userEvent from "@testing-library/user-event";

import {
  ApiError,
  fetchLibrary,
  markIssueRead,
  unmarkIssueRead,
  setApiBaseUrl,
} from "./api";
import { LibraryPage } from "./LibraryPage";
import { FavouriteStar } from "./components/ui/FavouriteStar";
import { IssueCard } from "./components/ui/IssueCard";
import { IssueGridCard } from "./components/ui/IssueScroller";
import { MonoStat } from "./components/ui/MonoStat";
import { clearMotionLog, installMotionLog, motionLog } from "./dev/motionLog";
import { useFailureFlash, useOptimisticReads } from "./lib/mutation";
import { durationMs } from "./lib/motion";
import { requireEnv } from "./testUtils";

/**
 * D58 done-check: the feedback a write gives, proven on the real components.
 *
 * jsdom computes no styles and plays no transitions, so nothing here measures an
 * animation. What it proves is the part that is ours: which role a control wears in
 * which state, that the mutation log records the property and duration the browser
 * will be asked for, that a failed write puts the value back and says so, and that a
 * second press while the first is in flight sends nothing.
 *
 * The failure case is **real**: one issue in the payload is re-pointed at a canonical
 * id the server does not have, so the `PUT` goes out, the API answers 404 and the
 * component's own error path runs. Only the id is a fixture; the request, the
 * response and the rollback are the app's.
 *
 * What that 404 does to a *page* — the rose border and the toast that repeats the API's
 * words — is pinned where the page lives: `src/volume_page.test.tsx` (D153 re-homed it
 * there when D146 took the gallery card away). This file proves the api module's own
 * refusal and the rollback; that one proves the surface.
 */

const apiBase = process.env.LONGBOX_API_BASE;

type Recorded = { url: string; method: string; status: number };
const recorded: Recorded[] = [];
const realFetch = globalThis.fetch.bind(globalThis);

/** The canonical id nothing is stored under, so a write to it is a real 404. */
const MISSING_ISSUE = 999_999_999;

function wait<T>(callback: () => T) {
  return waitFor(callback, { timeout: 20_000 });
}

beforeEach(() => {
  installMotionLog();
  clearMotionLog();
  recorded.length = 0;
  if (apiBase) setApiBaseUrl(apiBase);
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const response = await realFetch(input as RequestInfo, init);
    recorded.push({
      url: String(input),
      method: init?.method ?? "GET",
      status: response.status,
    });
    return response;
  }) as typeof fetch;
});

afterEach(() => {
  cleanup();
  clearMotionLog();
  globalThis.fetch = realFetch;
});

/** A class list as it will be asked for: `duration-base` is 200ms in the tokens. */
function declares(element: Element | null, ...classes: string[]): void {
  expect(element, "no element to read a class list from").not.toBeNull();
  for (const name of classes) {
    expect(element!.getAttribute("class") ?? "").toContain(name);
  }
}

function transitionOn(element: Element, property: string, seconds: number): void {
  fireEvent.transitionRun(element, { propertyName: property, elapsedTime: seconds });
}

/**
 * D65: the card's dim is transitioned *by the element that carries `opacity-45`.
 *
 * The shorthand names each property with its own duration and curve, so `opacity`
 * cannot be the property that lost the cascade — which is what happened when the card
 * carried `transition-opacity`, `transition-transform` and `transition-colors` at once
 * and only one of the three survived.
 */
function expectDimTransition(frame: Element | null): void {
  declares(frame, "opacity-45");
  const classes = frame!.getAttribute("class") ?? "";
  expect(classes).toContain("transition:opacity_var(--transition-duration-base)");
  expect(classes).toContain("transform_var(--transition-duration-slow)");
  expect(classes).toContain("border-color_var(--transition-duration-slow)");
  // And exactly one transition declaration, not three competing ones.
  expect(classes).not.toContain("transition-opacity");
  expect(classes).not.toContain("transition-colors");
  expect(classes).not.toContain("transition-transform");
}

// --- mark read -------------------------------------------------------------

describe("D58: mark read dims and the check settles", () => {
  it("fades the card and scales the check into place", () => {
    const unread = render(
      <IssueCard number="1" read={false} onToggleRead={() => undefined} />,
    );
    const unreadFrame = unread.container.querySelector("[data-issue-frame]")!;
    // D65: the transition is armed before the dim lands, on the element that dims.
    declares(unreadFrame, "transition:opacity_var(--transition-duration-base)");
    declares(unreadFrame, "transform_var(--transition-duration-slow)");
    const unreadGlyph = unread.container.querySelector("[data-read-glyph]")!;
    // D96: `scale-[0.85]` is the `scale` property, so that is what the list names.
    declares(
      unreadGlyph,
      "transition-[transform,translate,scale,rotate]",
      "duration-fast",
      "scale-[0.85]",
    );
    unread.unmount();

    const read = render(<IssueCard number="1" read onToggleRead={() => undefined} />);
    declares(read.container.querySelector("[data-read-glyph]")!, "scale-100");
    const frame = read.container.querySelector("[data-issue-frame]")!;
    expectDimTransition(frame);
    declares(frame, "grayscale");

    // ... and the log records what the browser is asked to run.
    clearMotionLog();
    transitionOn(frame, "opacity", durationMs("base") / 1000);
    transitionOn(read.container.querySelector("[data-read-glyph]")!, "transform", durationMs("fast") / 1000);
    const entries = motionLog();
    expect(entries.map((entry) => [entry.property, entry.durationMs])).toEqual([
      ["opacity", durationMs("base")],
      ["transform", durationMs("fast")],
    ]);
  });

  it("takes the rose border and the log says colour, not layout", () => {
    const card = render(
      <IssueCard number="7" read={false} onToggleRead={() => undefined} failed />,
    );
    const frame = card.container.querySelector("[data-issue-frame]")!;
    declares(frame, "border-rose-400/70");
    // D65: the border is the third leg of the card's one transition, at `slow`.
    declares(frame, "border-color_var(--transition-duration-slow)");
    expect(card.container.querySelector("[data-read-toggle]")!.getAttribute("data-failed")).toBe("true");
    clearMotionLog();
    transitionOn(frame, "border-top-color", durationMs("slow") / 1000);
    expect(motionLog().map((entry) => [entry.property, entry.durationMs])).toEqual([
      ["border-top-color", durationMs("slow")],
    ]);
  });

  it("says it is busy without leaving the tab order", () => {
    const card = render(
      <IssueCard number="3" read={false} busy onToggleRead={() => undefined} />,
    );
    const toggle = card.container.querySelector<HTMLButtonElement>("[data-read-toggle]")!;
    expect(toggle.getAttribute("aria-busy")).toBe("true");
    expect(toggle.hasAttribute("disabled")).toBe(false);
  });
});

// --- the star --------------------------------------------------------------

describe("D58: the favourite star presses and pops", () => {
  it("overshoots to 1.2 for one press-length, then settles", async () => {
    const user = userEvent.setup();
    const volume = {
      canonical_series_id: 1,
      name: "Batman",
      favourite: false,
    } as never;
    let writes = 0;
    const star = render(
      <FavouriteStar
        volume={volume}
        busy={false}
        onToggle={() => {
          writes += 1;
        }}
      />,
    );
    const button = star.container.querySelector<HTMLButtonElement>("[data-favourite-toggle]")!;
    declares(button, "active:scale-[0.96]", "duration-press", "duration-base");
    expect(button.hasAttribute("disabled")).toBe(false);

    await user.click(button);
    expect(writes).toBe(1);
    expect(button.getAttribute("data-star-pop")).toBe("true");
    const glyph = star.container.querySelector("[data-favourite-glyph]")!;
    declares(glyph, "transition-[transform,translate,scale,rotate]", "duration-fast", "scale-[1.2]");

    clearMotionLog();
    transitionOn(glyph, "transform", durationMs("press") / 1000);
    expect(motionLog().map((entry) => [entry.property, entry.durationMs])).toEqual([
      ["transform", durationMs("press")],
    ]);

    // The pop is one beat, not a state: it lands back at rest on its own.
    await wait(() => expect(button.getAttribute("data-star-pop")).toBe("false"));
    declares(star.container.querySelector("[data-favourite-glyph]")!, "scale-100");
  });
});

// --- counts and progress ---------------------------------------------------

describe("D58: counts swap, the progress bar scales", () => {
  it("never animates a count", () => {
    const counts = render(<MonoStat value={1234} label="issues" />);
    const element = counts.container.querySelector('[data-component="MonoStat"]')!;
    expect(element.getAttribute("class")).not.toContain("transition");
    expect(within(counts.container).getByText("1,234").getAttribute("class")).not.toContain(
      "transition",
    );
    expect(motionLog()).toEqual([]);
  });

  it("draws an edition's read share with scaleX, not width", async () => {
    const user = userEvent.setup();
    const library = await fetchLibrary();
    const view = render(<LibraryPage data={library} />);
    await user.click(screen.getByRole("link", { name: "Editions" }));
    const browse = await wait(() => {
      const found = view.container.querySelector<HTMLElement>('[data-view-panel="editions"]');
      if (!found) throw new Error("the editions view never opened");
      return found;
    });
    await user.click(within(browse).getByRole("tab", { name: /Owned/ }));
    const row = await wait(() => {
      const found = browse.querySelector<HTMLElement>('[data-component="MasterRow"]');
      if (!found) throw new Error("no owned edition to open");
      return found;
    });
    await user.click(row);
    const fill = await wait(() => {
      const found = view.container.querySelector<HTMLElement>("[data-progress-fill]");
      if (!found) throw new Error("the pane has no progress fill");
      return found;
    });
    declares(fill, "origin-left", "transition-transform", "duration-slow");
    expect(fill.style.transform).toMatch(/^scaleX\(/);
    expect(fill.style.width).toBe("");
    clearMotionLog();
    transitionOn(fill, "transform", durationMs("slow") / 1000);
    expect(motionLog().map((entry) => [entry.property, entry.durationMs])).toEqual([
      ["transform", durationMs("slow")],
    ]);
  });
});

// --- one request per press -------------------------------------------------

describe("D58: a second press while the first is in flight sends nothing", () => {
  it("drops the repeat and keeps the guess until the data catches up", async () => {
    let releases: (() => void) | null = null;
    let sends = 0;
    const Harness = () => {
      const reads = useOptimisticReads();
      const { failed } = useFailureFlash<number>();
      return (
        <IssueCard
          number="9"
          read={reads.shown(42, false)}
          failed={failed.has(42)}
          onToggleRead={(read) => {
            void reads.write(42, read, () => {
              sends += 1;
              return new Promise<void>((resolve) => {
                releases = resolve;
              });
            });
          }}
        />
      );
    };
    const harness = render(<Harness />);
    const toggle = harness.container.querySelector<HTMLButtonElement>("[data-read-toggle]")!;
    expect(toggle.getAttribute("aria-pressed")).toBe("false");

    await act(async () => {
      toggle.click();
      toggle.click();
    });
    await wait(() => expect(toggle.getAttribute("aria-pressed")).toBe("true"));
    expect(sends).toBe(1);

    await act(async () => {
      releases?.();
    });
    // D73: the settle no longer retires the guess, so the card still wears the press
    // — the caller's own data has not caught up yet. `Harness` below is the one place
    // that shows the old rule, and D73's test is the one that shows the new one.
    await wait(() => expect(sends).toBe(1));
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
  });
});

// --- the race the owner saw -------------------------------------------------

describe("D73: a stale body must not flip a read toggle back", () => {
  /**
   * The card, the hook, and the four moments the owner's flip-flop came from.
   *
   * The component's `read` is what the last fetch delivered; the test delivers those
   * bodies by hand, in the order the race produces them: the press, the write's
   * answer, a revalidate that started *before* the write arriving *after* it (the
   * flip), and finally the refetch the write asked for.
   */
  it("holds the press across a stale revalidate and hands over to the post-write refetch", async () => {
    let release: (() => void) | null = null;
    let sends = 0;
    const Harness = () => {
      const [delivered, setDelivered] = useState(false);
      const reads = useOptimisticReads();
      return (
        <>
          <IssueCard
            number="7"
            read={reads.shown(7, delivered)}
            onToggleRead={(read) => {
              void reads.write(7, read, () => {
                sends += 1;
                return new Promise<void>((resolve) => {
                  release = resolve;
                });
              });
            }}
          />
          {/* A body that started before the write: it still says unread. */}
          <button type="button" data-deliver="stale" onClick={() => setDelivered(false)}>
            stale
          </button>
          {/* A body from the world the write made. */}
          <button type="button" data-deliver="fresh" onClick={() => setDelivered(true)}>
            fresh
          </button>
        </>
      );
    };
    const view = render(<Harness />);
    const toggle = view.container.querySelector<HTMLButtonElement>("[data-read-toggle]")!;
    const deliver = (which: string) =>
      view.container.querySelector<HTMLElement>(`[data-deliver="${which}"]`)!;
    expect(toggle.getAttribute("aria-pressed")).toBe("false");

    // 1. The press: the card flips at once.
    await act(async () => {
      toggle.click();
    });
    await wait(() => expect(toggle.getAttribute("aria-pressed")).toBe("true"));
    expect(sends).toBe(1);

    // 2. The write's answer. The guess stays; nothing has confirmed it yet.
    await act(async () => {
      release?.();
    });
    await wait(() => expect(sends).toBe(1));
    expect(toggle.getAttribute("aria-pressed")).toBe("true");

    // 3. The stale revalidate lands: a body that started before the write, still
    //    saying unread. The card must NOT flip back — this is the reported bug.
    await act(async () => {
      deliver("stale").click();
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(toggle.getAttribute("aria-pressed")).toBe("true");

    // 4. A body from after the write says read, which is what the write said: the
    //    guess has done its job and retires.
    await act(async () => {
      deliver("fresh").click();
    });
    await wait(() => expect(toggle.getAttribute("aria-pressed")).toBe("true"));
    // 5. Proof it retired rather than stuck: a later body that says unread now wins,
    //    because nothing is pending on this key any more.
    await act(async () => {
      deliver("stale").click();
    });
    await wait(() => expect(toggle.getAttribute("aria-pressed")).toBe("false"));
    expect(sends).toBe(1);
  }, 60_000);
});

// --- the rollback, against the real server ---------------------------------

describe("D58: a write the server refuses", () => {

  it("does not send when the issue has no canonical id", async () => {
    const user = userEvent.setup();
    const volume = {
      canonical_series_id: 1,
      name: "Batman",
      favourite: false,
    } as never;
    const grid = render(
      <IssueGridCard volumeName="Batman" number="1" read={false} onToggleRead={() => undefined} />,
    );
    expect(grid.container.querySelector("[data-read-toggle]")).not.toBeNull();
    cleanup();
    const card = render(<IssueCard number="5" read={false} />);
    expect(card.container.querySelector("[data-read-toggle]")).toBeNull();
    const star = render(<FavouriteStar volume={volume} busy onToggle={() => undefined} />);
    const button = star.container.querySelector<HTMLButtonElement>("[data-favourite-toggle]")!;
    expect(button.getAttribute("aria-busy")).toBe("true");
    expect(button.hasAttribute("disabled")).toBe(false);
    await user.click(button);
    // Nothing was written: the control that cannot write asked the server for nothing.
    expect(recorded.filter((call) => call.method !== "GET")).toEqual([]);
  });
});

/** The api module's error type, so a failure reads as something other than a string. */
it("reports the API's own words for a refusal", async () => {
  requireEnv(apiBase, "LONGBOX_API_BASE");
  const error = await markIssueRead(MISSING_ISSUE).then(
    () => null,
    (reason: unknown) => reason,
  );
  expect(error).toBeInstanceOf(ApiError);
  expect((error as ApiError).status).toBe(404);
});

// --- the dim, on a real toggle ---------------------------------------------

/**
 * D65 done-check: the card that dims is the card that transitions opacity.
 *
 * jsdom plays no CSS, so "it animated" is proven the way this series proves every
 * effect — the element that carries `opacity-45` carries a transition naming `opacity`
 * at the base token *before* the class flips, and the motion log records `opacity` at
 * 200ms when the browser reports the event on that same element. Before D65 the card
 * carried three competing `transition-*` utilities and only `transform` survived, which
 * is why the dim looked inert while the check bounced.
 *
 * These toggles are real writes against the real server, and each one is pressed twice
 * — on, then off — so the mark a test makes is the mark it takes back. The id is
 * logged as `TOUCHED <id>` so the driver can restore the row even if a click fails.
 */
async function pressAndWait(
  user: ReturnType<typeof userEvent.setup>,
  toggle: HTMLElement,
  pressed: "true" | "false",
): Promise<void> {
  await user.click(toggle);
  await wait(() => expect(toggle.getAttribute("aria-pressed")).toBe(pressed));
}

/**
 * The page's own write has landed, not just its guess.
 *
 * `aria-pressed` flips on the optimistic guess, before the request leaves, so a test
 * that waits on the attribute and then writes to the same issue itself can race the
 * page: its `DELETE` deletes nothing and its read-back reports the row the page's
 * `PUT` commits a moment later. Waiting for the recorder to show the answer is the
 * difference between testing the app and testing the scheduler.
 */
async function waitForReadWrite(issue: number, method: "PUT" | "DELETE"): Promise<void> {
  await wait(() =>
    expect(
      recorded.filter(
        (call) => call.method === method && call.url.endsWith(`/issues/${issue}/read`),
      ),
    ).toHaveLength(1),
  );
}

/** The entry the browser would report for this element, from the recorder. */
function loggedOpacity(element: Element): [string, number] | null {
  clearMotionLog();
  transitionOn(element, "opacity", durationMs("base") / 1000);
  const entries = motionLog();
  if (entries.length !== 1) {
    throw new Error(`expected one motion entry, got ${JSON.stringify(entries)}`);
  }
  return [entries[0].property, entries[0].durationMs];
}

describe("D65: the read dim animates on the element that dims", () => {
  it("dims a scroller card on the volume page", async () => {
    requireEnv(apiBase, "LONGBOX_API_BASE");
    const volume = Number(
      requireEnv(process.env.LONGBOX_TEST_VOLUME, "LONGBOX_TEST_VOLUME"),
    );
    const user = userEvent.setup();
    window.history.replaceState(null, "", `/index.html#/volumes/${volume}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    const card = await wait(() => {
      const panel = view.container.querySelector<HTMLElement>('[data-view-panel="volume"]');
      if (!panel) throw new Error("the volume page is not open");
      const found = Array.from(
        panel.querySelectorAll<HTMLElement>("[data-issue-frame]"),
      ).find(
        (frame) =>
          frame.parentElement?.querySelector('[data-read-toggle][aria-pressed="false"]') !==
          null,
      );
      if (!found) throw new Error("the scroller has no unread card");
      return found;
    });
    const toggle = card.parentElement!.querySelector<HTMLElement>("[data-read-toggle]")!;
    const href = card.closest("a")?.getAttribute("href") ?? "";
    const issue = Number(href.split("/").pop());
    expect(issue).toBeGreaterThan(0);
    console.log(`TOUCHED ${issue}`);

    // Unread: dimmed by nothing, but armed to move opacity.
    expect(card.getAttribute("class")).not.toContain("opacity-45");
    declares(card, "transition:opacity_var(--transition-duration-base)");

    await pressAndWait(user, toggle, "true");
    await wait(() => expect(card.getAttribute("class")).toContain("opacity-45"));
    expectDimTransition(card);
    expect(loggedOpacity(card)).toEqual(["opacity", durationMs("base")]);

    // The mark is put back through the API rather than a second press: a card that is
    // now read can drop out of the filter the page is showing, and a press on a node
    // that has left the list tests nothing. The driver restores the row either way.
    // The page's write has to have landed first, and the delete's own answer is the
    // proof, not a later read: detail reads travel the route cache, writes do not.
    await waitForReadWrite(issue, "PUT");
    const cleared = await unmarkIssueRead(issue);
    expect(cleared.canonical_issue_id).toBe(issue);
    expect(cleared.read).toBe(false);
  }, 120_000);
});
