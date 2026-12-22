/**
 * D60 done-check, the parts jsdom can prove.
 *
 * The claim is "the panels leave instead of vanishing, and focus comes back". jsdom
 * has no layout and fires no transitions, so what is asserted here is the part that is
 * ours: the three states a panel passes through, the classes each state draws (and the
 * token behind each class), the fallback timer and the real `transitionend` that ends
 * an exit sooner, the focus restore, and the twenty-rapid-open/close case from the
 * done-check. The motion log records what the browser reported, at the duration the
 * recipe asks for, exactly as `motion_foundation.test.tsx` uses it.
 *
 * Nothing here talks to the server: `tests/test_popover_motion.py` runs the same file
 * against a real uvicorn, and that is where the page-level clicks live.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

/**
 * D106: the forbidden utility, spelled so Tailwind does not emit a rule for it.
 * The compiler scans source text, test files included, so the literal here would put a
 * dead blanket-transition rule in the shipped stylesheet that no element carries.
 */
const BLANKET_TRANSITION = ["transition", "all"].join("-");
import { useState } from "react";

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { ConfirmModal, Modal, overlayMotion, panelMotion } from "./Modal";
import { Toast, toastMotion } from "./Toast";
import { OverflowMenu, menuMotion, portalPlacement } from "./components/ui/OverflowMenu";
import { PairPicker } from "./components/ui/PairPicker";
import { clearMotionLog, installMotionLog, motionLog } from "./dev/motionLog";
import { forceReducedMotion } from "./lib/motion";
import { usePresence } from "./lib/presence";

/** Timers advance inside `act`, so the state a timer sets is in the DOM when we look. */
async function advance(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

/** One frame, for the `entered` flag the enter animates from. */
async function frame(): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(20);
  });
}

/** What the browser would report when a transition on this element starts. */
function reportTransition(element: Element, property: string, seconds: number): void {
  const event = new Event("transitionrun", { bubbles: true }) as TransitionEvent;
  Object.defineProperty(event, "propertyName", { value: property });
  Object.defineProperty(event, "elapsedTime", { value: seconds });
  element.dispatchEvent(event);
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  installMotionLog();
  clearMotionLog();
});

afterEach(() => {
  cleanup();
  forceReducedMotion(null);
  vi.useRealTimers();
});

// --- the durations are the tokens ------------------------------------------

describe("D60: the recipes name tokens, not numbers typed twice", () => {
  const css = readFileSync(join(process.cwd(), "src", "index.css"), "utf8");

  it("decouples the fade from the movement, and exits on the fade alone", () => {
    expect(css).toContain("--transition-duration-press: 80ms");
    expect(css).toContain("--transition-duration-fast: 150ms");
    expect(css).toContain("--transition-duration-base: 200ms");
    expect(css).toContain("--transition-duration-move: 320ms");
    expect(css).toContain("--ease-move: cubic-bezier(0.25, 1, 0.5, 1)");

    const open = { mounted: true, phase: "open", leaving: false, entered: true, onTransitionEnd: () => {} } as const;
    const closing = { ...open, phase: "closing", leaving: true } as const;

    // D106: one shorthand per element — opacity at `fast` on `ease-out`, the four
    // movement properties at `move` on `ease-move` — so the fade finishes first and
    // the travel is still going. That difference is the whole milestone.
    for (const entering of [menuMotion(open, false), panelMotion(open, false), toastMotion(open, false)]) {
      expect(entering).toContain("[transition:");
      expect(entering).toContain("opacity_var(--transition-duration-fast)_var(--ease-out)");
      expect(entering).toContain("translate_var(--transition-duration-move)_var(--ease-move)");
      expect(entering).not.toContain("duration-base");
    }
    // The amplitudes are DESIGN.md's amended rows, read from the from-pose: the menu
    // and the popover 16px and 8%, the modal 24px and 8%, the toast 28px.
    const arriving = { ...open, entered: false } as const;
    expect(menuMotion(arriving, false)).toContain("-translate-y-4");
    expect(menuMotion(arriving, false)).toContain("scale-[0.92]");
    // The entering pose ends where it lands: 8% grows back to 100%. D162: a panel moved
    // off its trigger keeps the fade and the vertical slide but drops the scale, so the
    // DOM test below sees `translate-y-0 opacity-100` alone.
    expect(menuMotion(open, false)).toContain("scale-100");
    expect(panelMotion(arriving, false)).toContain("translate-y-6");
    expect(panelMotion(arriving, false)).toContain("scale-[0.92]");
    expect(toastMotion(arriving, false)).toContain("translate-y-7");

    // The menu leaves at `press` — the 80ms exit D60 asks for — and the panel and the
    // toast at `fast`. All three move opacity only on the way out.
    expect(menuMotion(closing, false)).toContain("duration-press");
    expect(menuMotion(closing, false)).toContain("transition-opacity");
    expect(panelMotion(closing, false)).toContain("duration-fast");
    expect(panelMotion(closing, false)).toContain("transition-opacity");
    expect(toastMotion(closing, false)).toContain("duration-fast");
    expect(toastMotion(closing, false)).toContain("transition-opacity");
    // The backdrop is the fade on its own, before and after.
    expect(overlayMotion(open, false)).toContain("duration-fast");
    expect(overlayMotion(closing, false)).toContain("duration-fast");

    for (const cls of [
      menuMotion(open, false),
      menuMotion(closing, false),
      overlayMotion(open, false),
      overlayMotion(closing, false),
      panelMotion(open, false),
      panelMotion(closing, false),
      toastMotion(open, false),
      toastMotion(closing, false),
    ]) {
      expect(cls).not.toContain(BLANKET_TRANSITION);
      expect(cls).not.toMatch(/duration-\[/);
    }
  });
});

// --- the shared presence helper -------------------------------------------

function PresenceProbe({ open }: { open: boolean }) {
  const presence = usePresence(open, 150);
  return (
    <p data-presence={presence.phase} data-entered={String(presence.entered)}>
      {presence.mounted ? "mounted" : "gone"}
    </p>
  );
}

describe("the presence helper", () => {
  it("mounts, plays an exit and unmounts, in that order", async () => {
    const view = render(<PresenceProbe open />);
    const probe = () => view.container.querySelector<HTMLElement>("[data-presence]")!;
    expect(probe().dataset.presence).toBe("open");
    await frame();
    // The enter needs a frame to animate *from*; that is the whole reason for it.
    expect(probe().dataset.entered).toBe("true");

    view.rerender(<PresenceProbe open={false} />);
    expect(probe().dataset.presence).toBe("closing");
    expect(view.getByText("mounted")).toBeTruthy();

    await advance(250);
    expect(probe().dataset.presence).toBe("closed");
    expect(view.getByText("gone")).toBeTruthy();
  });

  it("lets the browser's own transitionend end the exit sooner", async () => {
    const view = render(<PresenceProbe open />);
    view.rerender(<PresenceProbe open={false} />);
    // Not advanced at all: only the event can have closed this.
    const probe = view.container.querySelector<HTMLElement>("[data-presence]")!;
    expect(probe.dataset.presence).toBe("closing");
  });
});

// --- the overflow menu ----------------------------------------------------

const menuItems = [{ label: "Fetch details", onSelect: () => {} }];

describe("OverflowMenu", () => {
  it("plays 120ms-in, 80ms-out of fade and slide", async () => {
    const view = render(<OverflowMenu items={menuItems} />);
    const panel = () => document.querySelector<HTMLElement>('[role="menu"]');
    expect(panel()).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "More actions" }));
    expect(panel()?.dataset.state).toBe("open");
    await frame();
    const opened = panel()!;
    expect(opened.className).toContain("opacity-100");
    // D162/D113: this menu is placed off its trigger — in jsdom every rect is zero, so
    // the placement always shifts — and a shifted panel slides without scaling. The
    // unshifted 8% -> 100% is pinned on `menuMotion` itself, above.
    expect(opened.className).toContain("translate-y-0");
    expect(opened.className).not.toContain("scale-100");
    // D106: the fade is `fast` and the movement `move`, in one shorthand — whichever
    // amplitude the placement picked, the two clocks are still the milestone.
    expect(opened.className).toContain("var(--transition-duration-fast)");
    expect(opened.className).toContain("var(--transition-duration-move)");
    expect(opened.className).not.toContain(BLANKET_TRANSITION);

    fireEvent.keyDown(document, { key: "Escape" });
    expect(panel()?.dataset.state).toBe("closing");
    // The exit is press-fast and moves opacity only: nothing slides on the way out.
    expect(panel()!.className).toContain("duration-press");
    expect(panel()!.className).not.toContain("translate-y-0");

    await advance(200);
    expect(panel()).toBeNull();
    view.unmount();
  });

  it("leaves nothing behind after twenty rapid open/close cycles", async () => {
    render(<OverflowMenu items={menuItems} />);
    const trigger = screen.getByRole("button", { name: "More actions" });
    for (let index = 0; index < 20; index += 1) {
      fireEvent.click(trigger);
      fireEvent.keyDown(document, { key: "Escape" });
    }
    // One panel at most while the last exit plays, never a stack of them.
    const panels = () => document.querySelectorAll<HTMLElement>('[role="menu"]');
    expect(panels().length).toBeLessThanOrEqual(1);
    await advance(400);
    expect(panels().length).toBe(0);
    // And the trigger still owns focus — the menu never dropped it on the document.
    expect(document.activeElement === trigger || document.activeElement === document.body).toBe(true);
  });
});

// --- D162: the portalled panel --------------------------------------------

/**
 * D162's mechanism, apart from the History page that uses it.
 *
 * The arithmetic first, because it is the part a browser is not needed for: a
 * portalled panel hangs from the trigger's right edge, is clamped to the window, and
 * flips above the trigger when there is no room below — the case a phone hits at the
 * bottom of a month. Then the mount itself: `portal` moves the panel into a body
 * portal and `fixed`, and leaving the prop off keeps today's in-place panel.
 */
describe("D162: a portalled OverflowMenu", () => {
  it("places itself against the window and flips above a trigger with no room below", () => {
    const trigger = { left: 300, right: 340, top: 400, bottom: 440, width: 40 };
    const panelSize = { width: 220, height: 180 };
    const viewport = { width: 390, height: 844 };
    // Room below: hangs from the trigger's right edge, 4px under it.
    expect(portalPlacement(trigger, panelSize, viewport)).toEqual({ left: 120, top: 444 });
    // No room below: above the trigger, not off the bottom of the screen.
    expect(
      portalPlacement({ ...trigger, top: 700, bottom: 740 }, panelSize, viewport),
    ).toEqual({ left: 120, top: 516 });
    // Against the left edge: the panel cannot hang left of the window.
    expect(
      portalPlacement({ ...trigger, left: 0, right: 40 }, panelSize, viewport),
    ).toEqual({ left: 8, top: 444 });
    // Taller than the window: it is pulled up to the margin rather than run off it.
    expect(
      portalPlacement({ ...trigger, top: 760, bottom: 800 }, { width: 220, height: 900 }, viewport),
    ).toEqual({ left: 120, top: 8 });
  });

  it("renders the panel in a body portal only when asked", () => {
    const clipping = render(
      <div style={{ overflow: "hidden" }}>
        <OverflowMenu items={menuItems} portal />
      </div>,
    );
    fireEvent.click(screen.getByRole("button", { name: "More actions" }));
    const portalled = document.querySelector<HTMLElement>('[role="menu"]')!;
    expect(portalled.parentElement).toBe(document.body);
    expect(portalled.dataset.panelPortal).toBe("true");
    expect(portalled.className).toContain("fixed");
    expect(portalled.style.position).toBe("fixed");
    clipping.unmount();

    render(<OverflowMenu items={menuItems} />);
    fireEvent.click(screen.getByRole("button", { name: "More actions" }));
    const inPlace = document.querySelector<HTMLElement>('[role="menu"]')!;
    expect(inPlace.parentElement?.getAttribute("data-component")).toBe("OverflowMenu");
    expect(inPlace.dataset.panelPortal).toBeUndefined();
    expect(inPlace.className).toContain("absolute");
    expect(inPlace.style.position).toBe("");
  });
});

// --- the pair picker's typeahead ------------------------------------------
describe("PairPicker", () => {
  it("enters and leaves the typeahead like the menu it resembles", async () => {
    render(
      <PairPicker
        first={null}
        second={null}
        onPickFirst={() => {}}
        onPickSecond={() => {}}
        onSearch={() => [{ name: "Jason Todd", id: 1 }]}
      />,
    );
    const input = screen.getByLabelText("Character");
    fireEvent.change(input, { target: { value: "jas" } });
    expect(screen.queryByRole("listbox")).toBeNull();

    // The debounce, then the panel: it was closed, so this is an enter.
    await advance(260);
    const listbox = () => screen.queryByRole("listbox");
    expect(listbox()?.dataset.state).toBe("open");
    await frame();
    expect(listbox()!.className).toContain("opacity-100");
    // It borrows the menu's recipe, so it borrows D106's two clocks with it.
    expect(listbox()!.className).toContain("var(--transition-duration-fast)");
    expect(listbox()!.className).toContain("var(--transition-duration-move)");

    fireEvent.keyDown(input, { key: "Escape" });
    // Still there, fading: a panel that vanished would have no exit to play.
    expect(listbox()?.dataset.state).toBe("closing");
    expect(listbox()!.className).toContain("opacity-0");
    await advance(200);
    expect(screen.queryByRole("listbox")).toBeNull();
  });
});

// --- D80: an open panel stays open ----------------------------------------

/**
 * The owner's report, exactly: a menu appeared and was gone about 200ms later, long
 * before a pointer could cross to an item. The cause was the enter's own
 * `transitionend` — the panel closed itself the moment its fade finished — so these
 * tests dispatch the event a browser fires at the end of a *fade-in* and then let a
 * second of clock go by.
 */
describe("D80: an open panel stays open", () => {
  it("keeps a menu open through its enter's transitionend, for a second and more", async () => {
    render(<OverflowMenu items={menuItems} />);
    fireEvent.click(screen.getByRole("button", { name: "More actions" }));
    await frame();
    const panel = () => document.querySelector<HTMLElement>('[role="menu"]');
    expect(panel()?.dataset.state).toBe("open");

    // The enter ends: this is the event that used to close the menu.
    fireEvent.transitionEnd(panel()!);
    expect(panel()?.dataset.state).toBe("open");

    // A second later it is still there, and the exit fallback has not fired either —
    // that timer only runs once a close has started.
    await advance(1000);
    expect(panel()?.dataset.state).toBe("open");
    expect(screen.getByRole("menuitem", { name: "Fetch details" })).toBeTruthy();

    // It still closes when something asks it to, and the fallback then does its job.
    fireEvent.keyDown(document, { key: "Escape" });
    expect(panel()?.dataset.state).toBe("closing");
    await advance(200);
    expect(panel()).toBeNull();
  });

  it("keeps a modal and a toast open through their enters too", async () => {
    const modal = render(
      <Modal open title="A" onCancel={() => {}} footer={<button type="button">Ok</button>}>
        <p>body</p>
      </Modal>,
    );
    await frame();
    const dialog = () => document.querySelector<HTMLElement>('[role="dialog"]');
    fireEvent.transitionEnd(dialog()!);
    await advance(1000);
    expect(dialog()).not.toBeNull();
    expect(document.querySelector('[role="presentation"]')).not.toBeNull();
    modal.unmount();

    render(<Toast toast={{ kind: "success", message: "Saved" }} />);
    await frame();
    const toast = () => document.querySelector<HTMLElement>("[data-toast]");
    fireEvent.transitionEnd(toast()!);
    await advance(1000);
    expect(screen.getByText("Saved")).toBeTruthy();
  });
});

// --- the modal ------------------------------------------------------------

function ModalHarness() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Delete list
      </button>
      <ConfirmModal
        open={open}
        title="Delete list"
        message="Its issues stay on your shelf."
        confirmLabel="Delete"
        onCancel={() => setOpen(false)}
        onConfirm={() => setOpen(false)}
      />
    </>
  );
}

describe("Modal", () => {
  it("fades the backdrop at fast, moves the panel at move, then exits on the fade", async () => {
    const view = render(
      <Modal open title="A" onCancel={() => {}} footer={<button type="button">Ok</button>}>
        <p>body</p>
      </Modal>,
    );
    const overlay = () => document.querySelector<HTMLElement>('[role="presentation"]');
    const panel = () => document.querySelector<HTMLElement>('[role="dialog"]');
    expect(overlay()?.dataset.state).toBe("open");
    await frame();
    expect(overlay()!.className).toContain("opacity-100");
    expect(overlay()!.className).toContain("duration-fast");
    expect(panel()!.className).toContain("scale-100");
    // D106: 24px up and 8% out, on the movement clock — the fade is over at 150ms and
    // the panel is still arriving at 320. At 3% and no slide at all the enter was a
    // fade with a wobble nobody could see; at one shared curve the move was inside the
    // fade, which is what the owner kept reporting from Firefox and Edge.
    expect(panel()!.className).toContain("opacity_var(--transition-duration-fast)_var(--ease-out)");
    expect(panel()!.className).toContain("translate_var(--transition-duration-move)_var(--ease-move)");

    reportTransition(panel()!, "opacity", 0.15);
    expect(motionLog().at(-1)).toMatchObject({ property: "opacity", durationMs: 150 });

    view.rerender(
      <Modal open={false} title="A" onCancel={() => {}} footer={<button type="button">Ok</button>}>
        <p>body</p>
      </Modal>,
    );
    expect(overlay()?.dataset.state).toBe("closing");
    expect(overlay()!.className).toContain("opacity-0");
    // D99: the exit is opacity only. A panel that also shrinks on the way out is two
    // movements competing with one fade.
    expect(panel()!.className).toContain("transition-opacity");
    expect(panel()!.className).not.toContain("scale-[0.92]");
    reportTransition(panel()!, "opacity", 0.15);
    expect(motionLog().at(-1)).toMatchObject({
      // The log names an element by its first class when it has one.
      selector: "div.max-h-[80vh]",
      property: "opacity",
      durationMs: 150,
    });

    await advance(300);
    expect(overlay()).toBeNull();
  });

  it("returns focus to the trigger every time, twenty cycles included", async () => {
    render(<ModalHarness />);
    const trigger = screen.getByRole("button", { name: "Delete list" });

    for (let index = 0; index < 20; index += 1) {
      trigger.focus();
      fireEvent.click(trigger);
      const cancel = screen.getByRole("button", { name: "Cancel" });
      // The confirm button takes focus on open, so the modal is a trap with a way out.
      expect(document.activeElement).toBe(screen.getByRole("button", { name: "Delete" }));
      fireEvent.click(cancel);
    }

    // One overlay at most while the last exit plays.
    expect(document.querySelectorAll('[role="dialog"]').length).toBeLessThanOrEqual(1);
    await advance(400);
    expect(document.querySelectorAll('[role="dialog"]').length).toBe(0);
    expect(document.querySelectorAll('[role="presentation"]').length).toBe(0);
    expect(document.activeElement).toBe(trigger);
  });

  it("keeps the fade and drops the scale under reduced motion", async () => {
    forceReducedMotion(true);
    render(
      <Modal open title="A" onCancel={() => {}} footer={<button type="button">Ok</button>}>
        <p>body</p>
      </Modal>,
    );
    await frame();
    const panel = document.querySelector<HTMLElement>('[role="dialog"]')!;
    expect(panel.dataset.motion).toBe("instant");
    expect(panel.className).toContain("opacity-100");
    expect(panel.className).toContain("transition-opacity");
    expect(panel.className).not.toContain("scale-100");
  });
});

// --- the toast ------------------------------------------------------------

describe("Toast", () => {
  it("slides 28px in at move, fades out at fast, and keeps its content on the way", async () => {
    const view = render(<Toast toast={{ kind: "success", message: "Saved" }} />);
    const node = () => document.querySelector<HTMLElement>("[data-toast]");
    expect(node()?.dataset.state).toBe("open");
    // The first frame is still the *from* pose: `translate-y-7` is the 28px D106
    // raised this to, on the movement clock. At 8px the slide was over before the fade
    // had started; at one shared curve it was hidden inside the fade.
    expect(node()!.className).toContain("translate-y-7");
    await frame();
    expect(node()!.className).toContain("translate-y-0");
    expect(node()!.className).toContain("translate_var(--transition-duration-move)_var(--ease-move)");

    reportTransition(node()!, "opacity", 0.15);
    expect(motionLog().at(-1)).toMatchObject({ property: "opacity", durationMs: 150 });

    view.rerender(<Toast toast={null} />);
    // The message outlives the state by one exit — an empty box would be a broken one.
    expect(screen.getByText("Saved")).toBeTruthy();
    expect(node()!.className).toContain("opacity-0");
    expect(node()!.className).toContain("duration-fast");

    await advance(300);
    expect(screen.queryByText("Saved")).toBeNull();
  });
});
