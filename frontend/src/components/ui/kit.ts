/**
 * The class strings DESIGN.md repeats, in one place.
 *
 * Not tokens — those live in `index.css` as `@theme` variables. These are the
 * component shapes DESIGN.md records (Buttons, Inputs, the Type roles, the
 * shadows), so a component that says `buttonSecondary` is saying what the design
 * document says, and a change here is a change to the document.
 *
 * Nothing in this file may invent a colour, radius, shadow or size: every value
 * below is quoted from DESIGN.md, and `kitchen.test.tsx` fails on a raw hex.
 */

/** Lining figures align the Newsreader counts in a summary. */
export const figures = "[font-feature-settings:'lnum'_1,'tnum'_1]";

/** Type roles. */
export const pageTitle =
  "font-display text-[1.875rem] font-medium leading-[1.1] tracking-[-0.02em] @min-[48rem]:text-[2rem] text-body";
export const heroTitle =
  "font-display text-[1.875rem] font-medium leading-[1.1] tracking-[-0.02em] text-body @min-[48rem]:text-[2.625rem]";
/** One step down for long names. */
const heroTitleCompact =
  "font-display text-[1.625rem] font-medium leading-[1.1] tracking-[-0.02em] text-body @min-[48rem]:text-[2.125rem]";

export function heroTitleFor(title: string, clamp = true): string {
  const size = title.length > 40 ? heroTitleCompact : heroTitle;
  // D113: the volume page prints the whole name. Its title is the book the reader
  // opened, and "Vol. 3: The Brave and the Bold" cut after two lines is a name he then
  // has to hover to read. Every other detail page keeps the clamp; the flag makes the
  // difference explicit at the call site rather than a second role in this file.
  return `${size} text-balance${clamp ? " line-clamp-2" : ""}`;
}
/* D149: below `md` a page's one sentence is a single line (D148's "Meta lines are one
   line"); from `md` up it is prose again. */
export const proseLine =
  "font-display italic text-lg text-muted line-clamp-1 @min-[48rem]:line-clamp-none";
export const sectionTitle =
  "mb-3 font-display text-xl font-medium text-body";
export const mono = "font-mono text-xs tabular-nums text-dim";
export const monoMuted = "font-mono text-xs tabular-nums text-muted";
export const label = "text-[0.65rem] uppercase tracking-[0.12em] text-dim";

/** Summary figures and the monogram a missing portrait gets. */
export const figureStripNumber =
  "font-display text-2xl leading-none tabular-nums text-body";
export const monogramLetter = "font-display text-[4rem] leading-none text-dim";

/** The State badge, which is a label with an icon and no pill behind it. */
export const stateBadge = "inline-flex items-center gap-1.5 text-[0.68rem] font-medium";

/** Buttons. */
export const backLink =
  "inline-flex min-h-10 items-center text-sm text-muted transition-colors hover:text-accent-soft";
export const filterSelect =
  "min-h-10 min-w-0 max-w-full cursor-pointer truncate rounded-md bg-transparent px-1 text-sm text-muted transition-colors hover:bg-surface hover:text-body focus:text-body [&_option]:bg-surface";
export const buttonPrimary =
  "rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-[color:var(--color-base)] transition-colors hover:bg-accent-soft disabled:opacity-40";
/**
 * D99: the secondary button's skin, without its transition, so a caller that also
 * presses can name colour and movement once instead of stacking two declarations.
 */
const buttonSecondarySkin =
  "rounded-md border border-line bg-transparent px-3 py-1.5 text-sm text-body hover:border-muted hover:bg-raised disabled:opacity-40";
export const buttonSecondary = `${buttonSecondarySkin} transition-colors`;
export const buttonIcon =
  "inline-flex h-10 w-10 items-center justify-center rounded-md border border-transparent text-muted transition-colors hover:text-body hover:bg-raised disabled:opacity-40 md:h-9 md:w-9";
/**
 * The Icon button in its pressed form: the primary fill on the Icon button's own
 * square, so a toggle reads as "on" without changing shape.
 *
 * Both halves are recorded shapes — DESIGN.md's primary button fill and its
 * `h-9 w-9` icon button (40px below `md`, the fingertip the mobile rules ask for)
 * — and neither is re-derived here. The Reading toggle needs it because two skins
 * that each carry their own padding cannot sit on one 40px square: `.px-3` wins
 * the cascade over a same-layer `px-0`, which left the glyph in a 14px box.
 */
export const buttonIconPressed =
  "inline-flex h-10 w-10 items-center justify-center rounded-md bg-accent text-[color:var(--color-base)] font-medium transition-colors hover:bg-accent-soft disabled:opacity-40 md:h-9 md:w-9";
export const buttonIconRound =
  "inline-flex h-10 w-10 items-center justify-center rounded-full border border-line bg-surface/95 text-body backdrop-blur transition-colors hover:border-accent hover:text-accent md:h-9 md:w-9";

/**
 * D64: the cover editor's trigger, and the rule for when it is on screen.
 *
 * A cover is a picture; a button sitting on its corner is furniture the reader did not
 * ask for, and on a wall of sixty covers it is sixty buttons over sixty images. So the
 * trigger is drawn only while the cover is being looked at — the *card* the cover sits
 * in is the `group`, so hovering anywhere on it counts, and `group-focus-within` means
 * a keyboard reader tabs into the card and sees the control appear before it reaches it.
 *
 * Always show the trigger on devices with touch input or no hover. On phones
 * the volume page hosts the editor and cards omit the corner controls.
 *
 * One transition naming its three properties rather than `transition-colors` plus
 * `transition-opacity` stacked: two utilities for one property is a class-order
 * accident, and Motion forbids `all` but not a named list.
 */
export const coverTrigger =
  "opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 focus-within:opacity-100 max-[48rem]:opacity-100 [@media(hover:none)]:opacity-100 [@media(any-pointer:coarse)]:opacity-100";

export const coverTriggerButton =
  `inline-flex h-9 w-9 items-center justify-center rounded-full border border-line bg-surface/95 text-body backdrop-blur transition-[opacity,border-color,color] duration-fast ease-out hover:border-accent hover:text-accent ${coverTrigger}`;

/** Inputs. */
export const input =
  "rounded-md border border-line bg-surface px-3 py-2 text-sm text-body placeholder:text-muted focus:border-accent";

/** Shared shadow for volume, issue and portrait artwork. */
export const shadowVolume = "shadow-[0_3px_10px_rgba(0,0,0,0.28)]";
export const shadowCard =
  "shadow-[0_0_2px_rgba(0,0,0,0.25),0_10px_24px_-8px_rgba(0,0,0,0.6)]";
export const shadowModal = "shadow-[0_20px_60px_-20px_rgba(0,0,0,0.9)]";

/**
 * D149 / DESIGN.md Mobile density: a chip, tab or range row **never wraps below `md`**.
 *
 * One line that scrolls sideways with snap points and a hidden scrollbar, so the row
 * still says there is more to the right; from `md` up the desktop wrap stands. The gap
 * is the caller's, because the rows that use this are not all the same density.
 */
export const chipRow =
  "flex items-center overflow-x-auto pb-1 [scrollbar-width:none] snap-x md:flex-wrap md:overflow-visible md:pb-0";

/** Library's captioned covers respond to the width of the collection. */
export const volumeGrid =
  "grid grid-cols-2 gap-x-4 gap-y-6 @min-[28rem]:grid-cols-3 @min-[38rem]:grid-cols-4 @min-[49rem]:grid-cols-5 @min-[60rem]:grid-cols-6 @min-[72rem]:grid-cols-7 @min-[49rem]:gap-x-5 @min-[49rem]:gap-y-8";

export const cardGrid =
  "grid grid-cols-2 gap-4 @min-[48rem]:grid-cols-3 @min-[80rem]:grid-cols-4 @min-[96rem]:grid-cols-5";

/** The kitchen's gallery sample uses the same columns as the issue shelf. */
export const cardGridDense = volumeGrid;

/** Initials for a missing cover: words over one letter, three at most. */
export function initials(name: string): string {
  const words = name
    .replace(/[^A-Za-z ]/g, " ")
    .split(/\s+/)
    .filter((word) => word && !["of", "the", "and"].includes(word.toLowerCase()));
  if (words.length === 0) return "?";
  if (words.length === 1) return words[0].slice(0, 3).toUpperCase();
  return words
    .slice(0, 3)
    .map((word) => word[0])
    .join("")
    .toUpperCase();
}

/**
 * Motion (DESIGN.md, Motion; the primitives D57 built on it).
 *
 * Every transition names the properties it moves, and every duration is a token:
 * `duration-base` in, `duration-fast` out, `ease-out` arriving and `ease-in`
 * leaving. No transition here names every property, and no duration is written as a
 * literal — the stylesheet declares the values and `test_design_patterns.py` keeps it
 * that way.
 */
export const motionColour = "transition-colors duration-base ease-out";
export const motionFadeIn = "transition-opacity duration-base ease-out";
export const motionFadeOut = "transition-opacity duration-fast ease-in";

/**
 * D96: the movement properties, all four of them, on every transition that moves.
 *
 * Tailwind v4 does not compose movement into `transform`: `translate-y-*`, `scale-*`
 * and `rotate-*` set the separate CSS properties `translate`, `scale` and `rotate`.
 * `transition-transform` names `transform` and nothing else, so a menu that slid 4px
 * and scaled 2% snapped into place while its opacity faded — which is exactly what
 * the owner saw in Firefox and Edge on `#/__kitchen/motion`. `transform` stays in the
 * list because an inline `style.transform` (a progress bar, a tab underline) is still
 * that property; naming a property the element never sets costs nothing.
 *
 * The list is spelled out at each site rather than interpolated: Tailwind scans
 * source text for class names, and `transition-[${...}]` is a class it cannot see.
 */
export const motionLift =
  "transition-[transform,translate,scale,rotate] duration-slow ease-out";

/**
 * D58: a press, and the three mutation roles built on these tokens.
 *
 * `pressScale` is the whole of a press — 0.96, `duration-press`, no colour change —
 * and it is a class rather than an event because a pointer that goes down and comes
 * up should cost nothing in JS. `glyphScale` is the check or star inside a control,
 * which is a `transform` at `duration-fast`; `markReadDim` is `opacity` at
 * `duration-base`, for an element that moves nothing else. A card does not: it moves
 * opacity, transform and its border together, so it takes `motionCard` and never
 * stacks these three. The grey step of a read card is deliberate and not animated:
 * `filter` is on the rules' forbidden list.
 */
/**
 * D65: the card's own transition — one declaration, three properties, three durations.
 *
 * A card moves three things: its read dim (`opacity`), the hover lift (`transform`) and
 * the border, whether the hover's accent or a failed write's rose. Written as three
 * utilities — `transition-opacity`, `transition-transform`, `transition-colors` — the
 * element gets three `transition-property` declarations and exactly one of them
 * survives the cascade, which is why the dim looked inert: the card was transitioning
 * `transform` and nothing else. One shorthand with a duration and a curve per property
 * is what the rules actually describe, and it is the same device as `motionRows`.
 *
 * The tokens are the values, never a literal millisecond: dim `base`, lift and colour
 * `slow`, matching the Motion recipes for those three.
 */
export const motionCard =
  "[transition:opacity_var(--transition-duration-base)_var(--ease-out),transform_var(--transition-duration-slow)_var(--ease-out),translate_var(--transition-duration-slow)_var(--ease-out),scale_var(--transition-duration-slow)_var(--ease-out),rotate_var(--transition-duration-slow)_var(--ease-out),border-color_var(--transition-duration-slow)_var(--ease-out)]";

export const motionPress =
  "transition-[transform,translate,scale,rotate] duration-press ease-out";

/**
 * D99: the press that also tints — colour *and* movement in one declaration.
 *
 * Measured in Chromium against the running app, not reasoned about: an element
 * carrying `transition-colors` and `motionPress` at once computes
 *
 *     transition-property: color, background-color, border-color, …
 *     transition-duration: 0.32s
 *
 * — the colour list wins, the press duration comes along with it, and the press scale
 * names no property at all, so it snaps. Both utilities are one `transition-property`
 * declaration at the same specificity; which survives is stylesheet order, never
 * intent. So the tint and the movement live in one shorthand with a duration per
 * property, exactly the device `motionCard` uses: colour at `base` in, which is what
 * DESIGN.md's toggle row asks for, and the movement at `press`.
 *
 * Only for an element that does both. A control that merely presses keeps
 * `motionPress`, and one that merely tints keeps `transition-colors`.
 */
export const motionPressColor =
  "[transition:color_var(--transition-duration-base)_var(--ease-out),border-color_var(--transition-duration-base)_var(--ease-out),background-color_var(--transition-duration-base)_var(--ease-out),outline-color_var(--transition-duration-base)_var(--ease-out),transform_var(--transition-duration-press)_var(--ease-out),translate_var(--transition-duration-press)_var(--ease-out),scale_var(--transition-duration-press)_var(--ease-out),rotate_var(--transition-duration-press)_var(--ease-out)]";

export const pressScale = "active:scale-[0.96]";

/**
 * D99: `buttonSecondary`'s skin with the tint-and-press shorthand, for the one
 * secondary button that also presses — the issue page's read toggle.
 *
 * It lives here rather than beside `buttonSecondary` because this file is evaluated
 * top to bottom, and the shorthand is declared below the buttons.
 */
export const buttonSecondaryPressed = `${buttonSecondarySkin} ${motionPressColor}`;
export const glyphScale =
  "transition-[transform,translate,scale,rotate] duration-fast ease-out";
export const markReadDim = "transition-opacity duration-base ease-out";

/**
 * D58: a failed write leaves a rose border for one `slow` beat, then goes.
 *
 * Rose is already the app's failure colour (every `role="alert"` line and DESIGN.md's
 * Toast row), so the flash reuses it rather than inventing a warning tint. It is a
 * colour transition, which is what a rollback can animate without moving the layout.
 */
export const failureFlash = "border-rose-400/70";
export const motionFlash = "transition-colors duration-slow ease-out";

/**
 * The one layout animation the rules allow: an accordion's rows, `0fr` → `1fr`.
 *
 * Written as an arbitrary property rather than a utility because Tailwind has no
 * `grid-template-rows` transition class, and the value has to be the token — a
 * bracket with `200ms` in it would be the arbitrary duration the rules forbid.
 */
export const motionRows =
  "[transition:grid-template-rows_var(--transition-duration-base)_var(--ease-out)]";

/**
 * D106: an enter that moves keeps its fade and its movement on separate clocks.
 *
 * One `[transition:...]` shorthand per element — the same device as `motionCard` — so
 * the element has exactly one declaration and the browser cannot pick the wrong list.
 * Opacity takes `fast` on `ease-out`; the four movement properties take `move` on
 * `ease-move`, which is 320ms and a gentler curve, so the fade is over at 150ms and the
 * element is still visibly arriving at 300. Sharing one curve front-loads both and the
 * move hides inside the fade: the owner's "only opacity animates" in Edge and Firefox,
 * measured correct in the compiled CSS, was this, not a missing property.
 *
 * An exit stays `motionExit` — opacity only at `fast` — because a thing leaving does not
 * need to travel, and D60's rule is that it goes faster than it arrived.
 */
export const motionEnter =
  "[transition:opacity_var(--transition-duration-fast)_var(--ease-out),transform_var(--transition-duration-move)_var(--ease-move),translate_var(--transition-duration-move)_var(--ease-move),scale_var(--transition-duration-move)_var(--ease-move),rotate_var(--transition-duration-move)_var(--ease-move)]";

/** The exit half: opacity at `fast`, `ease-in`, and the element takes no clicks. */
export const motionExit = "pointer-events-none opacity-0 transition-opacity duration-fast ease-in";
