/**
 * D57: one answer to "does this reader want motion".
 *
 * `prefers-reduced-motion` is a system setting, not a preference screen, so the app
 * reads it rather than offering a toggle. Two things need the answer: the primitives
 * (a Collapse that animates its rows in a browser that asked for no movement is a
 * Collapse that ignores the reader) and the navigate wrapper (View Transitions are
 * exactly the kind of cross-document animation the setting exists to stop).
 *
 * The one override is the kitchen's. jsdom has no way to *be* a reader with the
 * setting on — `matchMedia` there answers `false` and never fires — so the toggle on
 * that dev route forces the answer and every primitive on it re-renders as the reader
 * with reduced motion would see them. In the app, nothing calls it.
 *
 * `useSyncExternalStore` because this is external state: a media query is not React's,
 * and a component reading `matchMedia` during render would never hear it change.
 */

import { useSyncExternalStore } from "react";

export const REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";

const listeners = new Set<() => void>();
let override: boolean | null = null;
let query: MediaQueryList | null = null;

function media(): MediaQueryList | null {
  if (query) return query;
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return null;
  query = window.matchMedia(REDUCED_MOTION_QUERY);
  return query;
}

/** The answer, right now: the override if the kitchen set one, else the system. */
export function prefersReducedMotion(): boolean {
  return override ?? media()?.matches ?? false;
}

function notify(): void {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  const changed = () => listener();
  media()?.addEventListener?.("change", changed);
  return () => {
    listeners.delete(listener);
    media()?.removeEventListener?.("change", changed);
  };
}

export function useReducedMotion(): boolean {
  return useSyncExternalStore(subscribe, prefersReducedMotion, () => false);
}

/**
 * D105: the attribute the stylesheet reads, so one switch governs both halves.
 *
 * Until this, the override changed only the JS answer. `index.css`'s reduce block
 * zeroed the movement on the media query alone, so on a machine with the OS setting on
 * the kitchen's "forced off" left every panel snapping while `prefersReducedMotion()`
 * said motion was on — which is exactly what the owner saw in Edge and Firefox after
 * D99, while the builder's browser (OS animations on) measured translate and scale
 * animating at slow ×4.
 */
export const MOTION_OVERRIDE_ATTRIBUTE = "data-motion-override";

/** `on` forces reduction, `off` refuses it, and no attribute is the system's answer. */
function writeOverride(value: boolean | null): void {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  if (value === null) root.removeAttribute(MOTION_OVERRIDE_ATTRIBUTE);
  else root.setAttribute(MOTION_OVERRIDE_ATTRIBUTE, value ? "on" : "off");
}

/**
 * The kitchen's switch. `null` hands the answer back to the system, which is what a
 * page reload does anyway — the override is deliberately not stored anywhere, so a
 * reload is the reader's own answer again.
 */
export function forceReducedMotion(value: boolean | null): void {
  override = value;
  writeOverride(value);
  notify();
}

/** The override in force, for a control that has to show its own state. */
export function reducedMotionOverride(): boolean | null {
  return override;
}

/**
 * The override as React state, for the one control that shows it.
 *
 * `useReducedMotion` alone is not enough for the kitchen's switch: cycling
 * `null → true → false → null` can leave the *answer* unchanged (system off, forced
 * off) while the label still has to move, so the control subscribes to the override
 * itself.
 */
export function useReducedMotionOverride(): boolean | null {
  return useSyncExternalStore(subscribe, reducedMotionOverride, () => null);
}

/**
 * A duration in milliseconds, for the timers that have to outlive a transition.
 *
 * The CSS is the source of truth (DESIGN.md, Motion), and a JS timer that guessed a
 * different number would cut an exit off half-way or leave a dead panel mounted. This
 * reads the token the transition actually uses, so the two cannot drift.
 */
export function durationMs(token: "press" | "fast" | "base" | "slow" | "move"): number {
  const fallback = { press: 80, fast: 150, base: 200, slow: 300, move: 320 }[token];
  if (typeof window === "undefined") return fallback;
  const value = window
    .getComputedStyle(document.documentElement)
    .getPropertyValue(`--transition-duration-${token}`)
    .trim();
  const parsed = Number.parseFloat(value);
  if (!Number.isFinite(parsed) || parsed <= 0) return fallback;
  return value.endsWith("ms") ? Math.round(parsed) : Math.round(parsed * 1000);
}
