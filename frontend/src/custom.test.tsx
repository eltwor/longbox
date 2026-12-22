import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { UserEvent } from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { monthTitle } from "./lib/history";
import { type RecordedCall as Recorded, recordFetch, recorded, requireEnv, stopRecording } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
// Present when the driver started the server with M27's gate on. The gate is the
// app's, not the test's: a call without the cookie would be a 401, so passing it
// is what proves the page works behind it.
const token = process.env.LONGBOX_TEST_TOKEN;
const editionName = process.env.LONGBOX_TEST_EDITION_NAME ?? "";
const editionFormat = process.env.LONGBOX_TEST_FORMAT ?? "";
const issueA = Number(process.env.LONGBOX_TEST_ISSUE_A);
const issueB = Number(process.env.LONGBOX_TEST_ISSUE_B);
const labelA = process.env.LONGBOX_TEST_LABEL_A ?? "";
const labelB = process.env.LONGBOX_TEST_LABEL_B ?? "";
const volumeLabel = process.env.LONGBOX_TEST_VOLUME_LABEL ?? "";
const month = process.env.LONGBOX_TEST_MONTH ?? "";

function calls(method: string, prefix: string, exact = false): Recorded[] {
  return recorded.filter(
    (call) =>
      call.method === method &&
      (exact
        ? call.url === `${apiBase}${prefix}`
        : call.url.startsWith(`${apiBase}${prefix}`)),
  );
}

function element(container: HTMLElement, selector: string): HTMLElement {
  const found = container.querySelector(selector);
  if (!(found instanceof HTMLElement)) throw new Error(`${selector} is missing`);
  return found;
}

function historyGroup(container: HTMLElement, label: string): HTMLElement {
  const groups = Array.from(
    container.querySelectorAll<HTMLElement>("[data-history-group]"),
  );
  const found = groups.find(
    (group) => group.getAttribute("data-history-label") === label,
  );
  if (!found) {
    throw new Error(`no history group labelled ${label}`);
  }
  return found;
}

/** A History row is folded: open it, and open any run of pills it collapses. */
async function expandRow(user: UserEvent, row: HTMLElement): Promise<HTMLElement[]> {
  const chevron = row.querySelector<HTMLElement>('button[aria-label^="Expand"]');
  if (!chevron) throw new Error("the row has no chevron");
  await user.click(chevron);
  for (;;) {
    const run = row.querySelector<HTMLElement>("[data-run]");
    if (!run) break;
    await user.click(run);
  }
  return Array.from(row.querySelectorAll<HTMLElement>("[data-history-issue]"));
}

// A real fetch, recorded and passed through. Nothing here is stubbed: the status
// each assertion reads is the one uvicorn returned.
beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  if (token) setSessionToken(token);
  recordFetch();
});

afterEach(() => {
  cleanup();
  stopRecording();
});

async function openHistory(
  user: UserEvent,
  container: HTMLElement,
): Promise<HTMLElement> {
  await user.click(screen.getByRole("link", { name: "History" }));
  const panel = await waitFor(() => element(container, '[data-view-panel="history"]'), {
    timeout: 15_000,
  });
  const title = monthTitle(month);
  const accordion = await waitFor(
    () => {
      const found = Array.from(
        panel.querySelectorAll<HTMLElement>('[data-component="MonthAccordion"]'),
      ).find((section) => section.querySelector("h2")?.textContent === title);
      if (!found) throw new Error(`no ${title} accordion`);
      return found;
    },
    { timeout: 15_000 },
  );
  const button = element(accordion, "button[aria-expanded]");
  if (button.getAttribute("aria-expanded") !== "true") await user.click(button);
  await waitFor(
    () => {
      if (button.getAttribute("aria-expanded") !== "true")
        throw new Error(`${title} is still closed`);
    },
    { timeout: 15_000 },
  );
  return panel;
}

async function openEditions(
  user: UserEvent,
  container: HTMLElement,
): Promise<HTMLElement> {
  await user.click(screen.getByRole("link", { name: "Editions" }));
  return waitFor(() => element(container, '[data-view-panel="editions"]'), {
    timeout: 20_000,
  });
}

async function addIssue(
  user: UserEvent,
  pane: HTMLElement,
  label: string,
  issueId: number,
): Promise<void> {
  const filter = within(pane).getByLabelText("Add a shelf issue");
  await user.clear(filter);
  await user.type(filter, label);
  // The Add button is disabled while the book is writing, so a click that lands
  // between the previous write's POST and its reload is swallowed. Wait for the
  // button to be clickable, not merely present.
  const add = await waitFor(
    () => {
      const found = element(
        pane,
        `[data-add-contents-issue="${issueId}"]`,
      ) as HTMLButtonElement;
      if (found.disabled) throw new Error("the book is still writing");
      return found;
    },
    { timeout: 20_000 },
  );
  await user.click(add);
}

describe("custom editions against the real API", () => {
  it("creates a book in the Owned tab, fills it, then un-owns it", async () => {
    const user = userEvent.setup();
    const library = await fetchLibrary();
    const view = render(<LibraryPage data={library} />);

    // --- Create it through the page's inline form -------------------------
    let panel = await openEditions(user, view.container);
    await user.click(within(panel).getByRole("button", { name: "New edition" }));
    await user.type(
      within(panel).getByLabelText("New edition name"),
      editionName,
    );
    // D21 renamed this field: it is the book's kind, and D69 made it a select of the
    // words the library already uses. "custom hardcover" is nobody's word, so it is
    // typed into the field "Custom…" reveals (the option list itself is asserted in
    // the D21 test).
    const kind = within(panel).getByLabelText("Kind") as HTMLSelectElement;
    const customOption = Array.from(kind.options).find(
      (option) => option.textContent === "Custom…",
    );
    if (!customOption) throw new Error("the kind select offers no Custom…");
    await user.selectOptions(kind, customOption.value);
    await user.type(
      await waitFor(() =>
        within(panel).getByLabelText("Kind (custom)"),
      ),
      editionFormat,
    );
    await user.click(within(panel).getByRole("button", { name: "Create" }));

    await waitFor(
      () => {
        const posts = calls("POST", "/user-editions", true);
        expect(posts.length).toBe(1);
        expect(posts[0]?.status).toBe(201);
      },
      { timeout: 20_000 },
    );
    const sent = JSON.parse(
      calls("POST", "/user-editions", true)[0]?.body ?? "{}",
    ) as { name?: string; format?: string | null };
    expect(sent.name).toBe(editionName);
    expect(sent.format).toBe(editionFormat);

    // The new book opens in the pane, named the way the page names a book.
    const pane = await waitFor(
      () => element(panel, '[data-edition-pane^="custom:"]'),
      { timeout: 20_000 },
    );
    const editionId = Number(pane.getAttribute("data-edition-pane")?.split(":")[1]);
    expect(editionId).toBeGreaterThan(0);
    expect(element(pane, "[data-edition-title]").textContent).toContain(
      editionName,
    );
    expect(element(pane, "[data-edition-title]").textContent).toContain(
      editionFormat,
    );
    expect(element(pane, "[data-edition-stats]").textContent).toContain("0 read");

    // --- Two issues, added from the pane ---------------------------------
    await addIssue(user, pane, labelA, issueA);
    await waitFor(
      () => {
        const posts = calls("POST", `/user-editions/${editionId}/issues`);
        expect(posts.length).toBe(1);
        expect(posts[0]?.status).toBe(201);
      },
      { timeout: 20_000 },
    );
    await waitFor(() => element(pane, `[data-contents-issue="${issueA}"]`), {
      timeout: 20_000,
    });

    await addIssue(user, pane, labelB, issueB);
    await waitFor(
      () => {
        const posts = calls("POST", `/user-editions/${editionId}/issues`);
        expect(posts.length).toBe(2);
        expect(posts[1]?.status).toBe(201);
      },
      { timeout: 20_000 },
    );
    await waitFor(
      () => {
        expect(pane.querySelectorAll("[data-contents-issue]").length).toBe(2);
      },
      { timeout: 20_000 },
    );

    // --- History groups under it -----------------------------------------
    let history = await openHistory(user, view.container);
    const customRow = await waitFor(
      () => historyGroup(history, `${editionName} (${editionFormat})`),
      { timeout: 20_000 },
    );
    expect(customRow.getAttribute("data-history-custom")).toBe("true");
    expect(customRow.textContent?.toLowerCase()).toContain("custom");
    expect(await expandRow(user, customRow)).toHaveLength(2);

    // --- Remove one issue from the book ----------------------------------
    // The top nav is a fresh entry, so the book has to be chosen again.
    panel = await openEditions(user, view.container);
    const masterAgain = await waitFor(
      () => {
        const rows = Array.from(
          panel.querySelectorAll<HTMLElement>('[data-component="MasterRow"]'),
        );
        const found = rows.find((item) => item.textContent?.includes(editionName));
        if (!found) throw new Error("the custom row is missing");
        return found;
      },
      { timeout: 20_000 },
    );
    await user.click(masterAgain);
    const paneAgain = await waitFor(
      () => element(panel, `[data-edition-pane="custom:${editionId}"]`),
      { timeout: 20_000 },
    );
    await waitFor(() => element(paneAgain, `[data-remove-contents-issue="${issueB}"]`), {
      timeout: 20_000,
    });
    await user.click(element(paneAgain, `[data-remove-contents-issue="${issueB}"]`));
    await waitFor(
      () => {
        const deletes = calls(
          "DELETE",
          `/user-editions/${editionId}/issues/${issueB}`,
          true,
        );
        expect(deletes.length).toBe(1);
        expect(deletes[0]?.status).toBe(204);
      },
      { timeout: 20_000 },
    );
    await waitFor(
      () => {
        expect(
          paneAgain.querySelector(`[data-contents-issue="${issueB}"]`),
        ).toBeNull();
        expect(paneAgain.querySelectorAll("[data-contents-issue]").length).toBe(1);
      },
      { timeout: 20_000 },
    );

    // --- Un-own it from its own pane, and the issue falls back ------------
    // The toggle is disabled while the previous write is still in flight, so wait
    // for the pane to be idle before pressing it.
    await waitFor(
      () => {
        const toggle = element(paneAgain, `[data-owned-toggle="${editionId}"]`);
        expect(toggle.hasAttribute("disabled")).toBe(false);
      },
      { timeout: 20_000 },
    );
    await user.click(element(paneAgain, `[data-owned-toggle="${editionId}"]`));
    await waitFor(
      () => {
        const puts = calls("PUT", `/user-editions/${editionId}/owned`, true);
        expect(puts.length).toBe(1);
        expect(puts[0]?.status).toBe(200);
        expect(puts[0]?.body).toBe(JSON.stringify({ owned: false }));
      },
      { timeout: 20_000 },
    );
    // It stays on the page: the Owned tab is the only place a custom book lives,
    // so un-owning it must not make it vanish.
    await waitFor(
      () => {
        expect(element(paneAgain, "[data-edition-stats]").textContent).toContain(
          "not owned",
        );
      },
      { timeout: 20_000 },
    );

    history = await openHistory(user, view.container);
    const volumeRow = await waitFor(
      () => {
        expect(
          Array.from(history.querySelectorAll("[data-history-group]")).some(
            (group) => group.getAttribute("data-history-custom") === "true",
          ),
        ).toBe(false);
        return historyGroup(history, volumeLabel);
      },
      { timeout: 20_000 },
    );
    expect(volumeRow.getAttribute("data-history-custom")).toBe("false");
    const fallenBack = await expandRow(user, volumeRow);
    expect(
      fallenBack.some(
        (chip) => chip.getAttribute("data-history-issue") === String(issueA),
      ),
    ).toBe(true);

    // The rehearsed script, in order, for the milestone report.
    console.log(
      "REQUESTS " +
        JSON.stringify(
          recorded.map(
            (call) =>
              `${call.method} ${call.url.replace(apiBase ?? "", "")} ${call.status}`,
          ),
        ),
    );
  }, 240_000);
});
