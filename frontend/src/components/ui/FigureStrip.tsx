import { figures, figureStripNumber, label } from "./kit";

/**
 * DESIGN.md pattern 15: the figure strip.
 *
 * The page's own quantity, stated once at the top. Three figures beat a sentence
 * because they can be compared at a glance and never wrap — and **at most three**,
 * because a fourth is a table and a table is a different page.
 *
 * Figures use tabular Newsreader numerals. Labels sit below them in tight spaces.
 */
export type Figure = {
  /** The count itself, already formatted — `1,180`, `12`, `0`. */
  value: string;
  /** What is counted: `Volumes`, `Issues`, `Read`, `Months`. */
  label: string;
  /**
   * D163b: what the one-word label cannot say. A phone's third of a row holds "Busiest",
   * not "Busiest month, January 2024", so the longer sentence lives here as the figure's
   * `title` — a tooltip and a screen reader's extra, never a second word on the page.
   */
  title?: string;
};

/**
 * D62: a figure whose number a finished job changed pulses once.
 *
 * The toast says what happened; the pulse says *where*. Colour only, at the `slow`
 * token, in and out — a figure that moved is worth one accent beat, and a figure that
 * did not move is not, which is why the caller names the labels rather than the strip
 * guessing from a value it cannot see change.
 */
export function FigureStrip({
  items,
  pulse = [],
}: {
  items: readonly Figure[];
  pulse?: readonly string[];
}) {
  if (items.length === 0) return null;
  return (
    <div
      data-component="FigureStrip"
      data-kit-pattern="figure-strip"
      className="grid grid-flow-col auto-cols-fr gap-x-2 @min-[36rem]:flex @min-[36rem]:flex-wrap @min-[36rem]:gap-x-8"
    >
      {items.slice(0, 3).map((item) => {
        const pulsing = pulse.includes(item.label);
        return (
          <div
            className="flex flex-col gap-1 @min-[36rem]:flex-row @min-[36rem]:items-baseline @min-[36rem]:gap-2"
            key={item.label}
            data-figure={item.label}
            data-pulse={pulsing ? "true" : undefined}
            title={item.title}
          >
            <p
              className={`${figureStripNumber} ${figures} transition-colors duration-slow ease-out ${
                pulsing ? "text-accent" : ""
              }`}
            >
              {item.value}
            </p>
            <p className={label}>
              {item.title && <span className="sr-only">{item.title}</span>}
              <span aria-hidden={item.title ? true : undefined}>{item.label}</span>
            </p>
          </div>
        );
      })}
    </div>
  );
}
