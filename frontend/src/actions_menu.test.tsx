/**
 * D223 done-check, the parts jsdom can prove: the labelled trigger with the word cut
 * below `md` (owner request), the group headings, the sheet/popover switch, promoted
 * items leaving the panel on desktop, and the kept keyboard contract (Escape closes,
 * focus returns, an item click fires and closes).
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { IoRefreshOutline } from "react-icons/io5";

import { ActionsMenu, groupItems, type ActionItem } from "./components/ui/ActionsMenu";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  // @ts-expect-error jsdom has no matchMedia unless a test stubs it
  delete window.matchMedia;
});

const ITEMS: ActionItem[] = [
  { group: "Update", icon: IoRefreshOutline, label: "Refresh", onSelect: () => {} },
  { group: "Update", label: "Deep fetch", onSelect: () => {} },
  { label: "Export YAML", onSelect: () => {} },
];

describe("groupItems", () => {
  it("groups by first appearance and keeps ungrouped items headless", () => {
    const groups = groupItems(ITEMS);
    expect(groups.map((group) => group.title)).toEqual(["Update", undefined]);
    expect(groups[0].items.map((item) => item.label)).toEqual(["Refresh", "Deep fetch"]);
    expect(groups[1].items.map((item) => item.label)).toEqual(["Export YAML"]);
  });
});

describe("ActionsMenu trigger", () => {
  it("carries the label as accessible name and cuts the word below md", () => {
    render(<ActionsMenu items={ITEMS} />);
    const trigger = screen.getByRole("button", { name: "Actions" });
    expect(trigger.getAttribute("aria-haspopup")).toBe("menu");
    // The visible word is hidden below md — on a phone the chevron alone is the
    // trigger — while the accessible name stays "Actions" at both widths.
    const word = trigger.querySelector("span");
    expect(word?.textContent).toBe("Actions");
    expect(word?.className).toContain("hidden");
    expect(word?.className).toContain("md:inline");
    expect(trigger.querySelector("svg")).toBeTruthy();
  });
});

describe("ActionsMenu panel", () => {
  it("opens as a popover on desktop, groups items, fires and closes on click", async () => {
    const onSelect = vi.fn();
    render(<ActionsMenu items={[{ ...ITEMS[0], onSelect }]} />);
    fireEvent.click(screen.getByRole("button", { name: "Actions" }));
    const menu = await screen.findByRole("menu");
    expect(menu.getAttribute("data-layout")).toBe("popover");
    const group = menu.querySelector('[role="group"]');
    expect(group?.getAttribute("aria-label")).toBe("Update");
    expect(group?.textContent).toContain("Update");
    fireEvent.click(screen.getByRole("menuitem", { name: "Refresh" }));
    expect(onSelect).toHaveBeenCalledOnce();
    await waitFor(() => expect(screen.queryByRole("menu")).toBeNull());
  });

  it("Escape closes and returns focus to the trigger", async () => {
    render(<ActionsMenu items={ITEMS} />);
    const trigger = screen.getByRole("button", { name: "Actions" });
    fireEvent.click(trigger);
    await screen.findByRole("menu");
    fireEvent.keyDown(document.body, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("menu")).toBeNull());
    expect(document.activeElement).toBe(trigger);
  });

  it("renders as a bottom sheet when the viewport is below md", async () => {
    // Minimal matchMedia stub for the sheet query.
    window.matchMedia = vi.fn().mockReturnValue({
      matches: true,
      addEventListener: () => {},
      removeEventListener: () => {},
    });
    render(<ActionsMenu items={ITEMS} />);
    fireEvent.click(screen.getByRole("button", { name: "Actions" }));
    const menu = await screen.findByRole("menu");
    const host = menu.closest('[data-component="ActionsMenu"]');
    expect(host?.getAttribute("data-layout")).toBe("sheet");
    expect(menu.className).toContain("bottom-0");
  });

  it("promoted items leave the panel and render as visible buttons on desktop", async () => {
    const onSelect = vi.fn();
    render(
      <ActionsMenu
        items={[
          { group: "Update", label: "Refresh", promoted: true, onSelect },
          { group: "Update", label: "Deep fetch", onSelect: () => {} },
        ]}
      />,
    );
    // The promoted item is a plain button beside the trigger, not a menuitem.
    const promoted = screen.getByRole("button", { name: "Refresh" });
    fireEvent.click(promoted);
    expect(onSelect).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole("button", { name: "Actions" }));
    const menu = await screen.findByRole("menu");
    expect(screen.queryByRole("menuitem", { name: "Refresh" })).toBeNull();
    expect(screen.getByRole("menuitem", { name: "Deep fetch" })).toBeTruthy();
    expect(menu.textContent).not.toContain("Refresh");
  });
});
