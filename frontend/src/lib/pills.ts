/**
 * Issue-number runs, as pure functions.
 *
 * DESIGN.md pattern 2 says an issue list is chips, and that a run of three or
 * more consecutive numbers collapses to one `#24–#27` pill. The rule is small
 * enough to state in prose and easy enough to get wrong in a component, so it
 * lives here with its own tests and no React.
 *
 * Numbers are strings and stay strings: `23.1`, `616a`, `0` and `[nn]` are all
 * real values in the data, and a number that cannot be counted is never part of
 * a run.
 */

/** One chip, or one collapsed pill standing in for a run. */
export type Run = {
  /** The issue numbers this run covers, ascending. One entry when collapsed. */
  numbers: string[];
  /** True when the run must render as a single `#24–#27` pill. */
  collapsed: boolean;
};

/** A positive integer, which is the only thing that can be "consecutive". */
const NUMBERED = /^[1-9]\d*$/;

/**
 * Anything that sorts as a number, including the point issues (`23.1`) that sit
 * between integers. They sort in place but never join a run: a run is a walk
 * through the integers.
 */
const SORTABLE = /^[1-9]\d*(\.\d+)?$/;

/** A run of this many or more collapses; two is still two chips. */
export const COLLAPSE_AT = 3;

function numbered(value: string): number | null {
  return NUMBERED.test(value) ? Number(value) : null;
}

/**
 * Order the numbers: countable ones ascending, then everything else in the order
 * it arrived. Duplicates go, first occurrence wins — the same issue credited
 * twice is still one issue.
 */
export function sortNumbers(numbers: string[]): string[] {
  const seen = new Set<string>();
  const unique: string[] = [];
  for (const number of numbers) {
    if (!seen.has(number)) {
      seen.add(number);
      unique.push(number);
    }
  }
  const sortable = unique
    .filter((value) => SORTABLE.test(value))
    .sort((a, b) => Number(a) - Number(b));
  // `0`, `[nn]` and `616a` are not positions on the shelf: they keep the order
  // they arrived in and sit after the numbered issues.
  const rest = unique.filter((value) => !SORTABLE.test(value));
  return [...sortable, ...rest];
}

/**
 * Group consecutive issue numbers into runs.
 *
 * A gap starts a new run, a non-countable number is always its own run, and a
 * run of `COLLAPSE_AT` or more is marked collapsed. Callers that care about read
 * state slice the list first: a state change is a gap too.
 */
export function collapseRuns(numbers: string[]): Run[] {
  const runs: Run[] = [];
  let current: string[] = [];

  const close = () => {
    if (current.length > 0) {
      runs.push({ numbers: current, collapsed: current.length >= COLLAPSE_AT });
      current = [];
    }
  };

  for (const number of sortNumbers(numbers)) {
    const value = numbered(number);
    if (value === null) {
      // "0", "23.1", "[nn]" and anything else unnumbered: one chip, never a run.
      close();
      runs.push({ numbers: [number], collapsed: false });
      continue;
    }
    const previous = current.length > 0 ? numbered(current[current.length - 1]) : null;
    if (previous !== null && value === previous + 1) {
      current.push(number);
    } else {
      close();
      current = [number];
    }
  }
  close();

  return runs;
}

/** GCD's placeholder for an issue it has no number for — 116,800 rows carry it. */
export const UNNUMBERED = "[nn]";

/**
 * D189: the number a reader is shown. **Display only.**
 *
 * DESIGN.md pattern 2 permits one exception to "the number exactly as stored": an
 * unnumbered issue prints as `#1`. Nothing else moves — the stored `[nn]` stays in
 * the element's `data-` attributes, in its `title` and in its link, and
 * `collapseRuns` still keys on the stored value, so a displayed `#1` never merges
 * into a real `#1`'s run.
 */
export function displayNumber(number: string): string {
  return number.trim().toLowerCase() === UNNUMBERED ? "1" : number;
}

/** `#24–#27` for a collapsed run, `#24` for one number. */
export function runLabel(numbers: string[]): string {
  if (numbers.length === 0) return "";
  if (numbers.length === 1) return `#${displayNumber(numbers[0])}`;
  return `#${displayNumber(numbers[0])}–#${displayNumber(numbers[numbers.length - 1])}`;
}

/** The counts a caller needs for a "27 issues, read" title. */
export function runTitle(count: number, read: boolean): string {
  return `${count} issue${count === 1 ? "" : "s"}, ${read ? "read" : "unread"}`;
}

/**
 * D187, revised D188, per story in D190: how ONE story's bucket of pills renders, from
 * how many issues that story has in the group.
 *
 * DESIGN.md pattern 2's rule, in one place so the component and its test cannot
 * disagree: **three or more** issues of a story group the pills under a story-title
 * subheading (the way editions and History group volume names for collections);
 * **fewer than three** show no visible label at all — the pill carries a very small `+`
 * that expands a `#N | story` block. D187's middle shape (two labels sitting beside
 * their chips) is gone: it was the one shape that cost the row width without grouping
 * it. D190 is the correction that matters most: the count is the **story's**, never the
 * group's labelled total, so a group whose fifty-two issues carry three different
 * one-issue stories draws three `+` toggles and no subheading at all.
 */
export type StoryLabelMode = "none" | "toggle" | "groups";

/** Where the threshold sits: past two labelled issues, subheadings. */
export const STORY_GROUP_AT = 3;

/** The mode for one story's bucket, from how many issues that story has in the group. */
export function storyLabelMode(labelled: number): StoryLabelMode {
  if (labelled <= 0) return "none";
  if (labelled < STORY_GROUP_AT) return "toggle";
  return "groups";
}

/**
 * D188/D193/D195: which pills start a new line.
 *
 * A volume group's pills wrap, so a labelled #600 in a group that runs #1–#600 sat at the
 * end of one enormous line, reading as an aside about #600's neighbours. D188 broke the
 * line at every story boundary — including the one where a story *ends* — and the owner's
 * 52 record came out as one pill per row. D193 stopped an unlabelled pill starting a line.
 * D195 stopped the rest: **a break is only worth a row when the story is visible**, which
 * means the D190 subheading shape, a story bucket of three or more issues in the group. A
 * `+` pill's story lives in its popover, so it does not break, and a group whose buckets are
 * all one or two issues flows as one row — 52 draws [#6 #8 #10 #30 #50] on a single line.
 * In the subheading shape each story is already its own block under its own heading, so no
 * spacer is needed there either, and an unlabelled pill never starts one. The first pill
 * never breaks; it is already at the start. The answer is keyed by issue number, which is
 * how the component finds one.
 */
export function storyLineBreaks(
  issues: { number: string; storyTitle?: string }[],
): Map<string, boolean> {
  // The buckets, sized the way the component sizes them: consecutive pills of one story,
  // with an unlabelled pill between them skipped rather than ending the story.
  const buckets: { title: string; numbers: string[] }[] = [];
  for (const issue of issues) {
    if (!issue.storyTitle) continue;
    const last = buckets[buckets.length - 1];
    if (last && last.title === issue.storyTitle) last.numbers.push(issue.number);
    else buckets.push({ title: issue.storyTitle, numbers: [issue.number] });
  }
  // D195: only a story that renders as a visible subheading earns a line of its own.
  const headed = new Set(
    buckets
      .filter((bucket) => storyLabelMode(bucket.numbers.length) === "groups")
      .flatMap((bucket) => bucket.numbers),
  );

  const breaks = new Map<string, boolean>();
  let previous: string | null = null;
  for (const [index, issue] of issues.entries()) {
    const story = issue.storyTitle ?? null;
    if (index > 0 && story !== null && story !== previous && headed.has(issue.number)) {
      breaks.set(issue.number, true);
    }
    previous = story;
  }
  return breaks;
}
