/**
 * One way to write a count.
 *
 * DESIGN.md's Layout section says every count is pluralised by one shared
 * helper, and that the literal "1 issues" is a defect rather than a typo. This
 * is that helper; the verb comes with it because "1 volume has" and "2 volumes
 * have" are the same mistake one word later.
 */

/** `pluralise(1, "issue")` → "1 issue"; `pluralise(2, "issue")` → "2 issues". */
export function pluralise(count: number, singular: string, plural?: string): string {
  return `${count.toLocaleString("en-GB")} ${count === 1 ? singular : (plural ?? `${singular}s`)}`;
}

/** "1 volume has" / "2 volumes have". */
export function pluraliseVerb(count: number, singular: string, plural?: string): string {
  return `${pluralise(count, singular, plural)} ${count === 1 ? "has" : "have"}`;
}

/** "128 issues · 29 volumes", both halves pluralised. */
export function countPair(
  issues: number,
  volumes: number,
): string {
  return `${pluralise(issues, "issue")} · ${pluralise(volumes, "volume")}`;
}

/** Thousands separators, for the counts a page states in its header. */
export function thousands(value: number): string {
  return value.toLocaleString("en-GB");
}
