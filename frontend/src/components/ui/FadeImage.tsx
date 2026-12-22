import { useEffect, useState } from "react";
import type { KeyboardEvent, ReactNode } from "react";

import { coverSrc, scaledCover } from "../../lib/covers";
import { useReducedMotion } from "../../lib/motion";
import { motionFadeIn } from "./kit";

export type FadeImageState = "loading" | "loaded" | "failed";

/**
 * D57: the one way an image enters the page.
 *
 * A plain `<img>` paints on the frame its bytes decode, which is usually *after* the
 * card around it, and a cover that pops in from nothing is the most visible motion in
 * an app that otherwise has none. This holds the frame: the placeholder is underneath
 * and always painted (the monogram on a portrait, the raised box on a volume), the
 * image sits on top at `opacity-0`, and it fades to `1` over `duration-base` when the
 * browser says it has loaded. A broken URL keeps the placeholder instead of leaving a
 * blank card — which is the Characters bug this fixes: the portrait card drew an empty
 * frame until the image arrived, and forever if it never did.
 *
 * The ratio is the caller's, as a CSS `aspect-ratio` value, because that is what
 * reserves the space: a card that gets its height from the image jumps when the bytes
 * land, and no amount of fading hides a reflow.
 *
 * The fade is the one animation DESIGN.md allows on data arrival, and it hangs off the
 * image element, not the route, so a page mounted from D52's cache still does not
 * animate its grid.
 *
 * D197: **eager is the default**, because nothing in this app is an unbounded list of
 * covers. Every surface that draws a wall of them paginates — the volume page mounts
 * one range of a hundred, the library and discovery grids a page of fifty, history a
 * month, a character page its own volumes — so `loading="lazy"` bought nothing inside
 * a page and cost the scroll: measured on /volumes/796 at 1440x900, 113 covers were
 * mounted and the browser fetched **20**, leaving 93 to arrive as the reader scrolled
 * into them. Eager fetches all 113 up front (2.2 MB here), which the page has already
 * committed to showing. The escape hatch stays: a caller whose list is genuinely
 * unbounded — search results, which can be any length the query matches — passes
 * `loading="lazy"` and keeps the old behaviour.
 */
export function FadeImage({
  src,
  alt = "",
  placeholder,
  ratio,
  className = "",
  imageClassName = "",
  imageAttrs,
  imageOnClick,
  imageOnKeyDown,
  fade = true,
  loading = "eager",
  fetchPriority,
  size = "grid",
}: {
  src: string;
  alt?: string;
  /** What is under the image: a monogram, a tinted box, the volume's initials. */
  placeholder?: ReactNode;
  /** Any `aspect-ratio` value, e.g. `3 / 4`. Omitted leaves the height to the caller. */
  ratio?: string;
  className?: string;
  imageClassName?: string;
  /** `data-` attributes (and known props like `tabIndex`) the surface's own tests find the cover by. */
  imageAttrs?: Record<string, string | number>;
  /**
   * D170: the entity header's cover is itself a button below `md` (the lightbox's
   * trigger), so the image carries the click and key handlers. Optional: every
   * other surface's images stay plain.
   */
  imageOnClick?: () => void;
  imageOnKeyDown?: (event: KeyboardEvent<HTMLImageElement>) => void;
  /**
   * D59: whether this cover may fade at all. DESIGN.md's Motion rules allow no
   * per-node animation on a list of more than 100 nodes, so a scroller that can hold
   * a volume's every issue turns the fade off rather than animating a wall of them.
   */
  fade?: boolean;
  /**
   * D197: eager by default (a paginated page's covers are a bounded set it has
   * already committed to). Pass `"lazy"` only for an unbounded list.
   */
  loading?: "lazy" | "eager";
  /**
   * D199: `"high"` for the covers on a page's first screen (`firstScreenPriority`),
   * left undefined everywhere else so the reader's own scroll order still wins.
   */
  fetchPriority?: "high";
  /**
   * D92: which of ComicVine's scales to ask for, and so whether the bytes come from
   * the disk proxy. A grid cell asks for `scale_small`; a page header keeps the
   * record's larger file, because that cover is 14rem wide on its own.
   */
  size?: "grid" | "header";
}) {
  const reduced = useReducedMotion();
  const [state, setState] = useState<FadeImageState>("loading");

  // D92: the address the page draws, and the one it falls back to. Every cover comes
  // through here, so this is the one place that has to know about the proxy: the
  // small scale of the real address, asked for from this machine's disk cache.
  const direct = scaledCover(src, size);
  const proxied = coverSrc(src, size) ?? src;
  const [source, setSource] = useState(proxied);

  // A new URL is a new image: the old one's "loaded" would leave the new one visible
  // before it has decoded, which is the pop-in this component exists to prevent.
  useEffect(() => {
    setState("loading");
    setSource(proxied);
  }, [proxied]);

  /**
   * D59: an image the browser had already finished before React attached its handler
   * never fires `load`, and the cover would stay at `opacity-0` for good — the one
   * failure mode a fade-in must not have. The ref asks the element itself on the way
   * in, which covers a cached or already-decoded URL.
   */
  const settle = (element: HTMLImageElement | null): void => {
    if (element?.complete && element.naturalWidth > 0) setState("loaded");
  };

  return (
    <div
      data-component="FadeImage"
      data-fade-state={state}
      style={ratio ? { aspectRatio: ratio } : undefined}
      className={`relative overflow-hidden ${className}`}
    >
      <div data-fade-placeholder aria-hidden="true" className="absolute inset-0">
        {/* D96: a cover with no placeholder of its own had an empty box under it, so
            there was nothing to see the fade against — the owner read that as "the
            fade does not happen". The raised block is the app's own surface token and
            the same one a skeleton uses; a caller that passes a monogram still wins. */}
        {placeholder ?? (
          <span data-fade-placeholder-block="true" className="block h-full w-full bg-raised" />
        )}
      </div>
      {state === "failed" ? null : (
        <img
          data-fade-image
          ref={settle}
          src={source}
          alt={alt}
          loading={loading}
          fetchPriority={fetchPriority}
          decoding="async"
          {...imageAttrs}
          onClick={imageOnClick}
          onKeyDown={imageOnKeyDown}
          onLoad={() => setState("loaded")}
          onError={() => {
            // D92: a proxy that said no is not a missing cover. Ask the real address
            // once, and only then give up on the placeholder.
            if (source === direct) {
              setState("failed");
              return;
            }
            setSource(direct);
            setState("loading");
          }}
          className={`relative h-full w-full object-cover ${
            reduced || !fade ? "" : motionFadeIn
          } ${state === "loaded" ? "opacity-100" : "opacity-0"} ${imageClassName}`}
        />
      )}
    </div>
  );
}
