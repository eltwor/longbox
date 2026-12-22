import type { AnchorHTMLAttributes, MouseEvent, ReactNode } from "react";

import { useRestPrefetch } from "../../lib/prefetch";
import { startRouteChange } from "../../lib/viewTransition";

/**
 * D19: an entity reference, as a link.
 *
 * DESIGN.md calls these things links — pattern 1's title, pattern 2's chip,
 * pattern 7's person — and until now they were buttons that reached into the app
 * and changed its state, so there was no address to copy and no middle-click.
 * This is the anchor: a real `href` the browser understands, and a plain left
 * click handed to the app's own navigation so the view, the URL and the back
 * stack move together (M26's rule that the address bar mirrors the state).
 *
 * A modified click is left alone: the reader asked for a new tab, and that is what
 * the `href` is for.
 *
 * D52: hovering or focusing it warms the reads behind its address, so the click lands
 * on a page that is already answered. `prefetchRoute` is a no-op when the URL is
 * cached or in flight, so a reader who runs the mouse along a row of chips costs one
 * call per distinct target, not one per chip.
 */
export type LinkTo = {
  /** What the browser is given: the hash route, e.g. `#/volumes/166619`. */
  href: string;
  /**
   * What the app does on a plain click: navigate, and keep its back stack.
   *
   * D71: optional. A page that has an address is a link whether or not the caller
   * was handed a navigation callback — the browser follows the hash either way, and
   * the router hears it as a `hashchange`. An address is the page's, not the
   * caller's.
   */
  onOpen?: () => void;
};

/** A volume page, by the catalogue's own volume id — the id the route carries. */
export function volumeHref(cvVolumeId: number): string {
  return `#/volumes/${cvVolumeId}`;
}

/** An issue page, by the shelf's canonical issue id. */
export function issueHref(canonicalIssueId: number): string {
  return `#/issues/${canonicalIssueId}`;
}

/** A character page, by the person's canonical id. */
export function characterHref(canonicalCharacterId: number): string {
  return `#/characters/${canonicalCharacterId}`;
}

/** A creator page, by the person's canonical id. */
export function creatorHref(canonicalCreatorId: number): string {
  return `#/creators/${canonicalCreatorId}`;
}

/**
 * A collected edition, selected in the Editions pane (D36's `?ed=`, D77's rule that
 * the address selects the book).
 *
 * The kind is in the address because the two id spaces overlap: `?ed=7` is canonical
 * edition 7, and one of the owner's own books is `?ed=custom:7`. A caller that only
 * ever means a derived book says so, and the reader of the URL — `parseSelection` —
 * reads it back the same way.
 */
export function editionHref(
  kind: "edition" | "custom",
  canonicalEditionId: number,
): string {
  return `#/editions?ed=${kind}:${canonicalEditionId}`;
}

/**
 * D70: a plain left click belongs to the app, a modified one to the browser.
 *
 * Every anchor that has an `onOpen` uses this, so the two are never decided twice
 * in two ways: ctrl/meta/shift/alt and the middle button are left completely alone
 * — that is the reader asking for a new tab or a download of the address — and a
 * plain click is handed to the app, which moves the view, the URL and its own back
 * stack together. With no `onOpen` the browser is left to follow the hash, which
 * the router hears as a `hashchange`.
 */
/**
 * D63: the cover inside the link that was clicked, if it has one.
 *
 * Cards mark their cover box `data-morph-source`, so a card's cover becomes the
 * destination's header without the card having to thread a ref through the link it is
 * wrapped in. A nav chip or a title has no such box and morphs nothing.
 */
function morphSource(anchor: HTMLElement): HTMLElement | null {
  return anchor.querySelector<HTMLElement>("[data-morph-source]");
}

export function plainClick(
  event: MouseEvent<HTMLAnchorElement>,
  onOpen?: () => void,
  options: {
    /**
     * D63: the cover this click is leaving — the card's own cover box, say. It wears the
     * destination's `view-transition-name` for the length of the transition, which is
     * how a card becomes the header that arrives. Absent for links that morph nothing.
     */
    morph?: HTMLElement | null;
  } = {},
): void {
  if (event.defaultPrevented || onOpen === undefined) return;
  if (
    event.button !== 0 ||
    event.metaKey ||
    event.ctrlKey ||
    event.shiftKey ||
    event.altKey
  ) {
    return;
  }
  event.preventDefault();
  // The address the anchor already carries is the destination's name: the card does not
  // have to know what page it opens, only where it points.
  startRouteChange(onOpen, {
    href: event.currentTarget.getAttribute("href") ?? "",
    morph: options.morph ?? morphSource(event.currentTarget),
  });
}

export function EntityLink({
  link,
  className,
  children,
  ...rest
}: {
  link: LinkTo;
  className?: string;
  children: ReactNode;
} & Omit<AnchorHTMLAttributes<HTMLAnchorElement>, "href" | "onClick" | "className">) {
  function onClick(event: MouseEvent<HTMLAnchorElement>): void {
    plainClick(event, link.onOpen);
  }

  // D59: a link warms its page when the pointer rests on it (or on focus), so a sweep
  // across a list reads nothing it did not open.
  const warm = useRestPrefetch(link.href);

  return (
    <a
      href={link.href}
      onClick={onClick}
      {...warm}
      className={className}
      {...rest}
    >
      {children}
    </a>
  );
}
