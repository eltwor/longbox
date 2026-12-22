import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { EntityHeader } from "./components/ui/EntityHeader";
import { characterHref, issueHref, volumeHref } from "./components/ui/EntityLink";
import { IssueCard } from "./components/ui/IssueCard";
import { PortraitCard } from "./components/ui/PortraitCard";
import { VolumeCard } from "./components/ui/VolumeCard";
import { forceReducedMotion } from "./lib/motion";
import { COMMIT_TIMEOUT_MS, morphName, routeCommitted } from "./lib/viewTransition";

/**
 * D63 done-check: route transitions and the shared cover.
 *
 * jsdom has no snapshot machinery — `startViewTransition` is not there, and no pixel is
 * compared here. What is ours is the wiring around it: which navigation starts a
 * transition, which element wears which name when, that the name is released, that a
 * route which never commits still lets go at the cap, and that a browser without the
 * API (and a reader who asked for no motion) gets a plain swap with the scroll reset.
 * The morph itself is the owner's to look at in a browser.
 */

const css = readFileSync(join(process.cwd(), "src", "index.css"), "utf8");

type Deferred = {
  promise: Promise<void>;
  resolve: () => void;
  reject: (reason?: unknown) => void;
};

function deferred(): Deferred {
  let resolve!: () => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<void>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

type FakeTransitions = {
  callbacks: Array<() => Promise<void> | void>;
  /** The transition's `finished`, which the wrapper releases the name on. */
  finished: Deferred;
};

/**
 * The API jsdom lacks, driven step by step: the wrapper stores a callback, the test
 * decides when the DOM update runs, and `finished` is a promise the test resolves so
 * the release of the name can be observed on both sides of it.
 */
function fakeViewTransitions(): FakeTransitions {
  const fake: FakeTransitions = { callbacks: [], finished: deferred() };
  Object.defineProperty(document, "startViewTransition", {
    configurable: true,
    value: (callback: () => Promise<void> | void) => {
      fake.callbacks.push(callback);
      return { finished: fake.finished.promise, ready: Promise.resolve() };
    },
  });
  return fake;
}

function named(name: string): Element[] {
  return Array.from(document.querySelectorAll("[style]")).filter(
    (element) => (element as HTMLElement).style.viewTransitionName === name,
  );
}

let scrolled: ReturnType<typeof vi.fn>;

beforeEach(() => {
  window.history.replaceState(null, "", "/");
  scrolled = vi.fn();
  Object.defineProperty(window, "scrollTo", {
    configurable: true,
    writable: true,
    value: scrolled,
  });
});

afterEach(() => {
  cleanup();
  forceReducedMotion(null);
  Reflect.deleteProperty(document, "startViewTransition");
  vi.useRealTimers();
});

// --- the stylesheet --------------------------------------------------------

describe("the route-transition stylesheet", () => {
  it("crossfades the route view at the Motion scale, never at a literal", () => {
    const route = css.slice(
      css.indexOf("::view-transition-old(root)"),
      css.indexOf("@media (prefers-reduced-motion: reduce)"),
    );
    expect(route).toContain("::view-transition-new(root)");
    expect(route).toContain("animation-duration: var(--transition-duration-fast)");
    expect(route).toContain("animation-timing-function: var(--ease-out)");
    // A shared cover is the movement a reader follows, so its group gets `base`.
    expect(route).toContain("::view-transition-group(*)");
    expect(route).toContain("animation-duration: var(--transition-duration-base)");
    // No literal duration anywhere in the rules: the tokens are the scale.
    expect(route).not.toMatch(/animation-duration:\s*\d/);
  });

  it("removes the crossfade under reduced motion", () => {
    const reduced = css.slice(css.indexOf("@media (prefers-reduced-motion: reduce)"));
    expect(reduced).toContain("::view-transition-group(*)");
    expect(reduced).toContain("animation: none !important");
  });
});

// --- the name --------------------------------------------------------------

describe("morphName", () => {
  it("derives a custom-ident from the address, so both ends agree", () => {
    expect(morphName("#/volumes/4563")).toBe("vt-volumes-4563");
    expect(morphName("#/issues/1637")).toBe("vt-issues-1637");
    expect(morphName("#/characters/6557")).toBe("vt-characters-6557");
    // Only letters, digits, `-` and `_` may appear in a `view-transition-name`; an
    // edition address carries a query string, which is squeezed rather than dropped.
    expect(morphName("#/editions?ed=507")).toBe("vt-editions-ed-507");
  });
});

// --- a card becoming a header ---------------------------------------------

describe("a card's cover morphing into the page header", () => {
  it("names the clicked cover for the length of the transition, then releases it", async () => {
    const fake = fakeViewTransitions();
    const onOpen = vi.fn();
    const href = volumeHref(4563);
    const { container } = render(
      <VolumeCard name="Batman" href={href} onOpen={onOpen} cover="/cover.jpg" />,
    );
    const anchor = container.querySelector("a")!;
    const cover = anchor.querySelector("[data-morph-source]") as HTMLElement;
    expect(cover).not.toBeNull();
    // Nothing wears a name at rest: a card that did would collide with the header it
    // is going to become.
    expect(named("vt-volumes-4563")).toHaveLength(0);

    fireEvent.click(anchor);
    expect(fake.callbacks).toHaveLength(1);
    // The navigation itself happens inside the update, not in the click handler.
    expect(onOpen).not.toHaveBeenCalled();

    const entered = Promise.resolve(fake.callbacks[0]());
    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(cover.style.viewTransitionName).toBe("vt-volumes-4563");
    // One element, one name: the arriving header is not rendered yet.
    expect(named("vt-volumes-4563")).toEqual([cover]);
    // The new place is read from its beginning, inside the update.
    expect(scrolled).toHaveBeenCalledWith({ top: 0, left: 0 });

    await act(async () => {
      routeCommitted({ path: "/volumes", params: { id: "4563" } });
      await entered;
    });
    // A committed route does not end the snapshot: the browser does.
    expect(cover.style.viewTransitionName).toBe("vt-volumes-4563");

    await act(async () => {
      fake.finished.resolve();
      await Promise.resolve();
    });
    expect(cover.style.viewTransitionName).toBe("");
    expect(named("vt-volumes-4563")).toHaveLength(0);
  });

  it("releases the name even when the browser aborts the transition", async () => {
    const fake = fakeViewTransitions();
    const { container } = render(
      <VolumeCard name="Batman" href={volumeHref(4563)} onOpen={() => undefined} cover="/c.jpg" />,
    );
    const cover = container.querySelector("[data-morph-source]") as HTMLElement;
    fireEvent.click(container.querySelector("a")!);
    void fake.callbacks[0]();
    expect(cover.style.viewTransitionName).toBe("vt-volumes-4563");

    await act(async () => {
      fake.finished.reject(new Error("aborted by a second navigation"));
      await Promise.resolve();
    });
    expect(cover.style.viewTransitionName).toBe("");
  });

  it("names the issue card and the portrait card by their own addresses", () => {
    const issue = render(
      <IssueCard
        number="428"
        read={false}
        link={{ href: issueHref(1637), onOpen: () => undefined }}
        cover="/i.jpg"
      />,
    );
    const issueCover = issue.container.querySelector("[data-morph-source]") as HTMLElement;
    expect(issueCover).not.toBeNull();
    fakeViewTransitions();
    fireEvent.click(issue.container.querySelector("a")!);
    expect(issueCover.style.viewTransitionName).toBe("vt-issues-1637");
    cleanup();
    Reflect.deleteProperty(document, "startViewTransition");

    const portrait = render(
      <PortraitCard
        name="Superman"
        href={characterHref(6557)}
        onOpen={() => undefined}
        cover="/p.jpg"
        readCount={10}
        issueCount={20}
      />,
    );
    const portraitCover = portrait.container.querySelector("[data-morph-source]") as HTMLElement;
    expect(portraitCover).not.toBeNull();
    fakeViewTransitions();
    fireEvent.click(portrait.container.querySelector("a")!);
    expect(portraitCover.style.viewTransitionName).toBe("vt-characters-6557");
  });
});

describe("the header at the far end", () => {
  it("wears its page's address in the steady state, and only one element has it", () => {
    const { container } = render(
      <>
        <EntityHeader kind="Volume" title="Batman" morphTo={volumeHref(4563)} cover="/c.jpg" />
        <VolumeCard name="Robin" href={volumeHref(9999)} onOpen={() => undefined} cover="/r.jpg" />
      </>,
    );
    // The wrapper around the cover, not the image inside it: the name belongs to the
    // box that is drawn on both sides of the transition.
    const cover = container.querySelector("header [data-header-cover]") as HTMLElement;
    expect(cover.style.viewTransitionName).toBe("vt-volumes-4563");
    expect(named("vt-volumes-4563")).toEqual([cover]);
    // The card beside it is unnamed: names are set on a click, not at render.
    expect(named("vt-volumes-9999")).toHaveLength(0);
  });

  it("leaves a header with no address unnamed", () => {
    const { container } = render(<EntityHeader kind="Index" title="Read" cover={null} />);
    const cover = container.querySelector("header [data-header-cover]") as HTMLElement;
    expect(cover.style.viewTransitionName).toBe("");
    expect(named("vt-index")).toHaveLength(0);
  });
});

// --- the plain paths -------------------------------------------------------

describe("a route that never commits", () => {
  it("lets go at the cap instead of holding the page behind a snapshot", async () => {
    vi.useFakeTimers();
    const fake = fakeViewTransitions();
    const { container } = render(
      <VolumeCard name="Batman" href={volumeHref(4563)} onOpen={() => undefined} cover="/c.jpg" />,
    );
    fireEvent.click(container.querySelector("a")!);

    let settled = false;
    const entered = Promise.resolve(fake.callbacks[0]());
    void entered.then(() => {
      settled = true;
    });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(COMMIT_TIMEOUT_MS - 50);
    });
    // A slow (or late) cover has not frozen anything; the promise is still open.
    expect(settled).toBe(false);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(50);
    });
    expect(settled).toBe(true);
    // 400ms is the done-check's cap: a transition that never ends is worse than a cut.
    expect(COMMIT_TIMEOUT_MS).toBe(400);
  });
});

describe("a modified click", () => {
  it("is the browser's, not the app's: no transition, no preventDefault", () => {
    const fake = fakeViewTransitions();
    const onOpen = vi.fn();
    const { container } = render(
      <VolumeCard name="Batman" href={volumeHref(4563)} onOpen={onOpen} cover="/c.jpg" />,
    );
    const anchor = container.querySelector("a")!;

    // ctrl-click, meta-click and the middle button: the reader asked for a new tab.
    for (const init of [{ ctrlKey: true }, { metaKey: true }, { button: 1 }]) {
      expect(fireEvent.click(anchor, init)).toBe(true);
    }
    expect(fake.callbacks).toHaveLength(0);
    expect(onOpen).not.toHaveBeenCalled();
    expect(named("vt-volumes-4563")).toHaveLength(0);
  });
});

describe("a browser that cannot, or a reader who asked not to", () => {
  it("swaps plainly with no API, and still starts at the top", () => {
    const onOpen = vi.fn();
    const { container } = render(
      <VolumeCard name="Batman" href={volumeHref(4563)} onOpen={onOpen} cover="/c.jpg" />,
    );
    const anchor = container.querySelector("a")!;
    fireEvent.click(anchor);
    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(scrolled).toHaveBeenCalledWith({ top: 0, left: 0 });
    expect(anchor.querySelector("[data-morph-source]")).not.toBeNull();
    expect(named("vt-volumes-4563")).toHaveLength(0);
  });

  it("swaps plainly under reduced motion even when the API is there", () => {
    const fake = fakeViewTransitions();
    forceReducedMotion(true);
    const onOpen = vi.fn();
    const { container } = render(
      <VolumeCard name="Batman" href={volumeHref(4563)} onOpen={onOpen} cover="/c.jpg" />,
    );
    fireEvent.click(container.querySelector("a")!);
    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(fake.callbacks).toHaveLength(0);
    expect(scrolled).toHaveBeenCalledWith({ top: 0, left: 0 });
    expect(named("vt-volumes-4563")).toHaveLength(0);
  });
});
