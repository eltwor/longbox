import { useEffect, useRef, useState, type CSSProperties, type KeyboardEvent, type ReactNode } from "react";

import { FadeImage } from "./FadeImage";
import { CoverLightbox } from "./CoverLightbox";
import { coverSrc } from "../../lib/covers";
import { morphName } from "../../lib/viewTransition";

import {
  figures,
  heroTitleFor,
  initials,
  shadowVolume,
  monogramLetter,
} from "./kit";

/**
 * D103: the entity page's own colour, read here and set by the page.
 *
 * The values are D98's, typed again rather than imported from the prototype: the
 * kitchen reel is loaded through a `DEV` branch, and a production page must not pull a
 * dev-only module into the bundle to read three strings. `tests/test_design_patterns.py`
 * asserts the two files carry the same numbers, so the prototype and the page cannot
 * drift apart without a test saying so.
 *
 * The wash: a radial gradient from the top-left, a fifth of the tint at its centre and
 * nothing at its edge, so what it fades into is the page's own `bg-base`. The glow: the
 * tint's light *under* the card's recorded shadow, not instead of it.
 */
export const TINT_WASH =
  "radial-gradient(60% 80% at 15% 0%, color-mix(in srgb, var(--tint) 18%, transparent), transparent)";

/**
 * D112: the wash's top edge is a mask, not a second gradient.
 *
 * The radial above puts its strongest alpha exactly on the header box's top edge, so
 * the boundary between the back-button row and the wash read as a hard line. Masking
 * the element's own alpha from nothing at the top to full by 22% of the header's
 * height turns that line into a fade, and leaves the recorded gradient untouched.
 */
export const TINT_WASH_MASK = "linear-gradient(to bottom, transparent, black 22%)";

/** The cover's glow, on top of the card's own shadow rather than instead of it. */
export const TINT_GLOW = "0 0 40px -10px color-mix(in srgb, var(--tint) 25%, transparent)";

/** What a page with no colour of its own wears: the app's only accent. */
export const TINT_FALLBACK = "var(--color-accent)";

/**
 * `--tint` for a page: `hsl(...)` from the payload's `H S% L%`, or the accent.
 *
 * The fallback is a rule, not a kindness — a redaction of it would leave every
 * coverless volume page with no colour at all, and `var(--tint)` undefined wherever
 * the wash is read.
 */
export function entityTint(tint: string | null | undefined): string {
  const value = (tint ?? "").trim();
  return value ? `hsl(${value})` : TINT_FALLBACK;
}

/**
 * DESIGN.md pattern 6: the entity page header.
 *
 * A small uppercase label, the hero title, one line for the thing's own name, one
 * mono meta line and an action row — with the cover **left**, at most 14rem wide,
 * never a full-width cover above a stacked title.
 *
 * Cover and text go side by side from `48rem` of *its own width* (D29): a media
 * query answers the window, so a header in a narrow column on a wide screen laid
 * itself out as a row anyway and the mono meta line became a caption on the
 * artwork. Below that width the two stack, cover first, and the meta line follows.
 */
export function EntityHeader({
  kind,
  title,
  name,
  meta,
  deck,
  prose,
  proseAction,
  cover,
  monogram,
  coverAction,
  coverCorner,
  coverFooter,
  badge,
  figure = false,
  shape = "cover",
  morphTo,
  readProgress,
  actions,
  titleClamp = false,
  compact,
  lightboxName,
}: {
  /** ISSUE, CHARACTER, CREATOR, VOLUME — rendered in the label role. */
  kind: string;
  title: ReactNode;
  /** Only clamp a title when the caller provides the full name elsewhere. */
  titleClamp?: boolean;
  name?: ReactNode;
  meta?: ReactNode;
  /**
   * The thing's own short copy (D14): a volume's deck, an issue's summary. Prose,
   * so it never joins the mono meta line, and clamped so a long fallback cannot
   * push the page's sections off the first screen.
   */
  deck?: ReactNode;
  /**
   * D44: the same slot in the Prose line role — a volume's description, which is a
   * sentence group rather than a caption. `deck` keeps the smaller treatment it had
   * for an issue's summary; a page passes one or the other, never both.
   */
  prose?: ReactNode;
  /** The one control the prose line carries: D44's pencil. */
  proseAction?: ReactNode;
  cover?: string | null;
  /**
   * D40: what to draw when there is no cover and the entity has a name to draw it
   * from — pattern 11's monogram, the initials on the raised box. A portrait with
   * no image used to say "No image", which is the one thing a character header can
   * never be sure of; `monogram` turns the empty box into the character's initial.
   * Absent means keep the words, because a volume with no cover is a different case.
   */
  monogram?: string;
  /** The one control the cover carries, in its icon-circle form (a star). */
  coverAction?: ReactNode;
  /** D18: a second cover control, at the left corner — the cover's own editor. */
  coverCorner?: ReactNode;
  /** Controls that belong to the cover's column, under it: prev/next arrows. */
  coverFooter?: ReactNode;
  /** A State badge: shelf membership is stated, not implied. */
  badge?: ReactNode;
  /**
   * Pattern 6: an issue page's title *is* its number, so it is the one hero set as
   * a figure — lining, tabular figures, per Type's three homes.
   */
  figure?: boolean;
  shape?: "cover" | "portrait";
  /**
   * D63: this page's address, so its cover is the far end of a cover morph.
   *
   * The card that was clicked wears this same name for the length of the transition
   * (`startRouteChange`), and both sides compute it from the address rather than from
   * an id one of them would have to guess. It is worn in the steady state too: the
   * after-snapshot is taken from whatever is rendered, so the arriving header has to
   * carry the name before the browser asks. One header per page, so no second element
   * can hold it.
   */
  morphTo?: string;
  /**
   * D103: the read progress a volume page prints as a bar under its badge row — the
   * page's own counts, so the bar and the "37 of 716 read" line can never disagree.
   * Only a page with a finite denominator passes one; an issue and a character page
   * do not, because neither is a run with a length.
   */
  readProgress?: { read: number; total: number };
  actions?: ReactNode;
  /**
   * D160: what a phone reads instead of `meta`, as the `md:hidden` half of a pair.
   *
   * `meta` is the desktop line, which on this shelf wraps to four rows in the ~230px
   * column beside a thumbnail. The page passes the compact strings and the header
   * renders both, hiding one by breakpoint, so the desktop text stays byte-identical
   * and the phone gets a sentence. A page with nothing to compact passes nothing and
   * keeps exactly the DOM it had.
   */
  compact?: {
    /** "<year> · <read> of <total> issues read" — the year is inside it, not beside. */
    meta?: ReactNode;
    /** "First <date> · Last <date>", or absent for a volume with no read marks. */
    read?: ReactNode;
  };
  /**
   * D160: the name the cover lightbox labels itself with. Only read when there is a
   * cover to zoom into; a page that passes no name gets the generic title.
   */
  lightboxName?: string;
}) {
  const box = shape === "portrait" ? "aspect-[3/4]" : "aspect-[450/691]";
  /**
   * R6: does this cover have a second, smaller address?
   *
   * ComicVine serves one picture at several scales, so a record's address has a
   * `scale_small` twin — the address every grid card asks this machine's proxy for, and
   * the one the browser has already decoded by the time a page is opened from the grid.
   * Anything else (the owner's own paste, a data URL, another host) comes back from
   * `scaledCover` unchanged at every size, and a second layer would be the same file
   * downloaded twice.
   */
  const progressive = cover ? coverSrc(cover, "grid") !== coverSrc(cover, "header") : false;
  // D103: the wash fades in *after* the route lands, which is what a mount effect is
  // — the page component mounts when the router commits, i.e. after the D63 morph —
  // and never on the first paint, which is why it starts at `opacity-0`. The flip is
  // deferred one frame so the browser has painted the transparent state; a state
  // change in the same frame can be coalesced into a paint that transitions from
  // nothing.
  const [arrived, setArrived] = useState(false);
  // Both the full cover and long copy can be opened by keyboard or touch.
  const [zoom, setZoom] = useState(false);
  const [expanded, setExpanded] = useState(false);
  useEffect(() => { setExpanded(false); setZoom(false); }, [morphTo]);
  const copy = useRef<HTMLDivElement>(null);
  const [overflows, setOverflows] = useState(false);
  useEffect(() => {
    const node = copy.current;
    if (!node || expanded) return;
    const measure = () => setOverflows(node.scrollHeight > node.clientHeight + 1);
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [deck, prose, expanded]);
  const openZoom = () => setZoom(true);
  const zoomKeyDown = (event: KeyboardEvent<HTMLImageElement>) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      setZoom(true);
    }
  };
  useEffect(() => {
    const frame = requestAnimationFrame(() => setArrived(true));
    return () => cancelAnimationFrame(frame);
  }, []);
  const filled =
    readProgress && readProgress.total > 0
      ? Math.min(1, Math.max(0, readProgress.read / readProgress.total))
      : null;

  // D111: the title, its badges and the read bar share one box sized by the title
  // itself. `w-fit` makes that box as wide as the heading's own glyphs — a short title
  // ("Shazam!") gets a short bar, a title long enough to wrap is already the column's
  // width and takes all of it — and the bar is `w-full` of THIS box, not of the column
  // (D103 had it the other way, so every volume drew the same bar). A header with no
  // bar keeps exactly the DOM it had: the fragment, and no wrapper.
  const titleBlock =
    filled === null ? (
      <>
        <h1
          title={typeof title === "string" ? title : undefined}
          className={heroTitleFor(typeof title === "string" ? title : "", titleClamp)}
        >
          {figure ? <span className={figures}>{title}</span> : title}
        </h1>
        {badge ? <div className="mt-1">{badge}</div> : null}
      </>
    ) : (
      <div data-header-title-block="" className="w-fit max-w-full">
        <h1
          title={typeof title === "string" ? title : undefined}
          className={heroTitleFor(typeof title === "string" ? title : "", titleClamp)}
        >
          {figure ? <span className={figures}>{title}</span> : title}
        </h1>
        {badge ? <div className="mt-1">{badge}</div> : null}
        {/* DESIGN.md's Progress recipe still: a track and a fill that moves by `scaleX`
            from `origin-left` (D62's JobTrack shape), so growing it never lays the page
            out on an animation frame. Straight under the badge row, as D103 put it.
            D112: the track is `bg-raised`, not the recipe's `bg-base` — the page's own
            background is what the wash fades into, so a `bg-base` track disappeared at
            the end where it runs past the wash. `raised` is the app's unfilled surface
            (the unread chip, the no-cover box) and is opaque over both. */}
        <span
          data-tint-progress-track=""
          aria-hidden="true"
          title={`${readProgress!.read} of ${readProgress!.total} read`}
          className="mt-2 block h-0.5 w-full overflow-hidden rounded-full bg-raised"
        >
          <span
            data-tint-progress=""
            data-read-now={readProgress!.read}
            data-read-total={readProgress!.total}
            style={{ transform: `scaleX(${filled})`, background: "var(--tint)" }}
            className="block h-full origin-left transition-transform duration-slow ease-out"
          />
        </span>
      </div>
    );

  return (
    <header
      data-component="EntityHeader"
      data-header-tint=""
      className="relative mb-8"
    >
      {/* D103: the wash. One element, one gradient, behind the cover and the title,
          fading out to the page's `bg-base` inside the header's own box. */}
      <div
        data-tint-wash=""
        aria-hidden="true"
        className={`pointer-events-none absolute inset-0 rounded-xl transition-opacity duration-base ease-out ${
          arrived ? "opacity-100" : "opacity-0"
        }`}
        style={
          {
            background: TINT_WASH,
            maskImage: TINT_WASH_MASK,
            WebkitMaskImage: TINT_WASH_MASK,
          } as CSSProperties
        }
      />
      <div
        data-header-row=""
        className="relative grid grid-cols-[auto_minmax(0,1fr)] items-start gap-4 @min-[34rem]:grid-rows-[auto_1fr] @min-[34rem]:gap-x-7 @min-[34rem]:gap-y-1"
      >
        {/* D64: `group` here, not on the header: the rule is "the cover is being
            looked at", and a reader hovering the title has not asked for anything
            over it. */}
        <div
          data-header-cover=""
          className="group relative col-start-1 row-start-1 w-24 shrink-0 @min-[34rem]:row-span-2 @min-[34rem]:w-44 @min-[55rem]:w-56"
          style={morphTo === undefined ? undefined : { viewTransitionName: morphName(morphTo) }}
        >
          {/* D103: the tint's light, as its own layer *under* the cover, so the card
              keeps the one shadow DESIGN.md records and the colour sits around it. */}
          <span
            data-tint-glow=""
            aria-hidden="true"
            className="pointer-events-none absolute -inset-1 rounded-xl"
            style={{ boxShadow: TINT_GLOW } as CSSProperties}
          />
          {cover ? (
            <div data-cover-stack="" className={progressive ? "relative" : undefined}>
              {progressive ? (
                // R6: the first paint is the grid card's own address — the file the
                // proxy already keeps on disk and the browser has already decoded, so a
                // cold full-scale fetch no longer stands between the reader and the book.
                <FadeImage
                  src={cover}
                  size="grid"
                  imageAttrs={{ "data-entity-cover-preview": "grid" }}
                  imageClassName="pointer-events-none"
                  className={`w-full rounded-[4px] ${shadowVolume} ${box}`}
                />
              ) : null}
              <div data-cover-full="" className={progressive ? "absolute inset-0" : undefined}>
                {/* D92's larger file, as a second image over the first rather than a new
                    `src` on it: FadeImage holds a changed address at `opacity-0` until it
                    decodes, which is right for a new picture and a blink for this one. A
                    full-scale cover that never arrives leaves the small one showing. */}
                <FadeImage
                  src={cover}
                  size="header"
                  imageAttrs={{
                    "data-entity-cover": "true",
                    // The cover opens the lightbox at every width.
                    role: "button",
                    tabIndex: 0,
                    "aria-label": lightboxName
                      ? `View the cover of ${lightboxName}`
                      : "View cover",
                  }}
                  imageClassName="cursor-zoom-in focus-visible:-outline-offset-4"
                  imageOnClick={openZoom}
                  imageOnKeyDown={zoomKeyDown}
                  placeholder={
                    progressive ? (
                      <span aria-hidden="true" className="block h-full w-full" />
                    ) : undefined
                  }
                  className={
                    progressive
                      ? "h-full w-full rounded-[4px]"
                      : `w-full rounded-[4px] ${shadowVolume} ${box}`
                  }
                />
              </div>
            </div>
          ) : (
            <div
              data-entity-cover="false"
              className={`flex w-full items-center justify-center rounded-lg bg-raised px-3 text-center text-sm text-muted ${box}`}
            >
              {monogram ? (
                // Pattern 11 (D40): the initials on the raised box, not the words
                // "No image". A character's portrait is either there or it is a
                // monogram — never a caption apologising for itself.
                <span
                  data-cover-monogram="true"
                  data-kit-pattern="monogram"
                  aria-hidden="true"
                  className={monogramLetter}
                >
                  {initials(monogram)}
                </span>
              ) : shape === "portrait" ? (
                "No image"
              ) : (
                "No cover"
              )}
            </div>
          )}
          {/* D170: below `md` the cover carries no overlays — the change-image and
              favourite controls sit in a plain flex row beneath the thumbnail, above
              the arrows' own footer. From `md` up the same row is the corner overlays
              again, at the same insets D160 left them. */}
          {coverAction || coverCorner ? (
            <div
              data-cover-controls=""
              className="z-10 mt-2 flex flex-wrap items-center justify-center gap-1 md:absolute md:inset-x-0 md:top-0 md:mt-0 md:items-start md:justify-between md:p-2"
            >
              <div className="flex items-center gap-2">{coverCorner}</div>
              <div className="flex items-center gap-2">{coverAction}</div>
            </div>
          ) : null}
          {coverFooter ? <div className="mt-3">{coverFooter}</div> : null}
        </div>

        <div
          data-header-head=""
          className="col-start-2 row-start-1 min-w-0 [overflow-wrap:anywhere] @min-[34rem]:pt-3"
        >
          <p className="sr-only">{kind}</p>
          {/* D57a: the role sizes to the name. Only a string title can be measured, and
              every caller passes one; a node gets the full size and no tooltip. */}
          {titleBlock}
          {name ? <p className="mt-1 text-xl text-body">{name}</p> : null}
        </div>

        <div
          data-header-meta-row=""
          className="col-span-2 row-start-2 min-w-0 @min-[34rem]:col-span-1 @min-[34rem]:col-start-2"
        >
          {compact?.meta ? (
            <p
              data-compact-meta="true"
              className="mt-2 text-sm tabular-nums text-muted md:hidden"
            >
              {compact.meta}
            </p>
          ) : null}
          {compact?.read ? (
            <p
              data-compact-read="true"
              className="mt-1 text-sm tabular-nums text-muted md:hidden"
            >
              {compact.read}
            </p>
          ) : null}
          {meta ? (
            <div
              className={`mt-2 text-sm tabular-nums text-muted${
                compact ? " hidden md:block" : ""
              }`}
            >
              {meta}
            </div>
          ) : null}
          {deck || prose || proseAction ? (
            <div data-entity-prose-row className="mt-3 flex max-w-prose items-start gap-2">
              {deck || prose ? (
                <div className="min-w-0 flex-1">
                  <div
                    ref={copy}
                    data-entity-deck={deck ? "true" : undefined}
                    data-entity-prose={prose ? "true" : undefined}
                    className={`text-sm leading-relaxed text-muted [overflow-wrap:anywhere] ${expanded ? "" : "line-clamp-3"}`}
                  >
                    {deck ?? prose}
                  </div>
                  {(expanded || overflows) && (
                    <button
                      type="button"
                      aria-expanded={expanded}
                      onClick={() => setExpanded((value) => !value)}
                      className="min-h-10 text-xs text-accent-soft hover:underline"
                    >
                      {expanded ? "Show less" : "Show more"}
                    </button>
                  )}
                </div>
              ) : null}
              {proseAction}
            </div>
          ) : null}
          {actions ? (
            <div className="relative mt-3 flex flex-wrap items-center gap-2">{actions}</div>
          ) : null}
        </div>
      </div>

      {cover ? (
        <CoverLightbox
          open={zoom}
          src={cover}
          alt={lightboxName ?? ""}
          onClose={() => setZoom(false)}
        />
      ) : null}
    </header>
  );
}
