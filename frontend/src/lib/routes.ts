/**
 * D52: what a route would cost, asked before the click.
 *
 * Every view fetches on mount; a hover that asks the same question a moment early
 * makes the click free. This is the map from an address to the reads behind it —
 * the same reads the view makes, in the same functions, so a prefetch cannot warm a
 * URL the page will not ask for.
 *
 * `intent()` is what makes it safe to call on every hover: when the URL is cached or
 * already on its way, nothing is sent at all.
 */
import {
  fetchCharacter,
  fetchCreator,
  fetchDiscovery,
  fetchEditionContents,
  fetchEditions,
  fetchHistoryMonths,
  fetchIssueDetail,
  fetchVolumePage,
} from "../api";
import { intent } from "./cache";
import { parseSelection } from "./editions";

/** The page sizes the views ask with; a prefetch has to name the same ones. */
const DISCOVER_PAGE = 50;
const EDITIONS_PAGE = 50;

/**
 * Warm the reads behind an in-app address (`#/volumes/1`, `#/issues/2`, …).
 *
 * An address this file does not know is not an error: the click will fetch it, and
 * an unknown route is a link to a page that is not a view.
 */
export function prefetchRoute(href: string): void {
  const path = href.replace(/^#/, "").split("?")[0];
  const query = href.includes("?") ? href.slice(href.indexOf("?") + 1) : "";
  const parts = path.split("/").filter(Boolean);

  if (parts.length === 0) return;
  const [head, id] = parts;
  const numeric = id === undefined ? null : Number(id);

  if (head === "volumes" && numeric !== null && Number.isFinite(numeric)) {
    intent(() => fetchVolumePage(numeric));
    return;
  }
  if (head === "issues" && numeric !== null && Number.isFinite(numeric)) {
    intent(() => fetchIssueDetail(numeric));
    return;
  }
  if (head === "characters" && numeric !== null && Number.isFinite(numeric)) {
    intent(() => fetchCharacter(numeric));
    return;
  }
  if (head === "creators" && numeric !== null && Number.isFinite(numeric)) {
    intent(() => fetchCreator(numeric));
    return;
  }
  if (head === "editions") {
    // `#/editions?ed=7` and `#/editions?ed=edition:7` open one book in the Browse
    // pane: two reads, the list row and the pane's contents. D93's issue-page rows
    // link with the explicit `edition:` form, so the address is read by
    // `parseSelection` — the same reader the page itself uses — rather than by a
    // second, number-only guess that would quietly warm nothing for the new shape.
    const book = parseSelection(new URLSearchParams(query).get("ed") ?? undefined);
    if (book !== null) {
      // The list row is the canonical list's; a custom book has no row there.
      if (book.kind === "edition") {
        intent(() => fetchEditions(1, EDITIONS_PAGE, "", "all", book.id));
      }
      intent(() => fetchEditionContents(book.kind, book.id));
    }
    return;
  }
  if (head === "discover") {
    intent(() => fetchDiscovery(1, DISCOVER_PAGE, "", false, false));
    return;
  }
  // R3: `/notifications` reads are uncached and always fresh on arrival, so a
  // hover prefetch would only be a duplicate uncached read.
  if (head === "history") {
    intent(() => fetchHistoryMonths());
  }
}
