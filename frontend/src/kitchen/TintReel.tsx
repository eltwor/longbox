/**
 * D98: the cover-tint prototype — a mock entity header, lit by the thing it is about.
 *
 * The owner's Part B asks whether an entity page can take its colour from the cover it
 * is showing: one contextual `--tint`, and a wash behind the cover and title, a glow
 * under the cover, a border that answers the pointer in that colour, and a progress bar
 * filled with it. The browser cannot extract that colour — ComicVine's image host sends
 * no CORS header, so a `<canvas>` drawn from a cover is tainted and `getImageData()`
 * throws — which is why the server computes it (`longbox.tints`) and the payloads
 * carry it. This page is where that colour is looked at before any real page changes.
 *
 * What is real here and what is not:
 *
 * - **Real**: the volumes, their covers and their tints, from `/library/gallery` — the
 *   call the Library already makes. Nothing is sample data and nothing is stubbed.
 * - **Not real**: the headers. No page in the app is a `.entity-page` yet, and
 *   `VolumeView`, `IssueView`, `CharacterView`, Library, History, Search and the nav are
 *   untouched by this milestone. The `--tint` is set on the header root and read by the
 *   inline wash and glow; the enforcement test in `tests/test_design_patterns.py` fails
 *   if it appears anywhere else.
 *
 * The two hand-set extremes are the contrast check the owner asked for: a bright yellow
 * and a deep red cover are the worst cases for `text-muted` and `text-dim` sitting over
 * a wash, and neither is a real cover, so neither can drift. They are pinned exactly as
 * the milestone gives them — `55 100% 60%` and `355 80% 40%`.
 *
 * Dev only: `App` loads it through an `import.meta.env.DEV` branch, like the kitchen and
 * the motion reel, so a production build carries neither this file nor a route to it.
 */
import { useEffect, useState, type CSSProperties } from "react";

import { fetchLibraryGallery, type GalleryVolume } from "../api";
import { FadeImage } from "../components/ui/FadeImage";
import { PageHeader } from "../components/ui/PageHeader";
import { shadowCard } from "../components/ui/kit";
import { coverSrc } from "../lib/covers";
import { buttonSecondary, cardGrid, mono, sectionTitle } from "../components/ui/kit";

/**
 * The wash: a radial gradient from the top-left, a fifth of the tint at its centre and
 * nothing at its edge, so the header's own background is what it fades into.
 *
 * Written as a value rather than a Tailwind class because the prototype's whole point
 * is that the colour is per page, and because a gradient that a rollout milestone will
 * turn into one rule is easier to read in one place.
 */
export const TINT_WASH =
  "radial-gradient(60% 80% at 15% 0%, color-mix(in srgb, var(--tint) 18%, transparent), transparent)";

/**
 * D112: the same mask the real header wears, so the reel keeps showing what ships.
 *
 * The radial's strongest alpha lands on the box's top edge; masking the element's own
 * alpha from nothing at the top to full by 22% of the height turns that edge into a
 * fade without touching the recorded gradient.
 */
export const TINT_WASH_MASK = "linear-gradient(to bottom, transparent, black 22%)";

/** The cover's glow, on top of the card's own shadow rather than instead of it. */
export const TINT_GLOW = "0 0 40px -10px color-mix(in srgb, var(--tint) 25%, transparent)";

/** The card's hover border: the tint at 60%, not the accent at 60%. */
export const TINT_HOVER =
  "hover:border-[color-mix(in_srgb,var(--tint)_60%,transparent)]";

/** The two covers nobody has to hand: bright yellow and deep red, as the block gives them. */
export const EXTREMES: readonly { id: string; label: string; tint: string }[] = [
  { id: "yellow", label: "Bright yellow · 55 100% 60%", tint: "hsl(55 100% 60%)" },
  { id: "red", label: "Deep red · 355 80% 40%", tint: "hsl(355 80% 40%)" },
];

/**
 * `--tint` for a volume: its own colour when the server computed one, and the accent
 * when it has none — the fallback is a real rule, not a prototype-only kindness, so it
 * is shown as a card of its own rather than hidden.
 */
export function entityTint(tint: string | null | undefined): string {
  const value = (tint ?? "").trim();
  return value ? `hsl(${value})` : "var(--color-accent)";
}

/**
 * One mock entity-page header. Everything inside it reads `--tint` and nothing else.
 *
 * The wash fades in on mount over `duration-base`, which is the same beat every other
 * arrival in the app takes; it starts at `opacity-0` and moves to `opacity-100` in an
 * effect, so a page that arrives from the cache fades once instead of being painted at
 * its final state.
 */
export function TintHeader({
  title,
  subtitle,
  tint,
  cover,
  progress,
  samples = false,
  scope,
}: {
  title: string;
  subtitle: string;
  /** A CSS colour: `hsl(...)` from a payload tint, or the accent's own variable. */
  tint: string;
  cover?: string | null;
  /** `read / total`, already a fraction; the bar's width. */
  progress: number;
  /** The two extremes carry `text-muted` and `text-dim` samples over the wash. */
  samples?: boolean;
  scope: string;
}) {
  const [arrived, setArrived] = useState(false);
  useEffect(() => setArrived(true), []);

  return (
    <section
      data-entity-page={scope}
      className="entity-page relative overflow-hidden rounded-xl border border-line bg-surface p-4"
      style={{ "--tint": tint } as CSSProperties}
    >
      <div
        data-tint-wash=""
        aria-hidden="true"
        className={`pointer-events-none absolute inset-0 transition-opacity duration-base ease-out ${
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
      <div className="relative flex gap-4">
        {/* The glow is its own layer *under* the card, so the card keeps the one
            shadow DESIGN.md records and the tint's light sits around it. */}
        <div className="relative w-24 shrink-0">
          <span
            data-tint-glow=""
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 rounded-lg"
            style={{ boxShadow: TINT_GLOW }}
          />
          <div className={`relative rounded-lg ${shadowCard}`}>
            {cover ? (
              <FadeImage src={cover} ratio="450 / 691" className="rounded-lg" />
            ) : (
              <span className="block aspect-[450/691] rounded-lg bg-raised" />
            )}
          </div>
        </div>
        <div className="min-w-0 flex-1">
          <h3 className="font-display text-2xl leading-tight text-body">{title}</h3>
          <p className="text-sm text-muted">{subtitle}</p>
          {samples ? (
            <div data-tint-samples="" className="mt-2 space-y-1 text-sm">
              <p className="text-muted">text-muted over the wash</p>
              <p className="text-dim">text-dim over the wash</p>
            </div>
          ) : null}
          <div className="mt-3">
            <span className="block h-1 rounded-full bg-base" aria-hidden="true">
              <span
                data-tint-progress=""
                className="block h-1 rounded-full"
                style={{ background: "var(--tint)", width: `${Math.round(progress * 100)}%` }}
              />
            </span>
          </div>
        </div>
      </div>
      <div
        data-tint-card=""
        className={`relative mt-3 rounded-lg border border-line bg-surface px-3 py-2 text-sm text-muted transition-colors duration-base ease-out ${TINT_HOVER}`}
      >
        A card on the same page: its hover border is the tint at 60%.
      </div>
    </section>
  );
}

/** The reel: real shelf volumes, the two extremes, and the no-tint fallback. */
export default function TintReel() {
  const [volumes, setVolumes] = useState<GalleryVolume[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    fetchLibraryGallery()
      .then((data) => {
        if (!live) return;
        // The colour is the subject: volumes the server has tinted first, then whoever
        // is left, so a shelf that has not been precomputed still renders something
        // real (in the fallback colour) rather than an empty page.
        const tinted = data.volumes.filter((volume) => volume.tint);
        const rest = data.volumes.filter((volume) => !volume.tint);
        setVolumes([...tinted, ...rest].slice(0, 6));
      })
      .catch((reason: unknown) => {
        if (live) setError(reason instanceof Error ? reason.message : String(reason));
      });
    return () => {
      live = false;
    };
  }, []);

  return (
    <div data-tint-reel="" className="min-h-screen bg-base text-body">
      <main className="mx-auto max-w-7xl px-6 py-8">
        <PageHeader
          title="Cover tint"
          subtitle="A mock entity header lit by the cover's own colour. Dev only, real shelf volumes."
          meta="D98 prototype · --tint is set here and nowhere else"
        />

        {error ? (
          <p className={mono}>the shelf could not be read: {error}</p>
        ) : volumes === null ? (
          <p className={mono}>reading the shelf…</p>
        ) : volumes.length === 0 ? (
          <p className={mono}>the shelf is empty</p>
        ) : (
          <section className="mb-12 space-y-3">
            <h2 className={sectionTitle}>Shelves</h2>
            <div className={`${cardGrid} gap-4`}>
              {volumes.map((volume) => (
                <TintHeader
                  key={volume.canonical_series_id}
                  scope={`volume-${volume.cv_volume_id}`}
                  title={volume.name}
                  subtitle={volume.start_year ? String(volume.start_year) : "no start year"}
                  tint={entityTint(volume.tint)}
                  cover={coverSrc(volume.cover_url, "grid") ?? null}
                  progress={
                    volume.issue_count > 0 ? volume.read_count / volume.issue_count : 0
                  }
                />
              ))}
            </div>
          </section>
        )}

        <section className="mb-12 space-y-3">
          <h2 className={sectionTitle}>The contrast check</h2>
          <p className="max-w-2xl text-sm text-muted">
            Two colours no cover has to agree to, so the prototype cannot show itself a
            favourable case: the brightest and the deepest a tint is allowed to be, with
            the two muted text colours over the wash.
          </p>
          <div className={`${cardGrid} gap-4`}>
            {EXTREMES.map((extreme) => (
              <TintHeader
                key={extreme.id}
                scope={`extreme-${extreme.id}`}
                title={extreme.label}
                subtitle="Hand-set, not from a cover"
                tint={extreme.tint}
                progress={0.5}
                samples
              />
            ))}
          </div>
        </section>

        <section className="space-y-3">
          <h2 className={sectionTitle}>No tint</h2>
          <p className="max-w-2xl text-sm text-muted">
            A volume whose colour has not been computed falls back to the accent — the
            same value the whole app already uses, so a page with no tint is the app it
            is today.
          </p>
          <div className="max-w-md">
            <TintHeader
              scope="fallback"
              title="No tint yet"
              subtitle="--tint: var(--color-accent)"
              tint="var(--color-accent)"
              progress={0.2}
            />
          </div>
          <p className={mono}>
            Precompute a shelf with <code>python -m longbox.tints --shelf</code>.
          </p>
        </section>

        <p className="mt-10">
          <a href="#/__kitchen" className={buttonSecondary}>
            Back to the kitchen
          </a>
        </p>
      </main>
    </div>
  );
}
