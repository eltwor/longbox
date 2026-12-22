/**
 * D90: the motion reel — every D59-D63 animation, one card each, replayable and slow.
 *
 * The animations the series shipped are 80-300ms, which is the right length to live
 * with and the wrong length to look at: a 150ms fade is over before the eye arrives.
 * jsdom can pin the classes and the durations, but the question the owner asked —
 * "what does this actually look like" — only a browser answers. So this page gives
 * every animation a card of its own, a Replay that plays its beat again, and one
 * switch that stretches the four duration tokens to `SLOW_FACTOR` times their value.
 *
 * The slow switch scales the tokens, not the components: every transition in the app
 * already reads `--transition-duration-*`, so setting them on `<html>` slows the
 * whole page, and `durationMs()` — the JS half of the same tokens, which the presence
 * helper uses for its exit timer — reads the scaled value back and moves with it. The
 * `@theme` block in `index.css` is untouched; these are inline properties, removed when
 * the switch goes off and when this page unmounts.
 *
 * Nothing here animates on its own except in response to a click. A demo plays its beat
 * when it mounts and then rests in its end state; Replay remounts it, which is the same
 * thing a reader pressing "again" asks for. Under reduced motion the primitives do what
 * they do everywhere else — the movement goes, the opacity stays — and the reel adds
 * nothing to fight that.
 *
 * Dev only, like the kitchen: `App` loads it through a `DEV` branch, so a production
 * bundle carries neither this file nor a route to it.
 */
import { useEffect, useRef, useState, type ReactNode, type RefObject } from "react";

import { Toast, type ToastState } from "../Toast";
import { Collapse, CollapseChevron } from "../components/ui/Collapse";
import { FadeImage } from "../components/ui/FadeImage";
import { IssueScroller, type ScrollerIssue } from "../components/ui/IssueScroller";
import { JobTrack } from "../components/ui/JobTrack";
import { MasterDetail, MasterRow } from "../components/ui/MasterDetail";
import { OverflowMenu } from "../components/ui/OverflowMenu";
import { PageHeader } from "../components/ui/PageHeader";
import { ResultsSwap } from "../components/ui/ResultsSwap";
import { Skeleton } from "../components/ui/Skeleton";
import { Tabs } from "../components/ui/Tabs";
import {
  buttonSecondary,
  mono,
  monoMuted,
  proseLine,
  sectionTitle,
} from "../components/ui/kit";
import {
  clearMotionLog,
  installMotionLog,
  motionLog,
  subscribeMotionLog,
  type MotionEntry,
} from "../dev/motionLog";
import {
  durationMs,
  forceReducedMotion,
  useReducedMotion,
  useReducedMotionOverride,
} from "../lib/motion";
import { navigate } from "../router";
import { morphName, startRouteChange } from "../lib/viewTransition";

/** How much slower the slow switch makes everything. Four is enough to see a fade. */
export const SLOW_FACTOR = 4;

export type DurationToken = "press" | "fast" | "base" | "slow" | "move";

/**
 * D106 adds `move`: the duration the movement half of an enter runs on, so the fade is
 * over while the element is still arriving. The slow switch multiplies this one too —
 * a stretched reel that left the movement at its normal speed would flatten the very
 * beat the switch exists to show.
 */
export const DURATION_TOKENS: readonly DurationToken[] = [
  "press",
  "fast",
  "base",
  "slow",
  "move",
];

/** The custom property a token is declared as, so no caller spells the prefix. */
export function tokenProperty(token: DurationToken): string {
  return `--transition-duration-${token}`;
}

/**
 * The value the slow switch writes: the token as it stands, times `SLOW_FACTOR`.
 *
 * Read through `durationMs`, which reads the stylesheet, so the slow values are
 * multiples of the real ones rather than a second copy of the numbers that can drift
 * from `index.css`.
 */
export function slowValues(): Record<DurationToken, string> {
  const scaled = {} as Record<DurationToken, string>;
  for (const token of DURATION_TOKENS) {
    scaled[token] = `${Math.round(durationMs(token) * SLOW_FACTOR)}ms`;
  }
  return scaled;
}

export type DemoId =
  | "cover"
  | "skeleton"
  | "results"
  | "menu"
  | "toast"
  | "accordion"
  | "tabs"
  | "ring"
  | "panes"
  | "job"
  | "route";

/**
 * D106 step 5: the two beats of a moving enter, as times rather than as opinions.
 *
 * `opacity` is when the fade reaches 95% of its travel and `movement` is when the
 * movement does. The stylesheet says they are `fast` and `move` apart; this measures
 * the browser's own animations, so an edit that puts them back on one clock fails here
 * by number rather than by eye. jsdom runs no transitions, so there the pair comes from
 * the tokens — the same claim read from the declaration instead of from the animation —
 * and `measured` says which of the two a reader is looking at.
 */
export const BEAT_GAP_MS = 100;

export type Beats = { opacity: number; movement: number; measured: boolean };

/** What the tokens predict, before any browser has reported anything. */
export function tokenBeats(): Beats {
  return { opacity: durationMs("fast"), movement: durationMs("move"), measured: false };
}

/** The movement properties an enter animates, as `CSSTransition` reports them. */
const MOVEMENT_PROPERTIES = ["transform", "translate", "scale", "rotate"];

/**
 * Poll the browser's own animations until both beats have passed 95%, or 2s.
 *
 * `getAnimations({ subtree: true })` because the transitions on these surfaces belong
 * to a descendant — a menu's panel, a toast's box — not to the card. Nothing is
 * inferred from the classes: a property with no animation never arrives, and then the
 * line keeps the token figures and says so.
 */
export function useBeats(
  target: RefObject<HTMLElement | null>,
  play: number,
  revision = "",
): Beats {
  const [beats, setBeats] = useState<Beats>(tokenBeats);

  useEffect(() => {
    setBeats(tokenBeats());
    const element = target.current;
    if (!element || typeof element.getAnimations !== "function") return;
    const started = performance.now();
    let frame = 0;
    let opacityAt: number | null = null;
    let movementAt: number | null = null;

    // One element, both beats. A card holds several transitions — the demo's own fade,
    // a swatch's colour, the panel's enter — and the earliest opacity to reach 95% can
    // belong to a neighbour that has nothing to do with this pair, so the two times are
    // read from the element that carries an opacity transition *and* a movement one.
    const beatsByElement = new Map<
      Element,
      { opacity?: number; movement?: number }
    >();

    const tick = () => {
      const elapsed = performance.now() - started;
      for (const animation of element.getAnimations({ subtree: true })) {
        const timing = animation.effect?.getComputedTiming();
        const progress = typeof timing?.progress === "number" ? timing.progress : 1;
        if (progress < 0.95) continue;
        const property = (animation as { transitionProperty?: string }).transitionProperty;
        const owner = (animation.effect as KeyframeEffect | null)?.target;
        if (!property || !owner) continue;
        const record = beatsByElement.get(owner) ?? {};
        if (property === "opacity" && record.opacity === undefined) {
          record.opacity = elapsed;
        }
        if (MOVEMENT_PROPERTIES.includes(property) && record.movement === undefined) {
          record.movement = elapsed;
        }
        beatsByElement.set(owner, record);
        if (record.opacity !== undefined && record.movement !== undefined) {
          opacityAt = record.opacity;
          movementAt = record.movement;
          break;
        }
      }
      if (opacityAt !== null && movementAt !== null) {
        setBeats({
          opacity: Math.round(opacityAt),
          movement: Math.round(movementAt),
          measured: true,
        });
        return;
      }
      if (elapsed < 2000) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [target, play, revision]);

  return beats;
}

/** The reel, in the order D59-D63 landed. The test asserts this list. */
export const MOTION_DEMOS: readonly {
  id: DemoId;
  name: string;
  note: string;
  /** D106: the enter carries a fade and a movement, so its two beats are printed. */
  moves?: boolean;
}[] = [
  {
    id: "cover",
    name: "Cover fade-in",
    note: "opacity 0 to 1 at base, on the image's own load. Never on mount: the placeholder is painted underneath — a monogram, or D96's block — and only the cover moves.",
  },
  {
    id: "skeleton",
    name: "Skeleton, then content",
    note: "An opacity pulse 1 to 0.5 over 1.6s, silent for the first 200ms — a fast answer shows nothing at all rather than a flicker.",
  },
  {
    id: "results",
    name: "Results dim, then brighten",
    note: "150ms into a wait the old results dim to 60% at fast; the answer brightens back at fast. An answer inside 150ms never dims.",
  },
  {
    id: "menu",
    name: "Menu enter and exit",
    moves: true,
    note: "Opacity at fast, then a 16px slide and an 8% scale from the trigger's corner at move: one shorthand, two clocks, so the fade is over before the travel is. The exit is opacity only, at press. D99 had raised 4px and 2% to 10px and 5%; D106 raised them again, because on one shared curve the fade was finishing on top of the move and the move disappeared inside it.",
  },
  {
    id: "toast",
    name: "Toast enter and exit",
    moves: true,
    note: "28px up plus a fade: opacity at fast, `translate` at move, so the box is still rising when its fade is done. Then opacity out at fast. The box keeps its slot for the whole exit, so nothing below it jumps. D106 raised this from 20px and gave it the second clock.",
  },
  {
    id: "accordion",
    name: "Accordion fold and chevron",
    note: "grid-template-rows 1fr to 0fr at base — the one layout animation the rules allow — and the chevron turns with it.",
  },
  {
    id: "tabs",
    name: "Tab underline slide",
    note: "One pixel-wide underline, scaled to the active label and slid by transform at base. Only a click moves it.",
  },
  {
    id: "ring",
    name: "Scroller landing ring",
    note: "Next unread scrolls the card in, holds an accent outline for 900ms, then fades it out at slow.",
  },
  {
    id: "panes",
    name: "Pane slide",
    moves: true,
    note: "A pane arrives by sliding 24px at move and fading at fast below 48rem; at and above it the desktop pane cross-fades and never slides, which is the row DESIGN.md gives it. D99 removed `md:transition-none`, which had made it do neither; D106 put the two beats in one shorthand, so the slide outlasts the fade instead of sharing its curve.",
  },
  {
    id: "job",
    name: "Job track",
    note: "scaleX from origin-left at slow, one step per item the job has fetched. The track never grows by width.",
  },
  {
    id: "route",
    name: "Route crossfade and cover morph",
    note: "A View Transition cross-fades the page and morphs the shared cover from the card to the arrival. No API, or reduced motion, and the swap is plain.",
  },
];

/**
 * A cover to fade in, drawn inline because the reel asks the network for nothing.
 *
 * It was a fully transparent 1px GIF, which meant the card faded from its placeholder
 * to *nothing* — fine when the only claim was "opacity went from 0 to 1", useless
 * once the owner is meant to see a cover arrive over a placeholder. Flat greys, so it
 * reads as artwork rather than as a missing image.
 */
const sampleCover =
  "data:image/svg+xml;utf8," +
  encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" width="90" height="120">' +
      '<rect width="90" height="120" fill="#262626"/>' +
      '<rect x="9" y="12" width="72" height="9" fill="#6f6f6f"/>' +
      '<circle cx="45" cy="58" r="17" fill="#8c8c8c"/>' +
      '<rect x="9" y="88" width="52" height="6" fill="#5a5a5a"/>' +
      "</svg>",
  );

/** Twelve issues, the first six read, so Next unread has somewhere to land. */
const sampleIssues: ScrollerIssue[] = Array.from({ length: 12 }, (_, index) => ({
  number: String(index + 1),
  read: index < 6,
  title: index % 3 === 0 ? "The Lazarus Pit" : null,
}));

/**
 * Play a sequence once, when the card mounts.
 *
 * Replay is a remount, so "once on mount" is exactly the contract: the timers belong
 * to this beat and are cleared with it, and a card that leaves mid-beat leaves no timer
 * behind to fire into a dead component.
 */
function useBeat(steps: readonly { at: number; run: () => void }[]): void {
  useEffect(() => {
    const timers = steps.map((step) => window.setTimeout(step.run, step.at));
    return () => {
      for (const timer of timers) window.clearTimeout(timer);
    };
    // One beat per mount: the array is rebuilt every render and must not restart it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
}

// --- the demos -------------------------------------------------------------

function CoverDemo() {
  return (
    <div className="flex items-start gap-4">
      <FadeImage
        src={sampleCover}
        alt=""
        ratio="3 / 4"
        className="w-24 shrink-0 rounded-lg border border-line"
        placeholder={
          <span className="flex h-full w-full items-center justify-center bg-raised text-xs font-semibold tracking-wide text-muted">
            BW
          </span>
        }
      />
      {/* D96: the same cover with no placeholder of its own, which is what most cards
          pass — and what made the fade invisible: there was nothing behind it. */}
      <FadeImage
        src={sampleCover}
        alt=""
        ratio="3 / 4"
        className="w-24 shrink-0 rounded-lg border border-line"
      />
      <p className={`max-w-xs ${monoMuted}`}>
        loading, then loaded — the left cover carries the monogram its card gives it,
        the right one passes none, so the block behind it is the placeholder. Either
        way the box is painted first and the cover fades in over it at base, so a
        broken cover keeps a block instead of a hole.
      </p>
    </div>
  );
}

function SkeletonDemo() {
  return (
    <div className="flex items-center gap-4">
      <Skeleton className="h-24 w-20" />
      <Skeleton className="h-24 w-20" />
      <Skeleton className="h-24 flex-1" />
    </div>
  );
}

function ResultsDemo() {
  const [pending, setPending] = useState(false);
  const [shown, setShown] = useState(true);
  useBeat([
    { at: 60, run: () => setPending(true) },
    {
      at: 700,
      run: () => {
        setShown(true);
        setPending(false);
      },
    },
  ]);
  return (
    <ResultsSwap pending={pending} shown={shown}>
      <div className="grid grid-cols-3 gap-2">
        {["Volume one", "Volume two", "Volume three"].map((name) => (
          <p key={name} className="rounded-lg border border-line bg-surface px-2 py-3 text-sm">
            {name}
          </p>
        ))}
      </div>
    </ResultsSwap>
  );
}

function MenuDemo() {
  const host = useRef<HTMLDivElement>(null);
  useBeat([
    {
      at: 60,
      run: () =>
        host.current
          ?.querySelector<HTMLButtonElement>("button[aria-haspopup='menu']")
          ?.click(),
    },
    {
      at: 900,
      run: () =>
        window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })),
    },
  ]);
  return (
    <div ref={host} className="min-h-40">
      <OverflowMenu
        label="Sample actions"
        items={[
          { label: "Export YAML", hint: "one volume", onSelect: () => undefined },
          { label: "Deep fetch", hint: "6 of 12 issues on file", onSelect: () => undefined },
        ]}
      />
    </div>
  );
}

function ToastDemo() {
  const [toast, setToast] = useState<ToastState | null>(null);
  useBeat([
    { at: 60, run: () => setToast({ kind: "success", message: "Fetched details for 3 issues" }) },
    { at: 1000, run: () => setToast(null) },
  ]);
  // The box is `fixed bottom-6 right-6` in the app, and it stays that — a toast on this
  // page shows up where a toast shows up, in the window's corner.
  return (
    <>
      <Toast toast={toast} />
      <p className={monoMuted}>The toast appears in the window's corner, as it does in the app.</p>
    </>
  );
}

function AccordionDemo() {
  const [open, setOpen] = useState(true);
  useBeat([
    { at: 250, run: () => setOpen(false) },
    { at: 950, run: () => setOpen(true) },
  ]);
  return (
    <div>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        className="mb-2 flex w-full items-center gap-2 text-left"
      >
        <span className="flex w-4 justify-center">
          <CollapseChevron open={open} />
        </span>
        <span className="text-sm text-body">November 2026</span>
        <span className={`ml-auto ${mono}`}>137 issues · 15 groups</span>
      </button>
      <Collapse open={open} count={3}>
        <div className="space-y-1 pb-2">
          {["Batman (1940) · 4 issues", "Detective Comics · 3 issues", "Robin II · 2 issues"].map(
            (line) => (
              <p key={line} className="rounded-md bg-raised px-3 py-2 text-sm text-muted">
                {line}
              </p>
            ),
          )}
        </div>
      </Collapse>
    </div>
  );
}

function TabsDemo() {
  const host = useRef<HTMLDivElement>(null);
  const [value, setValue] = useState("one");
  // The underline slides on a *press* and on nothing else (D61), so the demo presses
  // the tabs rather than setting the value behind the component's back.
  const press = (index: number) =>
    host.current?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[index]?.click();
  useBeat([
    { at: 200, run: () => press(1) },
    { at: 900, run: () => press(2) },
  ]);
  return (
    <div ref={host}>
      <Tabs
        ariaLabel="Sample tabs"
        tabs={[
          { value: "one", label: "Library", count: 110 },
          { value: "two", label: "Gallery", count: 110 },
          { value: "three", label: "Discover", count: 59 },
        ]}
        value={value}
        onChange={setValue}
      />
    </div>
  );
}

function RingDemo() {
  const host = useRef<HTMLDivElement>(null);
  useBeat([
    {
      at: 80,
      run: () => {
        const button = Array.from(
          host.current?.querySelectorAll<HTMLButtonElement>("button") ?? [],
        ).find((candidate) => candidate.textContent === "Next unread");
        button?.click();
      },
    },
  ]);
  return (
    <div ref={host}>
      <IssueScroller issues={sampleIssues} />
    </div>
  );
}

function PanesDemo() {
  const [open, setOpen] = useState(false);
  const [chosen, setChosen] = useState("Batman");
  useBeat([
    { at: 200, run: () => setOpen(true) },
    { at: 1100, run: () => setOpen(false) },
  ]);
  const names = ["Batman", "Detective Comics", "Robin II"];
  return (
    <div className="@container">
      <MasterDetail
        label="Sample volumes"
        count={names.length}
        detailOpen={open}
        onBack={() => setOpen(false)}
        backLabel="Volumes"
        detailKey={chosen}
        rows={names.map((name) => (
          <MasterRow
            key={name}
            name={name}
            meta="12"
            monogram
            active={name === chosen}
            onSelect={() => {
              setChosen(name);
              setOpen(true);
            }}
          />
        ))}
        detail={
          <div className="rounded-xl border border-line bg-surface p-4">
            <p className="font-display text-xl text-body">{chosen}</p>
            <p className={`mt-1 ${monoMuted}`}>12 issues · 6 read</p>
          </div>
        }
      />
    </div>
  );
}

function JobDemo() {
  const [done, setDone] = useState(0);
  useBeat(
    Array.from({ length: 6 }, (_, step) => ({
      at: 250 * (step + 1),
      run: () => setDone(step + 1),
    })),
  );
  return (
    <div className="max-w-xs space-y-2">
      <button type="button" className={buttonSecondary}>
        Fetch 6 volumes
      </button>
      <JobTrack job={{ done, total: 6, state: done >= 6 ? "done" : "running" }} scope="reel" />
      <p className={mono}>
        {done} of 6 · the bar is scaleX, so nothing below it moves
      </p>
    </div>
  );
}

function RouteDemo({
  path,
  onGo,
}: {
  path: string;
  /** Navigate inside a View Transition; the morph source is the cover that was clicked. */
  onGo: (href: string, morph?: HTMLElement | null) => void;
}) {
  const intoVolume = !path.endsWith("/volume");
  const target = intoVolume ? `${path}/volume` : path.replace(/\/volume$/, "");
  // The name belongs to the destination's address, so the outgoing cover and the
  // arriving one compute the same ident from the same string (D63).
  const name = morphName(intoVolume ? target : path);

  if (!intoVolume) {
    return (
      <div className="flex items-start gap-4">
        <span
          data-morph-cover="arriving"
          style={{ viewTransitionName: name }}
          className="h-32 w-24 shrink-0 rounded-lg border border-line bg-raised"
        />
        <div className="space-y-2">
          <p className="text-lg text-body">Batman (1940) #2</p>
          <p className={monoMuted}>57 issues · 39 read</p>
          <button
            type="button"
            data-motion-back
            className={buttonSecondary}
            onClick={() => onGo(target)}
          >
            Back to the reel
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex items-end gap-3">
        {["#1", "#2", "#3"].map((number, index) => (
          <button
            key={number}
            type="button"
            data-morph-cover={index === 1 ? "card" : undefined}
            onClick={(event) => onGo(target, event.currentTarget)}
            className="flex h-28 w-20 items-center justify-center rounded-lg border border-line bg-raised text-sm text-muted transition-colors hover:border-accent/60"
          >
            {number}
          </button>
        ))}
      </div>
      <button
        type="button"
        data-motion-morph
        className={buttonSecondary}
        onClick={() => onGo(target, document.querySelector<HTMLElement>('[data-morph-cover="card"]'))}
      >
        Navigate and morph
      </button>
    </div>
  );
}

// --- the page --------------------------------------------------------------

function DemoCard({
  id,
  name,
  note,
  plays,
  onReplay,
  replayLabel = "Replay",
  moves = false,
  revision = "",
  children,
}: {
  id: DemoId;
  name: string;
  note: string;
  plays: number;
  onReplay: () => void;
  replayLabel?: string;
  /** D106: print the two beats, and measure them when the browser will say. */
  moves?: boolean;
  /** Anything that changes the tokens — the slow switch — re-reads the two beats. */
  revision?: string;
  children: ReactNode;
}) {
  const stage = useRef<HTMLDivElement>(null);
  const beats = useBeats(stage, plays, revision);
  return (
    <article
      data-motion-demo={id}
      data-motion-plays={plays}
      className="rounded-xl border border-line bg-surface p-4"
    >
      <div className="mb-1 flex flex-wrap items-baseline justify-between gap-2">
        <h2 className={sectionTitle}>{name}</h2>
        <button
          type="button"
          data-motion-replay={id}
          onClick={onReplay}
          className={buttonSecondary}
        >
          {replayLabel}
        </button>
      </div>
      <p className={`mb-3 ${monoMuted}`}>{note}</p>
      {moves ? (
        <p
          data-motion-beats={beats.measured ? "measured" : "tokens"}
          className={`mb-3 ${mono}`}
        >
          opacity 95% @ {beats.opacity}ms · movement 95% @ {beats.movement}ms · the
          movement outlasts the fade by {beats.movement - beats.opacity}ms (the row asks
          for at least {BEAT_GAP_MS}ms)
        </p>
      ) : null}
      {/* The beat belongs to the mount: a new key is a new play, timers and all. */}
      <div key={plays} ref={stage}>
        {children}
      </div>
    </article>
  );
}

export default function MotionReel({ path }: { path: string }) {
  const reduced = useReducedMotion();
  const override = useReducedMotionOverride();
  const [slow, setSlow] = useState(false);
  // D106: writing a custom property is not a render, and a child's effect runs before
  // its parent's — so a beats readout that read the tokens on the switch's own render
  // would print the numbers from *before* the switch. Bumping this after the write
  // gives the readouts one more render, with the scaled tokens already on the root.
  const [tokenRevision, setTokenRevision] = useState(0);
  const [plays, setPlays] = useState<Record<string, number>>({});
  const [entries, setEntries] = useState<readonly MotionEntry[]>(() => motionLog());

  useEffect(() => {
    installMotionLog();
    return subscribeMotionLog(() => setEntries([...motionLog()]));
  }, []);

  // The tokens, scaled on the document while this page is the page. Nothing here
  // touches `index.css`: these are inline properties, and they go when the switch does.
  useEffect(() => {
    const root = document.documentElement;
    const written = DURATION_TOKENS.map(tokenProperty);
    if (!slow) {
      for (const property of written) root.style.removeProperty(property);
      setTokenRevision((value) => value + 1);
      return;
    }
    const scaled = slowValues();
    for (const token of DURATION_TOKENS) {
      root.style.setProperty(tokenProperty(token), scaled[token]);
    }
    setTokenRevision((value) => value + 1);
    return () => {
      for (const property of written) root.style.removeProperty(property);
    };
  }, [slow]);

  const replay = (id: DemoId) => setPlays((counts) => ({ ...counts, [id]: (counts[id] ?? 0) + 1 }));

  // The reel's own two addresses: shelf at `#/__kitchen/motion`, arrival at
  // `#/__kitchen/motion/volume`. `App` matches the prefix, so both land here.
  const inVolume = path.endsWith("/volume");
  const routeTarget = inVolume ? path.replace(/\/volume$/, "") : `${path}/volume`;
  const go = (href: string, morph?: HTMLElement | null) => {
    replay("route");
    startRouteChange(() => void navigate({ path: href, params: {} }), { href, morph: morph ?? null });
  };
  const playsOf = (id: DemoId) => plays[id] ?? 0;
  const replayAll = () =>
    setPlays((counts) => {
      const next: Record<string, number> = { ...counts };
      for (const demo of MOTION_DEMOS) {
        if (demo.id === "route") continue;
        next[demo.id] = (next[demo.id] ?? 0) + 1;
      }
      return next;
    });

  const reducedState =
    override === null
      ? `system (${reduced ? "on" : "off"})`
      : reduced
        ? "forced on"
        : "forced off";
  const nextReduced = override === null ? true : override ? false : null;

  return (
    <div data-kitchen data-motion-reel className="min-h-screen bg-base text-body">
      <main className="mx-auto max-w-5xl px-6 py-8">
        <PageHeader
          title="Motion"
          subtitle="Every D59–D63 animation, one card each. Replay plays it again; Slow motion stretches the four duration tokens four ways."
          meta={`${MOTION_DEMOS.length} demos · ${DURATION_TOKENS.length} durations · ${SLOW_FACTOR}× slow`}
          actions={
            <>
              <button
                type="button"
                data-motion-slow
                data-slow={slow ? "true" : "false"}
                aria-pressed={slow}
                onClick={() => setSlow((value) => !value)}
                className={buttonSecondary}
              >
                Slow motion: {slow ? `on (${SLOW_FACTOR}×)` : "off"}
              </button>
              <button
                type="button"
                data-motion-reduced
                data-reduced={reduced ? "true" : "false"}
                onClick={() => forceReducedMotion(nextReduced)}
                className={buttonSecondary}
              >
                Reduced motion: {reducedState}
              </button>
              <button type="button" data-motion-replay-all onClick={replayAll} className={buttonSecondary}>
                Replay all
              </button>
            </>
          }
        />

        <p className={`mb-4 ${proseLine}`}>
          Slow motion multiplies the four duration tokens on the root element, so every
          transition on this page runs at {SLOW_FACTOR}× — including the JS timers that
          read the same tokens, like the menu&rsquo;s exit. Reduced motion still wins:
          the movement goes and the opacity stays.
        </p>

        <section data-motion-log-panel className="mb-8">
          <div className="mb-1 flex items-center gap-3">
            <h2 className={sectionTitle}>What moved</h2>
            <button type="button" onClick={() => clearMotionLog()} className={buttonSecondary}>
              Clear
            </button>
          </div>
          <ol data-motion-log className={`space-y-1 ${mono}`}>
            {entries.length === 0 ? (
              <li>nothing has animated yet</li>
            ) : (
              entries
                .slice(-6)
                .map((entry, index) => (
                  <li key={`${entry.selector}-${entry.property}-${index}`}>
                    {entry.kind} · {entry.property} · {entry.durationMs}ms · {entry.selector}
                  </li>
                ))
            )}
          </ol>
        </section>

        <div className="space-y-4">
          {MOTION_DEMOS.map((demo) => (
            <DemoCard
              key={demo.id}
              id={demo.id}
              name={demo.name}
              note={demo.note}
              moves={demo.moves === true}
              revision={`${slow ? "slow" : "normal"}:${tokenRevision}`}
              plays={playsOf(demo.id)}
              onReplay={demo.id === "route" ? () => go(routeTarget) : () => replay(demo.id)}
              replayLabel={demo.id === "route" ? "Navigate and morph" : "Replay"}
            >
              {demo.id === "cover" ? <CoverDemo /> : null}
              {demo.id === "skeleton" ? <SkeletonDemo /> : null}
              {demo.id === "results" ? <ResultsDemo /> : null}
              {demo.id === "menu" ? <MenuDemo /> : null}
              {demo.id === "toast" ? <ToastDemo /> : null}
              {demo.id === "accordion" ? <AccordionDemo /> : null}
              {demo.id === "tabs" ? <TabsDemo /> : null}
              {demo.id === "ring" ? <RingDemo /> : null}
              {demo.id === "panes" ? <PanesDemo /> : null}
              {demo.id === "job" ? <JobDemo /> : null}
              {demo.id === "route" ? (
                <RouteDemo path={path} onGo={go} />
              ) : null}
            </DemoCard>
          ))}
        </div>

        <p className={`mt-8 ${mono}`}>
          REEL {MOTION_DEMOS.map((demo) => demo.id).join(" ")}
        </p>
      </main>
    </div>
  );
}
