import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { Pagination } from "./components/ui/Pagination";
import { PREFETCH_REST_MS } from "./lib/prefetch";

/**
 * D198: a page change lands at the top of the new page.
 *
 * The owner's report was "clicking next page leaves me at the bottom of the site": the
 * `?page=` in the URL changes but the route does not, so the router's own return-to-top
 * never fired. The reset therefore belongs to the control that turns the page, once,
 * and this file is that control's own test — the kit test next door pins its classes,
 * not what a click does.
 */

let scrolled: ReturnType<typeof vi.fn>;
let pages: number[];
let order: string[];

beforeEach(() => {
  scrolled = vi.fn(() => order.push("scroll"));
  pages = [];
  order = [];
  // jsdom does not implement scrolling; the suite-wide setup installs a no-op, so a
  // test that cares about the reset stubs it here (the same shape route_morph.test.tsx
  // uses for the router's own return-to-top).
  Object.defineProperty(window, "scrollTo", {
    configurable: true,
    writable: true,
    value: scrolled,
  });
});

afterEach(() => {
  cleanup();
});

function mount(page: number, pageCount: number): void {
  render(
    <Pagination
      page={page}
      pageCount={pageCount}
      onPage={(next) => {
        pages.push(next);
        // Read at the moment the page changes: the reset must not be the thing that
        // happens first, or a slow render would scroll the old page's bottom.
        order.push(`page:${next}:scrolls-so-far:${scrolled.mock.calls.length}`);
      }}
    />,
  );
}

describe("D198: a page change lands at the top", () => {
  it("turns the page, then returns to the top", async () => {
    const user = userEvent.setup();
    mount(2, 5);

    await user.click(screen.getByRole("button", { name: "Next" }));

    expect(pages).toEqual([3]);
    expect(scrolled).toHaveBeenCalledTimes(1);
    // The DESIGN.md call, exactly: both axes, default behaviour.
    expect(scrolled).toHaveBeenCalledWith({ top: 0, left: 0 });
    // Never smooth — the reader is going somewhere, not watching a thing travel.
    expect(scrolled.mock.calls[0][0]).not.toHaveProperty("behavior");
    // And it fires after onPage: the scroll that comes with the page change is the
    // new page's top, not the old page's.
    expect(order).toEqual(["page:3:scrolls-so-far:0", "scroll"]);
  });

  it("returns to the top going back as well", async () => {
    const user = userEvent.setup();
    mount(3, 5);

    await user.click(screen.getByRole("button", { name: "Prev" }));

    expect(pages).toEqual([2]);
    expect(scrolled).toHaveBeenCalledTimes(1);
    expect(scrolled).toHaveBeenCalledWith({ top: 0, left: 0 });
    expect(order).toEqual(["page:2:scrolls-so-far:0", "scroll"]);
  });

  it("does not move when the control cannot turn the page", async () => {
    const user = userEvent.setup();

    // First page: Prev is disabled, so there is no page change and no scroll.
    mount(1, 3);
    const prev = screen.getByRole("button", { name: "Prev" });
    expect(prev).toBeDisabled();
    await user.click(prev);
    expect(pages).toEqual([]);
    expect(scrolled).not.toHaveBeenCalled();

    cleanup();

    // Last page: Next is disabled, the same way.
    mount(3, 3);
    const next = screen.getByRole("button", { name: "Next" });
    expect(next).toBeDisabled();
    await user.click(next);
    expect(pages).toEqual([]);
    expect(scrolled).not.toHaveBeenCalled();
  });

  it("does not move when nothing was clicked at all", () => {
    mount(2, 5);
    expect(pages).toEqual([]);
    expect(scrolled).not.toHaveBeenCalled();
  });
});

/**
 * D199: the next page is asked for while the reader is deciding.
 *
 * D52/D59's rest rule: a pointer that stays on Next for one tenth of a second is
 * intent, a sweep across it is not, and a touch skips the wait entirely because the
 * tap is the decision. Keyboard focus is intent at once.
 */
describe("D199: when Next asks for the next page", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("waits for a rest, and calls it off when the pointer moves on", () => {
    vi.useFakeTimers();
    const prefetch = vi.fn();
    render(<Pagination page={2} pageCount={5} onPage={() => undefined} prefetchNext={prefetch} />);
    const next = screen.getByRole("button", { name: "Next" });

    fireEvent.pointerEnter(next, { pointerType: "mouse" });
    vi.advanceTimersByTime(PREFETCH_REST_MS - 1);
    expect(prefetch, "the rest was cut short").not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(prefetch).toHaveBeenCalledTimes(1);

    // A sweep across the control is not a page turn.
    fireEvent.pointerEnter(next, { pointerType: "mouse" });
    fireEvent.pointerLeave(next);
    vi.advanceTimersByTime(PREFETCH_REST_MS * 4);
    expect(prefetch).toHaveBeenCalledTimes(1);
  });

  it("does not wait for a touch", () => {
    vi.useFakeTimers();
    const prefetch = vi.fn();
    render(<Pagination page={2} pageCount={5} onPage={() => undefined} prefetchNext={prefetch} />);
    fireEvent.pointerEnter(screen.getByRole("button", { name: "Next" }), {
      pointerType: "touch",
    });
    vi.advanceTimersByTime(PREFETCH_REST_MS * 4);
    expect(prefetch, "a tap raced a prefetch it did not need").not.toHaveBeenCalled();
  });

  it("asks at once on keyboard focus", () => {
    const prefetch = vi.fn();
    render(<Pagination page={2} pageCount={5} onPage={() => undefined} prefetchNext={prefetch} />);
    fireEvent.focus(screen.getByRole("button", { name: "Next" }));
    expect(prefetch).toHaveBeenCalledTimes(1);
  });
});
