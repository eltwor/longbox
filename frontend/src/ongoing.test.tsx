import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { VolumeView } from "./VolumeView";
import { recordFetch, recorded, requireEnv, stopRecording, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
/** A volume GCD still calls current, and the one with no series link at all. */
const currentVolume = Number(process.env.LONGBOX_TEST_CURRENT_VOLUME ?? "0");
const currentName = process.env.LONGBOX_TEST_CURRENT_NAME ?? "";
const unlinkedVolume = Number(process.env.LONGBOX_TEST_UNLINKED_VOLUME ?? "0");
const unlinkedName = process.env.LONGBOX_TEST_UNLINKED_NAME ?? "";
const ongoingTotal = Number(process.env.LONGBOX_TEST_ONGOING ?? "0");
const unknownTotal = Number(process.env.LONGBOX_TEST_UNKNOWN ?? "0");

function element(root: HTMLElement, selector: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(selector);
  if (!found) throw new Error(`no element for ${selector}`);
  return found;
}

/**
 * The card's own link. D18 put the cover editor beside the link as a sibling —
 * a button inside a button is not valid HTML — so `[data-cv-volume]` is now the
 * wrapper around both: clicking the wrapper does nothing, and the card's state
 * flags (`data-enriched`, `data-ongoing`) live on the button it wraps.
 */
function cardLink(card: HTMLElement): HTMLElement {
  // D70: the card's own control is the anchor with the volume's address, beside the
  // cover editor; `data-ongoing` still marks whichever element the card drew.
  const link = card.querySelector<HTMLElement>("a[href], button:not([data-cover-edit])");
  if (!link) throw new Error(`the card for ${card.dataset.cvVolume} has no link`);
  return link;
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  // M27's gate is live: every call but /health carries this cookie.
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  // Start on the Library: the URL is the address bar's own state, not a leftover.
  window.history.replaceState(null, "", "/index.html#/library");
  recordFetch();
});

afterEach(() => {
  cleanup();
  stopRecording();
});

describe("D11: the ongoing badge and the refresh, against the real API", () => {
  it("marks a current volume on the card, the header and the discover card", async () => {
    const user = userEvent.setup();
    const library = await fetchLibrary();
    const view = render(<LibraryPage data={library} />);

    // --- the Library card -------------------------------------------------
    const grid = await wait(() => {
      const found = view.container.querySelector<HTMLElement>("[data-volume-grid]");
      if (!found || !found.querySelector("[data-volume-card]"))
        throw new Error("the library grid did not render");
      return found;
    });

    // Every card states its state in a data attribute, so an unlinked volume is
    // provably "unknown" and never silently drawn as finished.
    await wait(() => {
      const states = Array.from(
        grid.querySelectorAll<HTMLElement>("[data-volume-card] [data-component=\"VolumeCard\"]"),
      ).map((item) => item.dataset.ongoing);
      if (!states.includes("true")) throw new Error("no card is ongoing");
      expect(states.filter((state) => state === "unknown").length).toBeLessThanOrEqual(
        unknownTotal,
      );
    });

    const ongoingCards = Array.from(
      grid.querySelectorAll<HTMLElement>('[data-component="VolumeCard"][data-ongoing="true"]'),
    );
    expect(ongoingCards.length).toBeGreaterThan(0);
    // The badge itself: the State badge's 11px uppercase line, saying Ongoing.
    for (const item of ongoingCards) {
      const badge = element(item, "[data-ongoing]");
      expect(badge).not.toBeNull();
    }
    expect(ongoingCards[0]!.textContent).toMatch(/ongoing/i);

    // D115: the badge moved off the scrim into the cover's top-left corner, and on a
    // phone it is the icon alone — the label keeps the name for a screen reader, and
    // the corner is the badge's own, under the card's controls so a hover covers it.
    for (const item of ongoingCards) {
      const corner = element(item, "[data-card-ongoing]");
      expect(corner.className).toContain("left-2 top-2");
      expect(corner.className).toContain("z-0");
      expect(item.querySelector("[data-card-scrim] [data-ongoing]")).toBeNull();
      const badge = element(corner, "[data-ongoing]");
      expect(badge.getAttribute("aria-label")).toBe("Ongoing");
      // D131: white type on somebody else's cover takes the one text shadow there is.
      // It is a text property and inherits, so the span carries it for the label.
      expect(badge.className).toContain("text-shadow-cover");
      const label = element(badge, "[data-ongoing-label]");
      expect(label.className).toContain("max-[48rem]:hidden");
    }

    // --- Refresh ongoing --------------------------------------------------
    const refresh = element(view.container, "[data-refresh-ongoing]");
    expect(refresh.textContent).toBe("Refresh ongoing");
    await user.click(refresh);
    await wait(() => {
      const text = view.container.textContent ?? "";
      if (!/Checked 12 volumes in 1 call/.test(text))
        throw new Error(`the toast did not state the plan: ${text.slice(0, 200)}`);
    });
    const posted = recorded.filter((call) => call.url.includes("/volumes/refresh"));
    expect(posted).toHaveLength(1);
    expect(posted[0]!.method).toBe("POST");
    expect(posted[0]!.status).toBe(202);
    expect(posted[0]!.url).toContain("only=current");

    // --- the Discover card and the chip -----------------------------------
    await user.click(screen.getByRole("link", { name: "Discover" }));
    const discover = await wait(() => {
      const found = view.container.querySelector<HTMLElement>('[data-view-panel="discover"]');
      if (!found || !found.querySelector("[data-cv-volume]"))
        throw new Error("the discover grid did not render");
      return found;
    });

    const chip = await wait(() => {
      const found = discover.querySelector<HTMLElement>("[data-ongoing-chip]");
      if (!found) throw new Error("no Ongoing chip");
      return found;
    });
    expect(chip.textContent).toContain(`Ongoing · ${ongoingTotal}`);

    await user.click(within(chip).getByRole("button"));
    const filtered = await wait(() => {
      const cards = Array.from(
        discover.querySelectorAll<HTMLElement>("[data-cv-volume]"),
      );
      if (cards.length !== ongoingTotal)
        throw new Error(`${cards.length} cards for ${ongoingTotal} ongoing volumes`);
      // D33: the state lives on the shared card's own root, which is where the
      // Library card states it too.
      if (
        cards.some(
          (item) =>
            item.querySelector<HTMLElement>('[data-component="VolumeCard"]')
              ?.dataset.ongoing !== "true",
        )
      )
        throw new Error("the Ongoing chip left a volume that is not current");
      return cards;
    });
    // The chip asked the server, and the server answered with the flag itself.
    const asked = recorded.filter((call) => call.url.includes("ongoing=true"));
    expect(asked.length).toBeGreaterThan(0);
    expect(filtered.every((item) => item.textContent?.includes("On shelf"))).toBe(true);

    // --- the volume page header -------------------------------------------
    const detective = await wait(() => {
      const found = discover.querySelector<HTMLElement>(
        `[data-cv-volume="${currentVolume}"]`,
      );
      if (!found) throw new Error(`${currentName} is not in the ongoing grid`);
      return found;
    });
    expect(element(detective, "[data-ongoing]").textContent).toMatch(/ongoing/i);
    await user.click(cardLink(detective));

    const header = await wait(() => {
      const panel = view.container.querySelector<HTMLElement>('[data-view-panel="volume"]');
      const found =
        panel?.querySelector<HTMLElement>("[data-component=\"EntityHeader\"]") ??
        view.container.querySelector<HTMLElement>("[data-component=\"EntityHeader\"]");
      if (!found || !found.querySelector("[data-header-badges]"))
        throw new Error("the volume header did not render");
      return found;
    });
    const badges = element(header, "[data-header-badges]");
    expect(badges.dataset.ongoing).toBe("true");
    // D131: the header badge sits on the tint wash, not on artwork, so it stays
    // shadowless — the shadow is the card's problem alone.
    expect(element(badges, "[data-ongoing]").className).not.toContain("text-shadow-cover");
    expect(badges.textContent).toMatch(/ongoing/i);
    expect(badges.textContent).toMatch(/on shelf/i);

    // --- an unlinked volume says nothing about the run --------------------
    // No series link, so nothing states whether the run is over: the header shows
    // the shelf badge and no ONGOING at all, and says so in its data attribute.
    cleanup();
    const unlinkedView = render(
      <VolumeView cvVolumeId={unlinkedVolume} onBack={() => undefined} />,
    );
    const unlinkedHeader = await wait(() => {
      const found = unlinkedView.container.querySelector<HTMLElement>(
        "[data-header-badges]",
      );
      if (!found) throw new Error(`${unlinkedName}'s header did not render`);
      return found;
    });
    expect(unlinkedHeader.dataset.ongoing).toBe("unknown");
    // Nothing to say, so nothing is said: no ONGOING line, and this volume is not
    // on the shelf either, so no shelf badge.
    expect(unlinkedHeader.textContent).not.toMatch(/ongoing/i);
    expect(unlinkedHeader.querySelector("[data-ongoing]")).toBeNull();

    console.log(`REQUESTS ${JSON.stringify(recorded)}`);
  }, 240_000);
});
