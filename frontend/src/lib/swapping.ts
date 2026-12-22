/**
 * D59: what a grid does while the next set of results is on the wire.
 *
 * The old behaviour was a swap: a filter changed, the page blanked, and whatever came
 * back painted into an empty space. On a local API that is a flicker; on a slow one it
 * is a page with nothing on it for a second, and the reader cannot tell a slow answer
 * from a broken one.
 *
 * The rule this encodes, in three parts:
 *
 * - **The previous results stay mounted.** The page keeps the last payload it had, and
 *   the container draws it until the new one arrives. Nothing blanks.
 * - **The dim waits 150ms.** A response that arrives faster than that changes nothing
 *   on screen but the content, because a dim that flashes on and off inside two frames
 *   reads as a bug — the same reasoning the skeleton's 200ms delay uses.
 * - **Arrival brightens over 150ms.** From the dim to full is one opacity transition at
 *   the `fast` token; there is no blank frame and no exit animation, and the old
 *   content is replaced in the same commit that starts the fade.
 *
 * The durations are the tokens DESIGN.md's Motion section names; they are passed in
 * rather than guessed so the CSS and the timers cannot drift.
 */

export const SWAP_DIM_AFTER_MS = 150;
export const SWAP_FADE_MS = 150;

export type SwapPhase = "idle" | "dim" | "arriving";

/** The class the container carries, by phase: 60% while waiting, then back to full. */
export function swapClass(phase: SwapPhase): string {
  if (phase === "idle") return "opacity-100";
  return "opacity-60";
}

/**
 * The container's own class list. `transition-opacity` is always present — a class
 * that toggles on would animate nothing, because the element had no transition when
 * the value it starts from was painted.
 */
export function swapContainerClass(phase: SwapPhase): string {
  return `${swapClass(phase)} transition-opacity duration-fast ease-out`;
}

/**
 * D116: which way a new selection moved, and the pose it arrives in.
 *
 * On desktop both panes of a master–detail are already on screen, so a change of the
 * chosen row is the only movement there is, and a cross-fade alone does not say which
 * way the reader went. The direction is the list's own order: a row further down the
 * list arrives from the right and travels left — the direction the list is read — and
 * a row further up arrives from the left. A key the order does not hold (the first
 * open, or a row a filter has since removed) travels forward, because a slide that
 * picks a direction at random is worse than one that is always the same.
 */
export type DetailSlide = "idle" | "forward" | "backward";

export function detailSlideDirection(
  previous: string,
  next: string,
  order: string[] | undefined,
): DetailSlide {
  if (previous === next) return "idle";
  const from = order === undefined ? -1 : order.indexOf(previous);
  const to = order === undefined ? -1 : order.indexOf(next);
  return from >= 0 && to >= 0 && to < from ? "backward" : "forward";
}

/**
 * The class a detail pane wears in each pose: `md:` only, because below `md` the pane
 * itself is what slides and the two would compound into one 48px move. The one frame
 * in the incoming pose is what gives `motionEnter` something to animate from.
 */
export function detailSlideClass(slide: DetailSlide): string {
  if (slide === "forward") return "md:translate-x-6 md:opacity-0";
  if (slide === "backward") return "md:-translate-x-6 md:opacity-0";
  return "md:translate-x-0 md:opacity-100";
}
