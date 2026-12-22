/**
 * The kitchen: every D1 component, with sample data, at three widths.
 *
 * Dev only, and by URL only (`#/__kitchen`). It fetches nothing — components take
 * plain props and this file hands them literals — so it is also the proof that
 * the kit carries no data layer of its own.
 *
 * Three passes: two columns, five columns, and a phone-width column. The point is
 * not beauty but survival: a component that breaks at half width breaks on the
 * Library page, and this is where that is visible without 110 real volumes.
 *
 * Nothing here may show a database id, a source name or a sync field: the samples
 * are what a reader would see.
 */
import { useEffect, useState } from "react";
import { IoDownloadOutline } from "react-icons/io5";

import { BusyButton } from "../components/ui/BusyButton";
import { ChipOverflow } from "../components/ui/ChipOverflow";
import { Collapse } from "../components/ui/Collapse";
import { FadeImage } from "../components/ui/FadeImage";
import { Popover } from "../components/ui/Popover";
import { Skeleton } from "../components/ui/Skeleton";
import {
  clearMotionLog,
  installMotionLog,
  motionLog,
  subscribeMotionLog,
  type MotionEntry,
} from "../dev/motionLog";
import {
  forceReducedMotion,
  useReducedMotion,
  useReducedMotionOverride,
} from "../lib/motion";
import { EmptyState } from "../components/ui/EmptyState";
import { FigureStrip } from "../components/ui/FigureStrip";
import { SectionHeading } from "../components/ui/SectionHeading";
import { Chip } from "../components/ui/Chip";
import { CreditsBlock } from "../components/ui/CreditsBlock";
import { EntityHeader } from "../components/ui/EntityHeader";
import { IssueCard } from "../components/ui/IssueCard";
import { IssuePillList } from "../components/ui/IssuePillList";
import { IssueGridCard, IssueScroller } from "../components/ui/IssueScroller";
import { MasterDetail, MasterRow } from "../components/ui/MasterDetail";
import { MonoStat } from "../components/ui/MonoStat";
import { MonthAccordion } from "../components/ui/MonthAccordion";
import { OverflowMenu } from "../components/ui/OverflowMenu";
import { PageHeader } from "../components/ui/PageHeader";
import { Pagination } from "../components/ui/Pagination";
import { PairPicker, type PickerChoice } from "../components/ui/PairPicker";
import { PortraitCard } from "../components/ui/PortraitCard";
import { ScrollRow } from "../components/ui/ScrollRow";
import { Tabs, TabSelect } from "../components/ui/Tabs";
import { VolumeCard } from "../components/ui/VolumeCard";
import { VolumeGroupRow } from "../components/ui/VolumeGroupRow";
import {
  buttonSecondary,
  cardGrid,
  cardGridDense,
  figureStripNumber,
  figures,
  heroTitle,
  input,
  label,
  mono,
  monogramLetter,
  pageTitle,
  proseLine,
  sectionTitle,
} from "../components/ui/kit";

/** The names the kitchen must carry. The test asserts this list, so keep it true. */
export const KITCHEN_COMPONENTS = [
  "PageHeader",
  "MonoStat",
  "EntityHeader",
  "VolumeCard",
  "PortraitCard",
  "IssueCard",
  "IssueGridCard",
  "ScrollRow",
  "Tabs",
  "TabSelect",
  "Chip",
  "IssuePillList",
  "VolumeGroupRow",
  "MonthAccordion",
  "MasterDetail",
  "MasterRow",
  "CreditsBlock",
  "ChipOverflow",
  "OverflowMenu",
  "Pagination",
  "IssueScroller",
  "PairPicker",
  "FigureStrip",
  "SectionHeading",
  "EmptyState",
  // D57's motion primitives. Every one of them is shown in every pass, because the
  // question they answer — does this survive a 360px column — is the same question.
  "Collapse",
  "Popover",
  "FadeImage",
  "Skeleton",
  "BusyButton",
] as const;

/**
 * The D0c patterns the kitchen exists to show side by side with the real pages.
 * The test asserts every one of them renders in every pass — that is D0d's claim.
 */
export const KITCHEN_PATTERNS = [
  "type-roles",
  "serif-figures",
  "figure-strip",
  "gallery-card",
  "gallery-wall",
  "monogram",
  "day-strip",
  "empty-state",
] as const;

export const KITCHEN_LAYOUTS = ["cols-2", "cols-5", "mobile"] as const;
export type KitchenLayout = (typeof KITCHEN_LAYOUTS)[number];

/**
 * The three passes are *widths*, not grids (D27), and each one is a container (D29).
 *
 * A pass used to be a grid whose only child was the whole sample stream, so at
 * `2xl` that stream was handed one of five columns — a 290px strip — and every card
 * in it was rendered a fifth of the window wide. The card grids inside the samples
 * respond to their container now, so the pass only says how much room they get.
 *
 * `@container` is the second half of that: while the passes were plain divs, a
 * 360px pass held rules that answered the *window*, so on a wide screen the mobile
 * pass showed five cards in a phone column, an entity header laid out as a row and
 * an action row pressed against the title. With the pass as the container, 360px
 * behaves like a phone.
 */
const LAYOUT_CLASS: Record<KitchenLayout, string> = {
  "cols-2": "@container mx-auto w-full md:w-1/2",
  "cols-5": "@container",
  mobile: "@container mx-auto w-[360px] max-w-full",
};

/** What each pass actually is: the same samples at another width, not another page. */
/**
 * D57a: a heading is a name, not a paragraph.
 *
 * These used to be whole sentences in the Section heading role — the room each pass
 * gets, explained inside the `<h2>` itself — which is the sentence that leaked into
 * the kitchen's headings. The name stays in the heading; the explanation is the Prose
 * line under it, where an explanation belongs.
 */
const LAYOUT_TITLE: Record<KitchenLayout, { name: string; note: string }> = {
  "cols-2": {
    name: "2 columns, fixed",
    note: "The half-width column one card gets in a 2-column grid.",
  },
  "cols-5": {
    name: "Responsive card grid at full width",
    note: "2 cols, then 3, 4 and 5 as its own width passes 48rem, 80rem and 96rem.",
  },
  mobile: {
    name: "Mobile",
    note: "Everything at one 360px column, which is where a phone starts.",
  },
};

const sampleIssues = [
  { number: "1", read: true },
  { number: "2", read: true },
  { number: "3", read: false },
  { number: "4", read: false },
  { number: "5", read: false },
  { number: "6", read: true },
  { number: "9", read: false },
  { number: "23.1", read: false },
  { number: "616a", read: true },
  { number: "0", read: false },
  { number: "12", read: true, onShelf: false },
];

const sampleCharacters = [
  "Batman",
  "Robin",
  "Nightwing",
  "Batgirl",
  "Catwoman",
  "James Gordon",
  "Alfred Pennyworth",
  "The Joker",
  "Harley Quinn",
  "Two-Face",
  "Riddler",
  "Poison Ivy",
  "Scarecrow",
  "Ra's al Ghul",
];

/** November 2026: thirty days, four of them read, so the strip shows all three tints. */
const sampleDays = Array.from({ length: 30 }, (_, index) => {
  const day = index + 1;
  if (day === 4) return 1;
  if (day === 11) return 2;
  if (day === 12) return 3;
  if (day === 19) return 5;
  return 0;
});

/**
 * A one-pixel transparent GIF. It is a real load in a browser — so the fade is
 * visible on the dev route — and no load at all in jsdom, which is why the kitchen
 * test can assert the placeholder side of `FadeImage` and never depends on an image.
 */
const sampleCover =
  "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7";

function pause(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** A visible name above each sample, so notes can reference components by name. */
function KitLabel({ name }: { name: string }) {
  return (
    <p className={`${label} mb-2 mt-8 first:mt-0`} data-kit-component={name}>
      {name}
    </p>
  );
}

function KitSamples({ layout }: { layout: KitchenLayout }) {
  const [tab, setTab] = useState("all");
  const [page, setPage] = useState(2);
  const [monthOpen, setMonthOpen] = useState(true);
  const [rowOpen, setRowOpen] = useState(true);
  const [masterOpen, setMasterOpen] = useState(true);
  const [selectedRow, setSelectedRow] = useState("Batman");
  const [first, setFirst] = useState<PickerChoice | null>(null);
  const [second, setSecond] = useState<PickerChoice | null>(null);
  const [collapseOpen, setCollapseOpen] = useState(true);
  // Open by default: the panel is the sample, and a closed one would leave the pass
  // without the component the label above it names.
  const [popoverOpen, setPopoverOpen] = useState(true);

  return (
    <div
      data-kit-pass={layout}
      data-layout={layout}
      className={`space-y-6 ${LAYOUT_CLASS[layout]}`}
    >
      <KitLabel name="PageHeader" />
      <PageHeader
        title="Library"
        subtitle="Volumes you have started, finished, or plan to read."
        meta="110 volumes · 4,592 issues · 793 read"
        actions={
          <button
            type="button"
            aria-label="Export CSV"
            className={`${buttonSecondary} inline-flex shrink-0 items-center gap-1.5`}
          >
            <IoDownloadOutline aria-hidden="true" className="h-4 w-4" />
            <span className="hidden md:inline">Export CSV</span>
          </button>
        }
        search={<input aria-label="Search volumes" placeholder="Search volumes…" className={input} />}
      />

      {/* The type roles D0c set: bigger page and hero titles, a serif prose line,
          a section heading that rules itself off and carries its own count. */}
      <div data-kit-pattern="type-roles" className="space-y-3">
        <p className={pageTitle}>Page title</p>
        <p className={heroTitle}>Hero title</p>
        <p className={proseLine}>
          A prose line: the display face, italic, secondary — for a page's one
          sentence and for an empty state.
        </p>
        <KitLabel name="SectionHeading" />
        <SectionHeading count="110 volumes">Section heading</SectionHeading>
        <p className={label}>Uppercase label</p>
      </div>

      {/* The ≥2rem rule: a figure that big may be serif, with lining and tabular
          figures; anything smaller is mono, always. */}
      <div data-kit-pattern="serif-figures" className="flex flex-wrap items-end gap-8">
        <div>
          <p className={`${figureStripNumber} ${figures}`}>1,180</p>
          <p className={`mt-1 ${label}`}>Serif, 2rem and up</p>
        </div>
        <div>
          <p className={`${mono} text-base`}>1,180</p>
          <p className={`mt-1 ${label}`}>Mono, below 2rem</p>
        </div>
        <p className="max-w-xs text-sm text-muted">
          One exception, three homes: the figure strip, the issue card&rsquo;s number
          and the hero issue number.
        </p>
      </div>

      <KitLabel name="MonoStat" />
      <div className="flex flex-wrap items-center gap-4">
        <MonoStat value={4592} label="issues" suffix="on the shelf" />
        <MonoStat value={793} label="read" />
      </div>

      {/* Pattern 15, in its three recipes. */}
      <SectionHeading count="three recipes">Figure strip</SectionHeading>
      <KitLabel name="FigureStrip" />
      <div className="space-y-4">
        <FigureStrip
          items={[
            { value: "110", label: "Volumes" },
            { value: "4,592", label: "Issues" },
            { value: "793", label: "Read" },
          ]}
        />
        <FigureStrip
          items={[
            { value: "793", label: "Read" },
            { value: "9", label: "Months" },
            { value: "137", label: "Busiest month" },
          ]}
        />
        <FigureStrip
          items={[
            { value: "594", label: "Read" },
            { value: "613", label: "On shelf" },
          ]}
        />
      </div>

      <KitLabel name="EntityHeader + OverflowMenu" />
      <EntityHeader
        kind="Volume"
        title="Batman"
        name="Vol. 3"
        meta="2016 · 52 issues · 5 of 52 read"
        actions={
          <>
            <button type="button" className={buttonSecondary}>
              Reading
            </button>
            <OverflowMenu
              items={[
                { label: "Export YAML", onSelect: () => undefined },
                { label: "Refresh issue list from ComicVine", onSelect: () => undefined },
                { label: "Remove from library", onSelect: () => undefined, danger: true },
              ]}
            />
          </>
        }
      />

      <KitLabel name="VolumeCard + PortraitCard" />
      <div data-kit-grid="card" className={cardGrid}>
        <VolumeCard name="Batman" subtitle="50 of 163 read" />
        <PortraitCard name="Robin" realName="Tim Drake" readCount={12} issueCount={84} />
        <PortraitCard name="Nightwing" realName="Dick Grayson" readCount={31} issueCount={153} />
      </div>

      <KitLabel name="ScrollRow + IssueCard" />
      <ScrollRow count={4}>
        {["1", "2", "3", "4"].map((number) => (
          <IssueCard key={number} number={number} title="The Lazarus Pit" read={number === "2"} />
        ))}
      </ScrollRow>

      {/* Pattern 13b: the scrim card on its own denser wall. Read is the corner
          check; the volume title is the card's tooltip, not a line under it. */}
      <KitLabel name="IssueGridCard" />
      <div data-kit-pattern="gallery-wall" data-kit-grid="dense" className={cardGridDense}>
        {[
          ["Batman", "23", true],
          ["Detective Comics", "1012", false],
          ["52", "1", true],
          ["Green Lantern", "7", false],
          ["JLA", "41", true],
          ["Nightwing", "88", false],
          ["Catwoman", "3", true],
          ["Robin", "5", false],
        ].map(([volumeName, number, read]) => (
          <IssueGridCard
            key={`${volumeName}-${number}`}
            volumeName={String(volumeName)}
            number={String(number)}
            read={Boolean(read)}
            onToggleRead={() => undefined}
          />
        ))}
      </div>

      {/* The empty state: one serif sentence and one action. */}
      <KitLabel name="EmptyState" />
      <SectionHeading>Nothing here yet</SectionHeading>
      <EmptyState
        action={
          <button type="button" className={buttonSecondary}>
            Open the shelf
          </button>
        }
      >
        No shelf issues with this character — yet.
      </EmptyState>

      <KitLabel name="Tabs + TabSelect" />
      <Tabs
        tabs={[
          { value: "all", label: "All", count: 110 },
          { value: "reading", label: "Reading", count: 8 },
          { value: "read", label: "Finished", count: 41 },
        ]}
        value={tab}
        onChange={setTab}
      />
      <TabSelect
        ariaLabel="Shelf status"
        tabs={[
          { value: "all", label: "All", count: 110 },
          { value: "read", label: "Finished", count: 41 },
        ]}
        value={tab}
        onChange={setTab}
      />

      <KitLabel name="Chip" />
      <div className="flex flex-wrap gap-1">
        <Chip active>All</Chip>
        <Chip onClick={() => undefined}>Noir</Chip>
        <Chip onRemove={() => undefined} removeLabel="Remove Noir">
          Noir
        </Chip>
      </div>

      <KitLabel name="IssuePillList" />
      <IssuePillList issues={sampleIssues} />

      <KitLabel name="VolumeGroupRow" />
      <ul className="list-none p-0">
        <VolumeGroupRow
          name="Batman"
          meta="2016 · 12 issues"
          open={rowOpen}
          onToggle={() => setRowOpen((value) => !value)}
        >
          <IssuePillList issues={sampleIssues.slice(0, 6)} />
        </VolumeGroupRow>
      </ul>

      <KitLabel name="MonthAccordion" />
      <MonthAccordion
        title="November 2026"
        issueCount={137}
        groupCount={15}
        days={sampleDays}
        open={monthOpen}
        onToggle={() => setMonthOpen((value) => !value)}
      >
        <ul className="list-none p-0">
          <VolumeGroupRow name="Detective Comics" meta="2016 · 9 issues" open onToggle={() => undefined}>
            <IssuePillList issues={sampleIssues.slice(0, 3)} />
          </VolumeGroupRow>
        </ul>
      </MonthAccordion>

      <KitLabel name="MasterDetail + MasterRow" />
      <MasterDetail
        label="Editions"
        panelLabel="12 editions"
        filter={{ value: "", onChange: () => undefined, placeholder: "Filter editions…" }}
        rows={["The 52 Omnibus", "52, Vol. 1", "Absolute Batman, Vol. 1"].map((name) => (
          <MasterRow
            key={name}
            name={name}
            meta="3 / 12"
            active={selectedRow === name}
            onSelect={() => setSelectedRow(name)}
          />
        ))}
        detail={
          <div>
            <p className="text-sm text-muted">Selected: {selectedRow}</p>
          </div>
        }
        detailOpen={masterOpen}
        onBack={() => setMasterOpen(false)}
        backLabel="Editions"
      />

      <KitLabel name="CreditsBlock" />
      <CreditsBlock
        groups={[
          {
            role: "Writer",
            people: [{ name: "Tom King" }, { name: "Scott Snyder", roles: "writer" }],
          },
          {
            role: "Artist",
            people: [{ name: "Mikel Janín", roles: "penciler, inker" }],
          },
          { role: "Cover", people: [{ name: "Greg Capullo", roles: "cover" }] },
        ]}
      />

      <KitLabel name="ChipOverflow" />
      <ChipOverflow
        items={sampleCharacters.map((name) => (
          <Chip key={name}>{name}</Chip>
        ))}
        noun="character"
      />

      {/* --- D57: the motion primitives ------------------------------------- */}
      <KitLabel name="Collapse" />
      <div className="space-y-2">
        <button
          type="button"
          onClick={() => setCollapseOpen((value) => !value)}
          className={buttonSecondary}
        >
          {collapseOpen ? "Collapse it" : "Expand it"}
        </button>
        <Collapse open={collapseOpen} id={`kitchen-collapse-${layout}`}>
          <p className="py-2 text-sm text-muted">
            The accordion body: grid rows <span className={mono}>0fr → 1fr</span>, the
            one layout animation the rules allow, set instantly when the reader asks
            for less motion.
          </p>
        </Collapse>
      </div>

      <KitLabel name="Popover" />
      <div className="relative inline-block">
        <button
          type="button"
          aria-haspopup="dialog"
          aria-expanded={popoverOpen}
          onClick={() => setPopoverOpen((value) => !value)}
          className={buttonSecondary}
        >
          Open the panel
        </button>
        <Popover open={popoverOpen} label="Sample popover">
          <p className="px-3 py-2 text-sm text-body">
            A panel with an enter and an exit. The exit plays before it unmounts.
          </p>
        </Popover>
      </div>

      <KitLabel name="FadeImage" />
      <div className="flex flex-wrap items-start gap-4">
        <FadeImage
          src={sampleCover}
          ratio="3 / 4"
          className="w-28 rounded-lg border border-line"
          placeholder={
            <div className="flex h-full w-full items-center justify-center bg-raised">
              <span className={monogramLetter}>B</span>
            </div>
          }
        />
        <p className="max-w-xs text-sm text-muted">
          The placeholder is underneath and always painted; the image fades in over it
          when it loads, and a broken URL keeps the placeholder instead of a blank
          card.
        </p>
      </div>

      <KitLabel name="Skeleton" />
      <div className="flex gap-3">
        <Skeleton className="h-40 w-28" />
        <Skeleton className="h-40 w-28" delay={0} />
      </div>

      <KitLabel name="BusyButton" />
      <div className="flex flex-wrap items-center gap-3">
        <BusyButton
          onRun={() => pause(600)}
          busyLabel="Writing…"
          className={buttonSecondary}
        >
          Write something
        </BusyButton>
        <p className="max-w-xs text-sm text-muted">
          aria-busy, one request per press, and no visible change for the first 300ms
          — a local write that settles in 40ms must not flicker.
        </p>
      </div>

      <KitLabel name="Pagination" />
      <Pagination page={page} pageCount={195} onPage={setPage} />

      <KitLabel name="IssueScroller" />
      <IssueScroller
        issues={["1", "2", "3", "4", "5"].map((number) => ({
          number,
          title: "The Lazarus Pit",
          read: number === "2" || number === "3",
        }))}
      />

      <KitLabel name="PairPicker" />
      <PairPicker
        first={first}
        second={second}
        onPickFirst={setFirst}
        onPickSecond={setSecond}
        onSearch={(query) =>
          [
            { name: "Robin", disambiguation: "Tim Drake", readCount: 12 },
            { name: "Robin", disambiguation: "Dick Grayson", readCount: 31 },
            { name: "Robin", disambiguation: "Damian Wayne", readCount: 4 },
          ].filter((option) => option.name.toLowerCase().includes(query.toLowerCase()))
        }
      />

      <p className="text-xs text-muted">
        Layout <span className="font-mono">{layout}</span>.
      </p>
    </div>
  );
}

/**
 * D57: the browser's own account of what moved, and the switch that turns movement off.
 *
 * This panel is page-level rather than per pass: reduced motion belongs to the reader,
 * not to a width, and the log is one document stream. jsdom fires no CSS transitions,
 * so on a test run the list stays empty until a test dispatches the event — which is
 * exactly what the motion tests do.
 */
function MotionPanel() {
  const reduced = useReducedMotion();
  const override = useReducedMotionOverride();
  const [entries, setEntries] = useState<readonly MotionEntry[]>(() => motionLog());

  useEffect(() => {
    installMotionLog();
    return subscribeMotionLog(() => setEntries([...motionLog()]));
  }, []);

  const next = override === null ? true : override ? false : null;
  const state =
    override === null
      ? `system (${reduced ? "on" : "off"})`
      : reduced
        ? "forced on"
        : "forced off";

  return (
    <section data-kit-motion className="mb-12 space-y-3">
      <h2 className={sectionTitle}>Motion</h2>
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          data-kit-motion-toggle
          data-reduced={reduced ? "true" : "false"}
          onClick={() => forceReducedMotion(next)}
          className={buttonSecondary}
        >
          Reduced motion: {state}
        </button>
        <button type="button" onClick={() => clearMotionLog()} className={buttonSecondary}>
          Clear the log
        </button>
        {/* D90: the reel. The address is `App`'s MOTION_PATH, and the kitchen test pins
            the two together — a link that drifted would fall through to the library. */}
        <a href="#/__kitchen/motion" data-kit-motion-reel="" className={buttonSecondary}>
          Motion reel
        </a>
        <p className="max-w-md text-sm text-muted">
          The switch forces the answer the primitives read, so a reviewer can see both
          states without changing a system setting. The log is the browser&rsquo;s own
          events: which property moved, on which element, for how long.
        </p>
      </div>
      <ol data-kit-motion-log className="space-y-1">
        {entries.length === 0 ? (
          <li className={mono}>nothing has animated yet</li>
        ) : (
          entries.slice(-8).map((entry, index) => (
            <li key={`${entry.selector}-${entry.property}-${index}`} className={mono}>
              {entry.kind} · {entry.property} · {entry.durationMs}ms · {entry.selector}
            </li>
          ))
        )}
      </ol>
    </section>
  );
}

export default function Kitchen() {
  return (
    <div data-kitchen className="min-h-screen bg-base text-body">
      <main className="mx-auto max-w-7xl px-6 py-8">
        <PageHeader
          title="Kitchen"
          subtitle="Every component and every D0c pattern, with sample data. Dev only."
          meta={`${KITCHEN_COMPONENTS.length} components · ${KITCHEN_PATTERNS.length} patterns · 3 layouts`}
        />
        <MotionPanel />
        {/* D98: the Part B prototype's door. `App` owns the address, and the kitchen
            test pins the two together — a link that drifted would fall through to the
            library and ask it for a page that does not exist. */}
        <section data-kit-tint className="mb-12 space-y-3">
          <h2 className={sectionTitle}>Prototypes</h2>
          <div className="flex flex-wrap items-center gap-3">
            <a href="#/__kitchen/tint" data-kit-tint-reel="" className={buttonSecondary}>
              Cover tint
            </a>
            <p className="max-w-md text-sm text-muted">
              A mock entity header lit by its cover&rsquo;s own colour, on real shelf
              volumes: the wash, the glow, the border and the bar that Part B asks for,
              plus two hand-set extremes for the contrast check.
            </p>
          </div>
        </section>
        {KITCHEN_LAYOUTS.map((layout) => (
          <section key={layout} className="mb-12">
            <h2 className={sectionTitle}>{LAYOUT_TITLE[layout].name}</h2>
            <p className={`mb-3 ${proseLine}`}>{LAYOUT_TITLE[layout].note}</p>
            <KitSamples layout={layout} />
          </section>
        ))}
        <p className={mono}>
          PATTERNS {KITCHEN_PATTERNS.join(" ")}
        </p>
        <p className={mono}>RENDERED {KITCHEN_COMPONENTS.length} components × 3 layouts</p>
      </main>
    </div>
  );
}
