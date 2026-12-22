/**
 * D57: what actually animated, recorded from the browser's own events.
 *
 * Every motion claim in this series is verified the same way — `window.__motionLog`
 * says which property moved on which element and for how long — and this module is
 * the recorder. It listens for `transitionrun`, `transitionend` and `animationstart`
 * on the document, in the capture phase so nothing has to remember to bubble, and
 * keeps the last handful of entries.
 *
 * Dev only, twice over: `install()` refuses when `import.meta.env.DEV` is false, and
 * the only caller is a dynamic `import()` inside a `DEV` branch in `main.tsx`, so a
 * production bundle carries neither the module nor the listener.
 *
 * The duration comes from the element's computed style (a transition token, in
 * milliseconds), falling back to the event's own `elapsedTime` — which is only
 * meaningful on `transitionend`, where it is the time the transition actually ran.
 * That fallback is what a test can rely on in jsdom, which fires no transitions of
 * its own: the test dispatches the event and the log records what it says.
 */

export type MotionEntry = {
  /** A short, stable description: `div[data-component="Collapse"]` or `img.cover`. */
  selector: string;
  /** The CSS property that moved, or the animation's name. */
  property: string;
  /** How long it was asked to run for. */
  durationMs: number;
  /** `transition` or `animation`. */
  kind: "transition" | "animation";
};

/** Enough to see a page settle; a runaway loop would evict itself. */
const MAX_ENTRIES = 60;

const entries: MotionEntry[] = [];
const listeners = new Set<() => void>();
let installed = false;

declare global {
  interface Window {
    __motionLog?: MotionEntry[];
  }
}

function describe(element: Element): string {
  const name = element.getAttribute("data-component");
  const tag = element.tagName.toLowerCase();
  if (name) return `${tag}[data-component="${name}"]`;
  const className = element.getAttribute("class")?.trim().split(/\s+/)[0];
  if (className) return `${tag}.${className}`;
  const id = element.getAttribute("id");
  return id ? `${tag}#${id}` : tag;
}

function milliseconds(
  element: Element,
  kind: "transition" | "animation",
  fallbackSeconds: number | undefined,
): number {
  const style = window.getComputedStyle(element);
  // The two durations are separate computed properties, and a transition's is always
  // present (`0s` when there is none), so the kind has to pick the property rather
  // than fall through from one to the other.
  const raw =
    (kind === "animation" ? style.animationDuration : style.transitionDuration) || "";
  const first = Number.parseFloat(raw.split(",")[0] ?? "");
  if (Number.isFinite(first) && first > 0) return Math.round(first * 1000);
  // `elapsedTime` is the event's own account of the time it ran, and it is the only
  // number available on an event a test dispatches by hand: jsdom computes no styles.
  const seconds = Number.isFinite(fallbackSeconds) ? (fallbackSeconds as number) : 0;
  return Math.round(seconds * 1000);
}

function record(entry: MotionEntry): void {
  entries.push(entry);
  while (entries.length > MAX_ENTRIES) entries.shift();
  window.__motionLog = entries;
  for (const listener of listeners) listener();
}

function onTransitionRun(event: Event): void {
  const detail = event as TransitionEvent;
  record({
    selector: describe(event.target as Element),
    property: detail.propertyName,
    durationMs: milliseconds(event.target as Element, "transition", detail.elapsedTime),
    kind: "transition",
  });
}

function onTransitionEnd(event: Event): void {
  const detail = event as TransitionEvent;
  record({
    selector: describe(event.target as Element),
    property: detail.propertyName,
    durationMs: milliseconds(event.target as Element, "transition", detail.elapsedTime),
    kind: "transition",
  });
}

function onAnimationStart(event: Event): void {
  const detail = event as AnimationEvent;
  record({
    selector: describe(event.target as Element),
    property: detail.animationName,
    durationMs: milliseconds(event.target as Element, "animation", detail.elapsedTime),
    kind: "animation",
  });
}

/** Start recording. Idempotent, dev only, and safe to call twice. */
export function installMotionLog(): void {
  if (installed || typeof window === "undefined") return;
  if (!import.meta.env.DEV) return;
  installed = true;
  window.__motionLog = entries;
  document.addEventListener("transitionrun", onTransitionRun, true);
  document.addEventListener("transitionend", onTransitionEnd, true);
  document.addEventListener("animationstart", onAnimationStart, true);
}

export function motionLog(): readonly MotionEntry[] {
  return entries;
}

export function subscribeMotionLog(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function clearMotionLog(): void {
  entries.length = 0;
  if (typeof window !== "undefined") window.__motionLog = entries;
  for (const listener of listeners) listener();
}
