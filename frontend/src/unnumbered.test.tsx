/**
 * D189: an unnumbered issue prints as `#1`, and only its label changes.
 *
 * GCD files an issue it has no number for as `[nn]` — 116,800 rows, five of them
 * canonical issues on this shelf. DESIGN.md pattern 2 permits one exception to
 * "the number exactly as stored": the reader sees `#1`. Everything else keeps the
 * stored value, which is what these pins are for — the chip's `data-issue-number`,
 * the card's `title`, and the run rule, so a displayed `#1` never merges into a
 * real `#1`'s run.
 *
 * The components are the real ones and the props are the shapes the pages pass;
 * nothing here is a page, so no server is involved.
 */
import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render } from "@testing-library/react";

import { IssueCard } from "./components/ui/IssueCard";
import { IssueGridCard } from "./components/ui/IssueScroller";
import { IssuePillList, type PillIssue } from "./components/ui/IssuePillList";

const unnumbered: PillIssue = {
  number: "[nn]",
  read: true,
  link: { href: "#/issues/2435" },
};

function chips(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>("[data-issue-number]"));
}

afterEach(cleanup);

describe("the pill list prints an unnumbered issue as #1", () => {
  it("shows #1 while the chip still carries [nn]", () => {
    const { container } = render(<IssuePillList issues={[unnumbered]} />);
    const [chip] = chips(container);
    expect(chip.textContent).toBe("#1");
    expect(chip.getAttribute("data-issue-number")).toBe("[nn]");
    // The link is the issue's address, so the stored number never had to be parsed.
    expect(chip.getAttribute("href")).toBe("#/issues/2435");
  });

  it("keeps a real #1 a separate chip, never one collapsed run", () => {
    const { container } = render(
      <IssuePillList
        issues={[
          { number: "1", read: true, link: { href: "#/issues/1" } },
          unnumbered,
        ]}
      />,
    );
    const [real, oneShot] = chips(container);
    expect(chips(container)).toHaveLength(2);
    expect(real.textContent).toBe("#1");
    expect(oneShot.textContent).toBe("#1");
    expect(real.getAttribute("data-issue-number")).toBe("1");
    expect(oneShot.getAttribute("data-issue-number")).toBe("[nn]");
    // Two chips and no range pill: a displayed #1 is not a member of #1's run.
    expect(container.querySelector("[data-run]")).toBeNull();
  });

  it("leaves an unnumbered issue out of a run of three", () => {
    const { container } = render(
      <IssuePillList
        issues={[
          { number: "1", read: true },
          { number: "2", read: true },
          { number: "3", read: true },
          unnumbered,
        ]}
      />,
    );
    // The run collapses on the stored numbers and says so in its own data attribute;
    // the unnumbered chip stands beside it, printing the same `#1`.
    const run = container.querySelector("[data-run]");
    expect(run?.getAttribute("data-run")).toBe("#1–#3");
    const oneShot = chips(container).find(
      (chip) => chip.getAttribute("data-issue-number") === "[nn]",
    );
    expect(oneShot?.textContent).toBe("#1");
  });
});

describe("both issue cards print an unnumbered issue as #1", () => {
  it("shows #1 in the scroller card's serif figure", () => {
    const { container } = render(
      <IssueCard
        number="[nn]"
        title="Batman: Ego"
        read={false}
        link={{ href: "#/issues/2435" }}
      />,
    );
    const figure = Array.from(container.querySelectorAll("p")).find(
      (node) => node.textContent === "#1",
    );
    expect(figure).toBeDefined();
    // The address keeps the issue, not the number: the link never had `[nn]` in it.
    expect(container.querySelector("a")?.getAttribute("href")).toBe("#/issues/2435");
  });

  it("shows #1 on the wall thumbnail and keeps [nn] in its title", () => {
    const { container } = render(
      <IssueGridCard
        volumeName="Batman: Ego"
        number="[nn]"
        read={false}
        href="#/issues/2435"
      />,
    );
    const printed = Array.from(container.querySelectorAll("p")).filter(
      (node) => node.textContent === "#1",
    );
    expect(printed).toHaveLength(1);
    // Pattern 13b: the volume title is the card's `title`, carried as stored.
    const titled = Array.from(container.querySelectorAll("[title]")).map(
      (node) => node.getAttribute("title") ?? "",
    );
    expect(titled.some((value) => value.includes("Batman: Ego #[nn]"))).toBe(true);
  });
});
