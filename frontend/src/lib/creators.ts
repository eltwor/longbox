/**
 * The rules the Creators page applies, as pure functions.
 *
 * The panel fetches one payload and the detail pane another; everything that
 * decides *what* they print — which letters a row carries, what the header says,
 * how many aliases are names and how many are a count — lives here, where it can
 * be tested without a server.
 *
 * Two of these exist because DESIGN.md forbids the alternative: a row never draws
 * a bar or a percentage (Not inherited), so the read count is a mono number, and a
 * list of aliases is capped and counted rather than wrapped (pattern 8).
 */

import type { CreatorRoleRun, CreatorVolumeGroup } from "../api";
import { pluralise, thousands } from "./text";

/** D7's four tabs, in the order the page prints them. */
export const CREATOR_TABS = ["all", "writer", "artist", "cover"] as const;
export type CreatorTab = (typeof CREATOR_TABS)[number];

export const TAB_LABELS: Record<CreatorTab, string> = {
  all: "All",
  writer: "Writers",
  artist: "Artists",
  cover: "Cover",
};

/** The uppercase word a labelled run carries, keyed by pattern 7's group. */
export const ROLE_LABELS: Record<string, string> = {
  Writer: "Writer",
  Artist: "Artist",
  Cover: "Cover",
  Other: "Other",
};

/** One letter of a row's mono run: W, A, C or O. */
export type RoleLetter = { letter: string; group: string; title: string };

const LETTERS: { letter: string; group: string; title: string }[] = [
  { letter: "W", group: "Writer", title: "Writer" },
  { letter: "A", group: "Artist", title: "Artist (penciler, inker, colorist)" },
  { letter: "C", group: "Cover", title: "Cover" },
  { letter: "O", group: "Other", title: "Other (letterer, designer)" },
];

/**
 * The letters after a name: what this person does, in four characters or fewer.
 *
 * The group is the server's, because the role vocabulary is (writing, pencils,
 * inks, colour, letters) mapped onto four headings once, in `role_group`. A page
 * that re-derived it could disagree with the credits block beside it.
 */
export function roleLetters(groups: string[] | undefined): RoleLetter[] {
  const held = new Set(groups ?? []);
  return LETTERS.filter((entry) => held.has(entry.group));
}

/** "162 read" — the mono number on the right of a row. */
export function readLabel(read: number): string {
  return thousands(read);
}

/** "866 people" / "1 person": what the panel is offering. */
export function panelCount(total: number): string {
  return pluralise(total, "person", "people");
}

/**
 * "162 read · 12 volumes" — the detail pane's one mono line.
 *
 * The volume count arrives with the grouped issues, a moment after the person, so
 * `volumes === null` prints the half that is known rather than "0 volumes": a page
 * that says zero and then twelve has said something false.
 */
export function countsLine(read: number, volumes: number | null): string {
  if (volumes === null) return `${thousands(read)} read`;
  return `${thousands(read)} read · ${pluralise(volumes, "volume")}`;
}

/** How many aliases are spelled out before the rest are a count. */
export const ALIAS_CAP = 3;

/**
 * "Also known as: Mark Waid · M. Waid · +4 more".
 *
 * Three names is a line; twelve is a paragraph, and the creator's roles are the
 * more useful next line (pattern 8's cap, applied to a prose list).
 */
export function aliasesLine(aliases: string[], cap = ALIAS_CAP): string {
  if (aliases.length === 0) return "";
  const shown = aliases.slice(0, cap).join(" · ");
  const rest = aliases.length - Math.min(cap, aliases.length);
  return `Also credited as ${shown}${rest > 0 ? ` · +${thousands(rest)} more` : ""}`;
}

/**
 * The roles under the name, in the two forms the toggle asks for.
 *
 * "Creative credits only" is on by default because editing credits bury
 * everything (one writer here is credited as an editor on 393 issues and as the
 * writer on 168), so the line shows what he does on the issues the pane lists —
 * and all of it when the reader turns the toggle off.
 */
export function roleLine(roles: { role: string }[], creativeOnly: boolean): string {
  const creative = new Set(["writer", "penciler", "penciller", "inker", "colorist", "colourist", "artist", "cover"]);
  const kept = creativeOnly ? roles.filter((item) => creative.has(item.role)) : roles;
  return kept.map((item) => item.role).sort().join(", ");
}

/** "56 issues · 2022" on a grouped volume row. */
export function volumeMeta(group: CreatorVolumeGroup): string {
  const parts = [pluralise(group.issue_count, "issue")];
  if (group.year !== null) parts.push(String(group.year));
  return parts.join(" · ");
}

/** The uppercase label above a run of pills: the role he did that job in. */
export function runLabel(run: CreatorRoleRun): string {
  return ROLE_LABELS[run.role] ?? "Other";
}

/** "No shelf issue credits this person as an artist" — the pane's empty state. */
const AS_A_ROLE: Record<CreatorTab, string> = {
  all: "",
  writer: "a writer",
  artist: "an artist",
  cover: "a cover artist",
};

export function emptyCopy(tab: CreatorTab): string {
  if (tab === "all") return "No issue on the shelf carries this credit yet.";
  return `No shelf issue credits this person as ${AS_A_ROLE[tab]}.`;
}
