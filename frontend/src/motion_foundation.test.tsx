import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { routeCommitted, navigateWithTransition } from "./lib/viewTransition";

import { readFileSync } from "node:fs";
import { join } from "node:path";

/**
 * The stylesheet, read from disk rather than imported: `index.css` is the artefact
 * these assertions are about, and a bundler's view of it (processed, minified, or
 * empty under `?raw`) would be a different file. This test has no server and no DOM
 * dependency, so reading it is the direct route.
 */
const css = readFileSync(join(process.cwd(), "src", "index.css"), "utf8");
import { BusyButton } from "./components/ui/BusyButton";
import { Collapse } from "./components/ui/Collapse";
import { FadeImage } from "./components/ui/FadeImage";
import { Popover } from "./components/ui/Popover";
import { Skeleton } from "./components/ui/Skeleton";
import {
  clearMotionLog,
  installMotionLog,
  motionLog,
} from "./dev/motionLog";
import { forceReducedMotion, prefersReducedMotion } from "./lib/motion";

/**
 * D57 done-check: the motion foundation — tokens, the primitives, reduced motion and
 * the navigate wrapper — proven in jsdom against the real modules.
 *
 * jsdom has no layout engine and fires no CSS transitions, so nothing here measures a
 * real animation. What it proves is the part that is ours: the classes and attributes
 * a primitive renders, which state it is in after an event, what it does when the
 * reader asked for no motion, and what the motion log records when the browser reports
 * an event. The pixels are the owner's to check on the dev route.
 *
 * The two browser APIs jsdom lacks are supplied per test rather than stubbed away:
 * `startViewTransition` (so the wrapper's contract can be driven step by step) and a
 * `matchMedia` that answers "reduce" (so the system path is exercised, not only the
 * kitchen's override).
 */

function withReducedMotion(): void {
  forceReducedMotion(true);
}

afterEach(() => {
  cleanup();
  forceReducedMotion(null);
  Reflect.deleteProperty(document, "startViewTransition");
  vi.useRealTimers();
});

// --- the stylesheet --------------------------------------------------------

describe("the motion stylesheet", () => {
  it("declares the six tokens and one keyframe loop", () => {
    for (const token of [
      "--transition-duration-press: 80ms",
      "--transition-duration-fast: 150ms",
      "--transition-duration-base: 200ms",
      "--transition-duration-slow: 300ms",
      "--ease-out: cubic-bezier(0.22, 1, 0.36, 1)",
      "--ease-in: cubic-bezier(0.4, 0, 1, 1)",
    ]) {
      expect(css).toContain(token);
    }
    // The pulse is the one loop, and it is an opacity change: a shimmer would be a
    // gradient, which the rules forbid.
    expect(css).toContain("@keyframes skeleton-pulse");
    expect(css).toMatch(/50%\s*{\s*opacity: 0\.5;/);
  });

  it("sends movement to nothing under reduced motion and keeps colour", () => {
    const reduced = css.slice(css.indexOf("@media (prefers-reduced-motion: reduce)"));
    expect(reduced).toContain("[data-motion-move]");
    expect(reduced).toContain("transition-duration: 0.01ms");
    expect(reduced).toContain("scroll-behavior: auto");
    expect(reduced).toContain("::view-transition-group(*)");
    // Colour and opacity are deliberately absent: they stay.
    expect(reduced).not.toContain("transition-property");
    // D96: and the elements whose transition names the movement properties opt in by
    // their own class list, so a card's lift and a cover's zoom stop here while the
    // fade and the border keep their durations.
    expect(reduced).toContain("transition-[transform,translate,scale,rotate]");
    expect(reduced).toContain("transition-duration: 0.01ms");
  });

  it("puts the whole reduction behind the switch, and answers the switch as well", () => {
    // D105: the media query is the reader's answer; the kitchen has to be able to
    // disagree with it, or a machine with the OS setting on shows the same still reel
    // whatever the switch says. `data-motion-override` is written on the root by
    // `forceReducedMotion` — the one state the stylesheet and `lib/motion.ts` share.
    const guard = 'html:not([data-motion-override="off"])';
    const forced = 'html[data-motion-override="on"]';
    const reduced = css.slice(css.indexOf("@media (prefers-reduced-motion: reduce)"));

    // Everything the block zeroes is behind the guard, scroll included...
    expect(reduced).toContain(`${guard} {`);
    expect(reduced).toContain(`${guard} [data-motion-move]`);
    expect(reduced).toContain(
      `${guard} [class*="transition-[transform,translate,scale,rotate]"]`,
    );
    expect(reduced).toContain(`${guard} [class*="translate_var(--transition-duration"]`);
    expect(reduced).toContain(`${guard}::view-transition-group(*)`);
    expect(reduced).toContain(`${guard}::view-transition-old(*)`);
    expect(reduced).toContain(`${guard}::view-transition-new(*)`);
    // ...and no unguarded copy of the movement rule survives in the block.
    expect(reduced).not.toContain("\n  [data-motion-move],");

    // The other direction: the media query is off and the kitchen forces the
    // reduction on. Same rules, the switch rather than the query.
    expect(css).toContain(`${forced} {`);
    expect(css).toContain(`${forced} [data-motion-move]`);
    expect(css).toContain(
      `${forced} [class*="transition-[transform,translate,scale,rotate]"]`,
    );
    expect(css).toContain(`${forced}::view-transition-group(*)`);
    expect(css).toContain(`${forced}::view-transition-old(*)`);
    expect(css).toContain(`${forced}::view-transition-new(*)`);
  });
});

// --- reduced motion --------------------------------------------------------

describe("reduced motion", () => {
  it("writes the switch onto the document, because CSS cannot read a module", () => {
    const root = document.documentElement;
    expect(root.hasAttribute("data-motion-override")).toBe(false);

    forceReducedMotion(true);
    expect(root.getAttribute("data-motion-override")).toBe("on");
    expect(prefersReducedMotion()).toBe(true);

    // Forced off is not "no preference": it is the kitchen refusing the reduction the
    // system asked for, and the stylesheet has to know which of the two it is.
    forceReducedMotion(false);
    expect(root.getAttribute("data-motion-override")).toBe("off");
    expect(prefersReducedMotion()).toBe(false);

    // Handed back to the system: the attribute goes, which is the state a reload
    // restores because nothing is ever persisted.
    forceReducedMotion(null);
    expect(root.hasAttribute("data-motion-override")).toBe(false);
  });

  it("answers from matchMedia when nothing has overridden it", async () => {
    vi.resetModules();
    const real = window.matchMedia;
    window.matchMedia = ((query: string) => ({
      matches: query.includes("prefers-reduced-motion"),
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      addListener: () => undefined,
      removeListener: () => undefined,
      onchange: null,
      dispatchEvent: () => false,
    })) as unknown as typeof window.matchMedia;
    try {
      const fresh = await import("./lib/motion");
      expect(fresh.prefersReducedMotion()).toBe(true);
      expect(fresh.reducedMotionOverride()).toBeNull();
    } finally {
      window.matchMedia = real;
      vi.resetModules();
    }
  });

  it("gives Collapse its rows instantly when the reader asked for less", () => {
    const animated = render(
      <Collapse open id="animated">
        <p>rows</p>
      </Collapse>,
    );
    const open = animated.container.querySelector<HTMLElement>('[data-component="Collapse"]')!;
    expect(open.dataset.motion).toBe("animate");
    expect(open.className).toContain("grid-template-rows");
    expect(open.style.gridTemplateRows).toBe("1fr");
    // The stylesheet's net: the element says its transition is movement.
    expect(open.hasAttribute("data-motion-move")).toBe(true);
    animated.unmount();

    withReducedMotion();
    const instant = render(
      <Collapse open={false} id="instant">
        <p>rows</p>
      </Collapse>,
    );
    const closed = instant.container.querySelector<HTMLElement>('[data-component="Collapse"]')!;
    expect(closed.dataset.motion).toBe("instant");
    expect(closed.className).not.toContain("grid-template-rows");
    // Closed content is out of the tree for a keyboard, not only for an eye.
    const body = closed.firstElementChild as HTMLElement;
    expect(body.getAttribute("aria-hidden")).toBe("true");
    expect(body.hasAttribute("inert")).toBe(true);
  });

  it("keeps the popover's fade and drops its scale", async () => {
    withReducedMotion();
    const view = render(
      <div className="relative">
        <Popover open label="Sample">
          <p>panel</p>
        </Popover>
      </div>,
    );
    const panel = view.container.querySelector<HTMLElement>('[data-component="Popover"]')!;
    expect(panel.dataset.motion).toBe("instant");
    expect(panel.className).toContain("transition-opacity");
    // D106: the reduced-motion branch drops the movement entirely, so neither the
    // scale nor the slide is on the element — the fade is all that is left.
    expect(panel.className).not.toContain("scale-[0.92]");
    expect(panel.className).not.toContain("-translate-y-4");
    await act(async () => {
      await Promise.resolve();
    });
  });
});

// --- the primitives --------------------------------------------------------

describe("Collapse", () => {
  it("switches its rows and keeps the content mounted", () => {
    const view = render(
      <Collapse open>
        <p>body</p>
      </Collapse>,
    );
    const node = () => view.container.querySelector<HTMLElement>('[data-component="Collapse"]')!;
    expect(node().style.gridTemplateRows).toBe("1fr");
    expect(view.getByText("body")).toBeTruthy();
    view.rerender(
      <Collapse open={false}>
        <p>body</p>
      </Collapse>,
    );
    expect(node().style.gridTemplateRows).toBe("0fr");
    // Still mounted: an unmounted body has nothing to animate out of.
    expect(view.getByText("body")).toBeTruthy();
  });
});

describe("Popover", () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });

  it("plays an exit before it unmounts", async () => {
    const view = render(
      <div className="relative">
        <Popover open label="Sample">
          <p>panel</p>
        </Popover>
      </div>,
    );
    const panel = () => view.container.querySelector<HTMLElement>('[data-component="Popover"]');
    expect(panel()?.dataset.state).toBe("open");

    view.rerender(
      <div className="relative">
        <Popover open={false} label="Sample">
          <p>panel</p>
        </Popover>
      </div>,
    );
    // Closing, not gone: this frame is the one the fade plays on.
    expect(panel()?.dataset.state).toBe("closing");
    expect(panel()?.className).toContain("opacity-0");

    await act(async () => {
      vi.advanceTimersByTime(400);
    });
    expect(panel()).toBeNull();
  });

  it("ends the exit on the browser's own transitionend", async () => {
    const view = render(
      <div className="relative">
        <Popover open label="Sample">
          <p>panel</p>
        </Popover>
      </div>,
    );
    const panel = () => view.container.querySelector<HTMLElement>('[data-component="Popover"]');
    view.rerender(
      <div className="relative">
        <Popover open={false} label="Sample">
          <p>panel</p>
        </Popover>
      </div>,
    );
    await act(async () => {
      fireEvent.transitionEnd(panel()!);
    });
    expect(panel()).toBeNull();
  });
});

describe("FadeImage", () => {
  it("paints the placeholder, then fades the image in over it", () => {
    const view = render(
      <FadeImage
        src="/cover.jpg"
        ratio="3 / 4"
        placeholder={<span>monogram</span>}
      />,
    );
    const frame = () => view.container.querySelector<HTMLElement>('[data-component="FadeImage"]')!;
    const image = () => view.container.querySelector<HTMLImageElement>("[data-fade-image]")!;

    expect(frame().dataset.fadeState).toBe("loading");
    expect(frame().style.aspectRatio).toBe("3 / 4");
    expect(view.getByText("monogram")).toBeTruthy();
    expect(image().className).toContain("opacity-0");
    expect(image().className).toContain("duration-base");

    fireEvent.load(image());
    expect(frame().dataset.fadeState).toBe("loaded");
    expect(image().className).toContain("opacity-100");
  });

  it("keeps the placeholder when the URL is broken", () => {
    const view = render(
      <FadeImage src="/missing.jpg" placeholder={<span>monogram</span>} />,
    );
    fireEvent.error(view.container.querySelector("[data-fade-image]")!);
    const frame = view.container.querySelector<HTMLElement>('[data-component="FadeImage"]')!;
    expect(frame.dataset.fadeState).toBe("failed");
    // No image element at all: a broken icon over the placeholder is worse than the
    // placeholder alone.
    expect(view.container.querySelector("[data-fade-image]")).toBeNull();
    expect(view.getByText("monogram")).toBeTruthy();
  });
});

describe("Skeleton", () => {
  it("stays silent for 200ms, then pulses", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const view = render(<Skeleton />);
    const node = () => view.container.querySelector<HTMLElement>('[data-component="Skeleton"]')!;
    expect(node().dataset.visible).toBe("false");
    expect(node().className).toContain("opacity-0");
    expect(node().className).not.toContain("skeleton-pulse");

    await act(async () => {
      vi.advanceTimersByTime(200);
    });
    expect(node().dataset.visible).toBe("true");
    expect(node().className).toContain("skeleton-pulse");
  });
});

describe("BusyButton", () => {
  it("takes one request, says aria-busy, and waits 300ms to look pending", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let release: (() => void) | null = null;
    const calls: number[] = [];
    const onRun = () => {
      calls.push(Date.now());
      return new Promise<void>((resolve) => {
        release = resolve;
      });
    };

    const view = render(<BusyButton onRun={onRun}>Save</BusyButton>);
    const button = () => view.container.querySelector<HTMLButtonElement>("button")!;
    expect(button().hasAttribute("disabled")).toBe(false);

    await act(async () => {
      fireEvent.click(button());
      fireEvent.click(button());
      await Promise.resolve();
    });
    expect(calls).toHaveLength(1);
    expect(button().getAttribute("aria-busy")).toBe("true");
    // No `disabled`: the control keeps focus and the tab order, and the second click
    // is ignored by the handler instead.
    expect(button().hasAttribute("disabled")).toBe(false);
    expect(button().dataset.pending).toBe("false");

    await act(async () => {
      vi.advanceTimersByTime(300);
    });
    expect(button().dataset.pending).toBe("true");

    await act(async () => {
      release?.();
      await Promise.resolve();
    });
    expect(button().getAttribute("aria-busy")).toBeNull();
    expect(button().dataset.pending).toBe("false");
  });
});

// --- the motion log --------------------------------------------------------

describe("the motion log", () => {
  beforeEach(() => {
    installMotionLog();
    clearMotionLog();
  });

  it("records what the browser reports, per element and property", () => {
    const target = document.createElement("div");
    target.setAttribute("data-component", "Collapse");
    target.style.transitionDuration = "200ms";
    document.body.appendChild(target);

    const event = new Event("transitionrun", { bubbles: true }) as TransitionEvent;
    Object.defineProperty(event, "propertyName", { value: "grid-template-rows" });
    target.dispatchEvent(event);

    const entries = motionLog();
    expect(entries).toHaveLength(1);
    expect(entries[0].property).toBe("grid-template-rows");
    expect(entries[0].selector).toBe('div[data-component="Collapse"]');
    expect(entries[0].durationMs).toBe(200);
    expect(entries[0].kind).toBe("transition");
    // The window handle is the one the tests and the driver read.
    expect(window.__motionLog?.[0]?.property).toBe("grid-template-rows");
    target.remove();
  });

  it("records an animation by name", () => {
    const target = document.createElement("div");
    target.style.animationDuration = "1600ms";
    document.body.appendChild(target);
    const event = new Event("animationstart", { bubbles: true }) as AnimationEvent;
    Object.defineProperty(event, "animationName", { value: "skeleton-pulse" });
    target.dispatchEvent(event);
    expect(motionLog().at(-1)).toMatchObject({
      property: "skeleton-pulse",
      durationMs: 1600,
      kind: "animation",
    });
    target.remove();
  });
});

// --- the navigate wrapper --------------------------------------------------

type FakeTransition = {
  callbacks: Array<() => Promise<void> | void>;
};

function fakeViewTransitions(): FakeTransition {
  const fake: FakeTransition = { callbacks: [] };
  Object.defineProperty(document, "startViewTransition", {
    configurable: true,
    value: (callback: () => Promise<void> | void) => {
      fake.callbacks.push(callback);
      return { finished: Promise.resolve(), ready: Promise.resolve() };
    },
  });
  return fake;
}

describe("navigateWithTransition", () => {
  beforeEach(() => {
    window.history.replaceState(null, "", "/");
  });

  it("hands the callback a promise that waits for the route to commit", async () => {
    const fake = fakeViewTransitions();
    const route = { path: "/discover", params: {} };
    await navigateWithTransition(route);
    expect(fake.callbacks).toHaveLength(1);

    let settled = false;
    const entered = Promise.resolve(fake.callbacks[0]()).then(() => {
      settled = true;
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(window.location.hash).toBe("#/discover");
    expect(settled).toBe(false);

    await act(async () => {
      routeCommitted(route);
      await entered;
    });
    expect(settled).toBe(true);
  });

  it("gives up after 400ms rather than freezing the page", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const fake = fakeViewTransitions();
    const route = { path: "/gallery", params: {} };
    await navigateWithTransition(route);
    let settled = false;
    void Promise.resolve(fake.callbacks[0]()).then(() => {
      settled = true;
    });
    await act(async () => {
      vi.advanceTimersByTime(400);
      await Promise.resolve();
    });
    expect(settled).toBe(true);
  });

  it("swaps plainly when the reader asked for less motion", async () => {
    const fake = fakeViewTransitions();
    withReducedMotion();
    await navigateWithTransition({ path: "/history", params: {} });
    expect(fake.callbacks).toHaveLength(0);
    expect(window.location.hash).toBe("#/history");
  });
});

// --- interruption ----------------------------------------------------------

describe("interruption", () => {
  it("leaves nothing behind when a panel is unmounted mid-exit", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const view = render(
      <div className="relative">
        <Popover open label="Sample">
          <p>panel</p>
        </Popover>
      </div>,
    );
    view.rerender(
      <div className="relative">
        <Popover open={false} label="Sample">
          <p>panel</p>
        </Popover>
      </div>,
    );
    expect(
      view.container.querySelector<HTMLElement>('[data-component="Popover"]')?.dataset.state,
    ).toBe("closing");

    // Gone before the exit timer fires: the timer has to have been cleared, or it
    // fires into an unmounted component and the panel is stuck in a stale phase.
    view.unmount();
    await act(async () => {
      vi.advanceTimersByTime(1000);
    });

    const again = render(
      <div className="relative">
        <Popover open={false} label="Sample">
          <p>panel</p>
        </Popover>
      </div>,
    );
    expect(again.container.querySelector('[data-component="Popover"]')).toBeNull();
  });

  it("re-opens a Collapse that was toggled and unmounted", async () => {
    const view = render(
      <Collapse open>
        <p>body</p>
      </Collapse>,
    );
    view.rerender(
      <Collapse open={false}>
        <p>body</p>
      </Collapse>,
    );
    view.unmount();

    const again = render(
      <Collapse open>
        <p>body</p>
      </Collapse>,
    );
    await waitFor(() => {
      expect(
        again.container.querySelector<HTMLElement>('[data-component="Collapse"]')!.dataset.state,
      ).toBe("open");
    });
  });
});
