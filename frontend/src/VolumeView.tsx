import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
} from "react";
import {
  IoArrowBackOutline,
  IoBanOutline,
  IoGridOutline,
  IoListOutline,
  IoPlayOutline,
  IoBookOutline,
  IoBookmarkOutline,
  IoCloudDownloadOutline,
  IoDownloadOutline,
  IoEyeOffOutline,
  IoGitCompareOutline,
  IoLayersOutline,
  IoLibraryOutline,
  IoRefreshOutline,
} from "react-icons/io5";

import {
  advanceSeriesNextRelease,
  deepFetchVolume,
  enrichVolume,
  fetchVolumeExport,
  fetchVolumePage,
  fetchVolumePairing,
  forgetLibrary,
  forgetVolume,
  pairVolume,
  fetchVolumeIssues,
  markIssueRead,
  markVolumeRead,
  markVolumeReadAll,
  setEditionOwned,
  setSeriesFavourite,
  setSeriesHidden,
  setSeriesNextRelease,
  setSeriesOngoing,
  setSeriesReading,
  setSeriesTags,
  setVolumeIgnored,
  unmarkIssueRead,
  unmarkVolumeReadAll,
  type VolumeExport,
  type VolumePageData,
  type VolumePairingChoice,
  type VolumePageEdition,
  type VolumePageIssue,
  type FetchJobState,
} from "./api";
import { Chip } from "./components/ui/Chip";
import { CoverEditor } from "./components/ui/CoverEditor";
import { DescriptionEditor } from "./components/ui/DescriptionEditor";
import { CreditsBlock } from "./components/ui/CreditsBlock";
import { EntityHeader, entityTint } from "./components/ui/EntityHeader";
import { FetchProgress } from "./components/ui/FetchProgress";
import {
  characterHref,
  creatorHref,
  issueHref,
  plainClick,
  volumeHref,
} from "./components/ui/EntityLink";
import { inReadingOrder, IssueScroller, type ScrollerIssue } from "./components/ui/IssueScroller";
import { Popover } from "./components/ui/Popover";
import { Modal } from "./Modal";
import { errorMessage } from "./lib/errors";
import { useFailureFlash, useOptimisticReads } from "./lib/mutation";
import { KindBadge } from "./components/ui/KindBadge";
import { OngoingBadge, ongoingState } from "./components/ui/OngoingBadge";
import { ActionsMenu } from "./components/ui/ActionsMenu";
import { WIDE_QUERY, useMediaQuery } from "./lib/media";
import { ScrollRow } from "./components/ui/ScrollRow";
import { VolumeCard } from "./components/ui/VolumeCard";
import {
  backLink,
  buttonPrimary,
  filterSelect,
  buttonIcon,
  buttonIconPressed,
  buttonSecondary,
  chipRow,
  input as inputClass,
  label as labelClass,
  mono,
  monoMuted,
  sectionTitle,
  stateBadge,
} from "./components/ui/kit";
import { CoverStar } from "./components/ui/CoverStar";
import { IssueTable } from "./components/ui/IssueTable";
import { MarkAllRead, UnmarkAllRead } from "./components/ui/MarkAllRead";
import { OnShelfBadge } from "./components/ui/OnShelfBadge";
import { TagRow } from "./components/ui/TagRow";
import { VolumeJob } from "./components/ui/VolumeJob";
import { watchFetch } from "./lib/fetches";
import { pairingLine } from "./lib/pairing";
import { displayNumber } from "./lib/pills";
import { pluralise, thousands } from "./lib/text";
import {
  FILTER_LABELS,
  ISSUE_FILTERS,
  CHIP_CAP,
  characterIds,
  characterTitle,
  collectedLine,
  creditGroups,
  editionFooter,
  editionRange,
  deepFetchHint,
  editionSubtitle,
  fetchQueue,
  filterIssues,
  hideLabel,
  ignoreLabel,
  issueKey,
  issueCounts,
  compactMetaLine,
  compactReadLine,
  nextReleaseLine,
  ongoingToggleLabel,
  rangePicked,
  readLine,
  runTotals,
  showsNextRelease,
  showAllLabel,
  shortDate,
  today,
  type IssueFilter,
} from "./lib/volume";
import { Toast, useToast } from "./Toast";

/**
 * The volume page (D4).
 *
 * Five sections and one payload: the header states the run and how far through it
 * I am, the action row holds the two things a reader does (Reading, Mark all read)
 * beside the overflow menu DESIGN.md pattern 9 keeps the rest in, the issues are a
 * pattern-13 scroller that mounts one range of a hundred at a time, and below it
 * what collects them and who made them.
 *
 * The page decides nothing the server can decide: the three states, the counts,
 * the chapter of the run and the credit groups all arrive computed.
 */
/** D163: rows a credits group shows below `md` before the section button. */
const CREDITS_PER_GROUP = 4;

export function VolumeView({
  cvVolumeId,
  onBack,
  backHref = "#/discover",
  onOpenIssue,
  onOpenCreator,
  onOpenCharacter,
}: {
  cvVolumeId: number;
  onBack: () => void;
  /** D70: where Back goes when the app has no history — the address it names. */
  backHref?: string;
  onOpenIssue?: (issueId: number) => void;
  /** D114: the creator a credit line opens. Without it the browser follows the hash. */
  onOpenCreator?: (canonicalCreatorId: number) => void;
  /** D114: the character a chip opens. Without it the browser follows the hash. */
  onOpenCharacter?: (canonicalCharacterId: number) => void;
}) {
  const [page, setPage] = useState<VolumePageData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const [marking, setMarking] = useState(false);
  const [tagBusy, setTagBusy] = useState(false);
  const [fetching, setFetching] = useState(false);
  const [deepFetching, setDeepFetching] = useState(false);
  // D43: the pass runs on the server, so the button follows its counters.
  const [deepJob, setDeepJob] = useState<FetchJobState | null>(null);
  // D96: and so does the refresh pass, which used to say only that it had started.
  const [refreshJob, setRefreshJob] = useState<FetchJobState | null>(null);
  // D88: the deep fetch's picker. `picked` is the chosen issue ids, opened on the
  // unfetched ones because that is the whole job the plain click used to do.
  const [pickerOpen, setPickerOpen] = useState(false);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [rangeFrom, setRangeFrom] = useState("");
  const [rangeTo, setRangeTo] = useState("");
  const [enriching, setEnriching] = useState(false);
  const [exported, setExported] = useState<VolumeExport | null>(null);
  const [exporting, setExporting] = useState(false);
  const [mode, setMode] = useState<"cards" | "table">("cards");
  // D208: the table's selection, held here so it survives pagination. Keyed by
  // canonical issue id; rows without one never enter it.
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [bulkReadAt, setBulkReadAt] = useState(() => today());
  const [bulkBusy, setBulkBusy] = useState(false);
  const [filter, setFilter] = useState<IssueFilter>("all");
  const [expandedCharacters, setExpandedCharacters] = useState(false);
  const [expandedCredits, setExpandedCredits] = useState(false);
  const [nextReleaseDate, setNextReleaseDate] = useState("");
  // D57a: the date field is not in the overflow menu any more. It opens under the
  // line it sets, from the popover primitive D57 built.
  const [nextReleaseOpen, setNextReleaseOpen] = useState(false);
  // D58: the mark is drawn on the press and taken back if the write fails, and the
  // card or row that failed takes the rose border for one `slow` beat.
  const reads = useOptimisticReads();
  const { failed, flash } = useFailureFlash<number>();
  // D96: a job that stops early keeps the rose frame on its own row for one `slow`
  // beat, the same apology D58 gives a failed write — the menu item that started it
  // has closed by then and cannot hold a border.
  const { failed: failedJobs, flash: flashJob } = useFailureFlash<"refresh" | "deep-fetch">();
  const [nextReleaseBusy, setNextReleaseBusy] = useState(false);
  const { toast, show } = useToast();
  // D121: "Match to GCD" runs the matcher on this volume, now. The route is local
  // only, so this is a one-click, no-budget operation — the busy flag is there for
  // the editions re-projection, which is a real write. `matching`, not `pairing`:
  // that name already belongs to the page's recorded pairing verdict below.
  const [matching, setMatching] = useState(false);
  // D127: the candidates the matcher could not choose between, once the button has been
  // pressed. `null` is "no picker open". D209: an empty list IS stored — a verdict with
  // no candidates opens the modal too, because the by-id row below it is then the only
  // action the page can offer.
  const [pairChoices, setPairChoices] = useState<VolumePairingChoice[] | null>(null);
  // D209: the "pair by GCD series id" input's text, parsed on submit; empty, non-integer
  // or non-positive keeps the submit button disabled.
  const [pairById, setPairById] = useState("");
  // The row whose Pair button is in flight, by GCD series id, so the list can say which
  // one is going rather than dimming together.
  const [picking, setPicking] = useState<number | null>(null);
  const pickerClose = useRef<HTMLButtonElement>(null);

  async function load(): Promise<VolumePageData> {
    const payload = await fetchVolumePage(cvVolumeId);
    setPage(payload);
    setError(null);
    return payload;
  }

  useEffect(() => {
    let live = true;
    setPage(null);
    setError(null);
    setFilter("all");
    setMode("cards");
    fetchVolumePage(cvVolumeId)
      .then((payload) => {
        if (live) setPage(payload);
      })
      .catch((reason: unknown) => {
        if (live) setError(errorMessage(reason));
      });
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cvVolumeId]);

  async function refresh(): Promise<void> {
    try {
      await load();
    } catch (reason) {
      setError(errorMessage(reason));
    }
  }

  const header = page?.header ?? null;

  // D44: the two hints in the menu, read from the payload rather than guessed. "Details
  // on file" is the route's own finished state — enriched *and* carrying copy — and
  // "all issues fetched" is the deep fetch's empty queue stated up front, counted from
  // stored detail pages rather than issue rows.
  const cvState = page?.cv_state ?? null;
  // D82: what the runtime matcher made of this volume. Null is "no fetch has decided
  // one"; a verdict with candidates is what lets the page name the series it could
  // not pick instead of drawing an empty block.
  const pairing = page?.pairing ?? null;
  const detailsOnFile = Boolean(
    cvState?.enriched && (cvState.has_deck || cvState.has_description),
  );
  // D118: the page draws the whole run, so the numbers the two fetch controls argue
  // from come from that run and not from the catalogue's separate total. `run` is the
  // list's length (the header's denominator too), `onFile` the pages stored, and
  // `plan` the only rows a pass can act on — listed, unstored, and held by ComicVine.
  const run = page?.issues ?? [];
  const totals = runTotals(run);
  // D88: the deep fetch's queue — what a plain click would have planned. The picker
  // draws every row of the run and ticks this list.
  const unfetched = fetchQueue(run);

  // D58: the read a control draws is the guess while a write is in flight, then the
  // payload's own value again — one place to ask, so a card, a row and a pill in the
  // same volume cannot disagree about the same issue.
  const shownIssues = useMemo(
    () =>
      (page?.issues ?? []).map((issue) => ({
        ...issue,
        read: reads.shown(issue.canonical_issue_id, issue.read),
      })),
    [page?.issues, reads],
  );
  const wholeIssues = shownIssues;
  // Only an issue with a canonical id has a detail page to open.
  const nextIssue = useMemo(
    () => inReadingOrder(wholeIssues).find((issue) => !issue.read && issue.canonical_issue_id !== null),
    [wholeIssues],
  );
  const nextId = nextIssue?.canonical_issue_id;

  const counts = useMemo(() => issueCounts(wholeIssues), [wholeIssues]);
  const shown = useMemo(
    () => filterIssues(wholeIssues, filter),
    [wholeIssues, filter],
  );

  const scrollerIssues: ScrollerIssue[] = useMemo(
    () =>
      shown.map((issue) => ({
        number: issue.number,
        title: issue.title,
        read: issue.read,
        cover: issue.cover_url,
        failed:
          issue.canonical_issue_id !== null && failed.has(issue.canonical_issue_id),
        busy: issue.canonical_issue_id !== null && busy === issue.canonical_issue_id,
      })),
    [shown, failed, busy],
  );

  // The scroller hands back the very object it was given, so identity is the
  // lookup: two issues can share a number across ranges, but never a card.
  const issueFor = useMemo(() => {
    const map = new Map<ScrollerIssue, VolumePageIssue>();
    shown.forEach((issue, index) => map.set(scrollerIssues[index], issue));
    return map;
  }, [shown, scrollerIssues]);

  const groups = useMemo(
    () => creditGroups(page?.creators ?? []),
    [page?.creators],
  );

  async function toggleRead(issue: VolumePageIssue, read: boolean) {
    const id = issue.canonical_issue_id;
    if (id === null) return;
    setBusy(id);
    try {
      await reads.write(id, read, async () => {
        if (read) await markIssueRead(id);
        else await unmarkIssueRead(id);
        await refresh();
      });
    } catch (reason) {
      flash(id);
      show("error", errorMessage(reason));
    } finally {
      setBusy(null);
    }
  }

  async function toggleReading() {
    if (!header?.series_id) return;
    setBusy(-1);
    try {
      await setSeriesReading(header.series_id, !header.reading);
      await refresh();
      show("success", header.reading ? "No longer reading" : "Reading");
    } catch (reason) {
      show("error", errorMessage(reason));
    } finally {
      setBusy(null);
    }
  }

  async function toggleHidden() {
    if (!header?.series_id) return;
    setBusy(-1);
    try {
      await setSeriesHidden(header.series_id, !header.hidden);
      await refresh();
      show("success", header.hidden ? "Back in the Library" : "Removed from the Library");
    } catch (reason) {
      show("error", errorMessage(reason));
    } finally {
      setBusy(null);
    }
  }

  /**
   * D218: ignore the whole ComicVine volume, or stop ignoring it.
   *
   * A second flag, deliberately: D4b's hide takes a volume off the Library and keys on
   * the series, and the volume this exists for has issues with no series at all — the
   * owner's four "52" paperbacks, which ComicVine filed under a collected volume that
   * holds no singular issues. This one drops them from Pending and the catalogue too,
   * and it is offered on every volume page, series or not.
   */
  async function toggleIgnored() {
    if (!header) return;
    setBusy(-1);
    try {
      await setVolumeIgnored(header.cv_volume_id, !header.cv_volume_hidden);
      await refresh();
      show(
        "success",
        header.cv_volume_hidden ? "Back on the lists" : "Ignored this volume",
      );
    } catch (reason) {
      show("error", errorMessage(reason));
    } finally {
      setBusy(null);
    }
  }

  /**
   * D113: write the owner's ongoing flag, or hand the answer back.
   *
   * The menu writes the opposite of what the page shows, so one click always changes
   * the state it is looking at. The reply is the server's effective flag and is
   * discarded: the page re-reads its payload, which is the same value the badge reads.
   */
  async function toggleOngoing() {
    if (!header?.series_id) return;
    setBusy(-1);
    const wanted = header.ongoing !== true;
    try {
      await setSeriesOngoing(header.series_id, wanted);
      await refresh();
      show("success", wanted ? "Marked as ongoing" : "Marked as finished");
    } catch (reason) {
      show("error", errorMessage(reason));
    } finally {
      setBusy(null);
    }
  }

  async function clearOngoing() {
    if (!header?.series_id) return;
    setBusy(-1);
    try {
      await setSeriesOngoing(header.series_id, null);
      await refresh();
      show("success", "Ongoing is the catalogue's answer again");
    } catch (reason) {
      show("error", errorMessage(reason));
    } finally {
      setBusy(null);
    }
  }

  async function toggleFavourite() {
    if (!header?.series_id) return;
    setBusy(-1);
    try {
      await setSeriesFavourite(header.series_id, !header.favourite);
      await refresh();
      show("success", header.favourite ? "Removed from favourites" : "Added to favourites");
    } catch (reason) {
      show("error", errorMessage(reason));
    } finally {
      setBusy(null);
    }
  }

  /** D15: keep what the page shows for another four weeks. */
  async function advanceNextRelease() {
    if (!header?.series_id) return;
    setNextReleaseBusy(true);
    try {
      const state = await advanceSeriesNextRelease(header.series_id);
      await refresh();
      show(
        "success",
        state.date
          ? `Next release ${shortDate(state.date)}`
          : "No dated issue to count from",
      );
    } catch (reason) {
      show("error", errorMessage(reason));
    } finally {
      setNextReleaseBusy(false);
    }
  }

  /** D15: the owner's date, or `null` to hand the estimate its say back. */
  async function saveNextRelease(date: string | null) {
    if (!header?.series_id) return;
    setNextReleaseBusy(true);
    try {
      const state = await setSeriesNextRelease(header.series_id, date || null);
      await refresh();
      setNextReleaseDate(state.date ?? "");
      setNextReleaseOpen(false);
      show("success", date ? "Next release set" : "Back to the estimate");
    } catch (reason) {
      show("error", errorMessage(reason));
    } finally {
      setNextReleaseBusy(false);
    }
  }

  async function saveTags(tags: string[]) {
    if (!header?.series_id) return;
    setTagBusy(true);
    try {
      await setSeriesTags(header.series_id, tags);
      await refresh();
    } catch (reason) {
      show("error", errorMessage(reason));
    } finally {
      setTagBusy(false);
    }
  }

  async function markAllRead(readAt: string) {
    setMarking(true);
    try {
      const result = await markVolumeReadAll(cvVolumeId, readAt);
      await refresh();
      show(
        "success",
        result.marked === 0
          ? "Every issue here was already read"
          : `Marked ${pluralise(result.marked, "issue")} read`,
      );
    } catch (reason) {
      show("error", errorMessage(reason));
    } finally {
      setMarking(false);
    }
  }

  function toggleSelected(canonicalIssueId: number) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(canonicalIssueId)) next.delete(canonicalIssueId);
      else next.add(canonicalIssueId);
      return next;
    });
  }

  /** D208: the header checkbox — every selectable row on the page, or none of them. */
  function togglePage(canonicalIssueIds: number[]) {
    setSelected((prev) => {
      const next = new Set(prev);
      const all = canonicalIssueIds.length > 0 && canonicalIssueIds.every((id) => next.has(id));
      for (const id of canonicalIssueIds) {
        if (all) next.delete(id);
        else next.add(id);
      }
      return next;
    });
  }

  /**
   * D208: mark the selected rows read on the bar's one date — the same refetch
   * discipline as mark-all, then the toast names the server's count and the
   * selection clears, so the bar goes away with the marks it caused.
   */
  async function markSelectedRead(readAt: string) {
    if (selected.size === 0) return;
    setBulkBusy(true);
    try {
      const result = await markVolumeRead(cvVolumeId, [...selected], readAt);
      await refresh();
      show(
        "success",
        result.marked === 0
          ? "Every selected issue was already read"
          : `Marked ${pluralise(result.marked, "issue")} read`,
      );
      setSelected(new Set());
    } catch (reason) {
      show("error", errorMessage(reason));
    } finally {
      setBulkBusy(false);
    }
  }

  /**
   * D196: the same refetch discipline as mark-all, so the header's "N of M read", the
   * bar and the button in the action row all move together — the button itself is
   * decided by those numbers, so a stale header would leave "Mark all unread" sitting
   * on a volume with nothing read.
   */
  async function unmarkAllRead() {
    setMarking(true);
    try {
      const result = await unmarkVolumeReadAll(cvVolumeId);
      await refresh();
      show(
        "success",
        result.unmarked === 0
          ? "Nothing here was read"
          : `Unmarked ${pluralise(result.unmarked, "issue")}`,
      );
    } catch (reason) {
      show("error", errorMessage(reason));
    } finally {
      setMarking(false);
    }
  }

  /**
   * D121: the owner's "give me a button to match it".
   *
   * The chip beside the title says the volume is CV only; this runs the same matcher
   * the fetch hook runs (plus the edition re-projection) and refetches the page, so
   * the chip goes away because the payload says the volume is paired — not because
   * the page decided to hide it.
   */
  async function matchToGcd() {
    setMatching(true);
    try {
      const result = await pairVolume(cvVolumeId);
      if (result.already_paired) {
        show("success", "Already paired");
      } else if (result.volume_paired) {
        show(
          "success",
          `Matched to GCD; ${pluralise(result.issues_crosswalked, "issue")} crosswalked`,
        );
      } else {
        // D127: an unpaired verdict with candidates is not a dead end any more. The
        // fetch recorded what it weighed; the page asks instead of the owner having to
        // open a terminal. D209: a verdict with ZERO candidates opens the modal too —
        // the by-id row is the only action there, and "every computed candidate was
        // wrong" is exactly the case it exists for.
        const choices = await fetchVolumePairing(cvVolumeId);
        setPairChoices(choices.candidates);
        setPairById("");
      }
      await refresh();
    } catch (reason: unknown) {
      show("error", errorMessage(reason));
    } finally {
      setMatching(false);
    }
  }

  /**
   * D127: "Pair" on one candidate row — the decision the driver used to make by hand.
   *
   * The route writes the pick through the reviewed-apply code (crosswalk row, issue
   * rows, canonical projection, editions) and the page reloads, so the CV-only chip
   * goes away because the payload says the volume is paired.
   */
  async function pairWith(gcdSeriesId: number, name: string) {
    setPicking(gcdSeriesId);
    try {
      const result = await pairVolume(cvVolumeId, gcdSeriesId);
      if (result.volume_paired) {
        setPairChoices(null);
        show(
          "success",
          `Paired with ${name}; ${pluralise(result.issues_crosswalked, "issue")} crosswalked`,
        );
      } else {
        show("error", "That series could not be paired");
      }
      await refresh();
    } catch (reason: unknown) {
      show("error", errorMessage(reason));
    } finally {
      setPicking(null);
    }
  }

  async function refreshFromComicVine() {
    setFetching(true);
    setRefreshJob(null);
    try {
      const plan = await fetchVolumeIssues(cvVolumeId);
      if (!plan.queued) {
        show("error", plan.reason ?? "Issues could not be fetched now");
        return;
      }
      show("success", `Fetching ${pluralise(plan.planned_calls, "page")} of issues…`);
      // D96: the POST returned the plan; the pass is the server's, so the row under
      // the action bar follows its counters and says when it stopped early.
      const job = await watchFetch(setRefreshJob);
      if (job && job.state === "failed") {
        flashJob("refresh");
        show("error", job.reason ?? "The refresh stopped early");
      } else {
        // D144: the pass pairs the volume on its way out, so the refresh's own answer
        // carries the verdict. One line either way — "paired to GCD series 105112" or
        // "still CV-only: <verdict> — <reason>" — because the chip flipping silently
        // is the same gap in reporting, from the other page.
        const outcome = plan.pairing ?? job?.pairing ?? null;
        if (outcome) show("success", pairingLine(outcome));
      }
      // D166: the pass stored issues, so the Library's cached bodies are older than the
      // run they count. The volume's own bodies go too — the run, its counts and the
      // pairing chip all moved — and the next visit of either page asks again.
      forgetVolume(cvVolumeId);
      forgetLibrary();
      await refresh();
    } catch (reason) {
      show("error", errorMessage(reason));
      flashJob("refresh");
    } finally {
      setFetching(false);
      setRefreshJob(null);
    }
  }

  /**
   * D18: one catalogue call for this volume.
   *
   * The same request the batch `--enrich` makes fifty at a time, so a volume whose
   * cover and deck were never fetched can be filled in without waiting for the
   * whole catalogue's turn.
   */
  async function enrichDetails() {
    setEnriching(true);
    try {
      const plan = await enrichVolume(cvVolumeId);
      if (plan.queued) show("success", "Volume details fetched");
      else show("error", plan.reason ?? "Details could not be fetched now");
      await refresh();
    } catch (reason) {
      show("error", errorMessage(reason));
    } finally {
      setEnriching(false);
    }
  }

  /**
   * D88: open the picker on the issues a fetch would actually do something for.
   *
   * The pass used to be one click for the whole volume. The owner asked for a range
   * instead, because a 400-issue run read as a ten-issue trade is 390 wasted calls —
   * so the picker opens ticked on exactly what the plain click would have planned,
   * and unticking is the narrowing.
   */
  function openPicker() {
    setPicked(new Set(unfetched.map((issue) => issue.cv_issue_id)));
    setRangeFrom("");
    setRangeTo("");
    setPickerOpen(true);
  }

  function togglePicked(cvIssueId: number) {
    setPicked((previous) => {
      const next = new Set(previous);
      if (next.has(cvIssueId)) next.delete(cvIssueId);
      else next.add(cvIssueId);
      return next;
    });
  }

  /** D88: a "#1 to #3" band replaces nothing — it adds the band to the ticks. */
  function pickRange() {
    const chosen = rangePicked(unfetched, rangeFrom, rangeTo);
    setPicked((previous) => new Set([...previous, ...chosen]));
  }

  /** D14: ask for the volume's issue pages — characters and copy, one call each.
   *
   * D88: `issueIds` is the picker's selection; the plain click passes nothing, which
   * the route reads as "everything still missing", exactly as it did before.
   */
  async function deepFetchDetails(issueIds?: number[]) {
    setDeepFetching(true);
    setDeepJob(null);
    try {
      const plan = await deepFetchVolume(cvVolumeId, issueIds);
      if (!plan.queued) {
        show("error", plan.reason ?? "Details could not be fetched now");
        return;
      }
      // D43: the POST answered with the plan; the pass is the server's to run, and
      // this line is its counter.
      const job = await watchFetch(setDeepJob);
      if (job && job.state === "failed") {
        flashJob("deep-fetch");
        show("error", job.reason ?? "The fetch stopped early");
      } else {
        show(
          "success",
          `Fetched details for ${pluralise(job?.fetched ?? 0, "issue")}`,
        );
      }
      // What arrived is stored, so the page can show it before the rest of the
      // volume is fetched; clicking again plans only what is left.
      setPickerOpen(false);
      // D166: every deep fetch can grow the run it stores (D87 gives the CV-only issues
      // their canonical rows), so the Library's counts are stale for the same reason.
      forgetVolume(cvVolumeId);
      forgetLibrary();
      await refresh();
    } catch (reason) {
      show("error", errorMessage(reason));
    } finally {
      setDeepFetching(false);
      setDeepJob(null);
    }
  }

  async function requestExport() {    setExporting(true);
    try {
      setExported(await fetchVolumeExport(cvVolumeId));
    } catch (reason) {
      show("error", errorMessage(reason));
    } finally {
      setExporting(false);
    }
  }

  async function copyExport() {
    const text = exported?.yaml ?? "";
    try {
      if (!navigator.clipboard?.writeText) throw new Error("no clipboard");
      await navigator.clipboard.writeText(text);
      show("success", "YAML copied");
    } catch {
      show("error", "Clipboard unavailable — select the text instead");
    }
  }

  async function toggleEdition(edition: VolumePageEdition) {
    setBusy(edition.edition_id);
    try {
      await setEditionOwned(edition.edition_id, !edition.owned);
      await refresh();
      show("success", edition.owned ? "No longer owned" : "Marked as owned");
    } catch (reason) {
      show("error", errorMessage(reason));
    } finally {
      setBusy(null);
    }
  }

  const characters = page?.characters ?? [];
  // D15: only a run that is still going gets a date; `null` ongoing is unknown.
  const nextRelease = header ? nextReleaseLine(header) : null;
  const characterList = expandedCharacters ? characters : characters.slice(0, CHIP_CAP);
  // D114: a chip and a credit line are links when the index names that name with one
  // canonical id — D95's rule, applied here as it is on the issue page.
  const characterPages = characterIds(characters);
  // Pattern 8 counts people, not lines: "Show all 54" is how many names the
  // twelve-per-group cap is hiding.
  const creditsLabel = showAllLabel(page?.creator_total ?? 0, expandedCredits);
  const wide = useMediaQuery(WIDE_QUERY);

  /**
   * D163: DESIGN.md's credits rule, applied as written.
   *
   * The twelve-name cap belongs to the **section** at every width — D-M1 item 14 states it
   * with no width qualifier, and a volume with five credit groups was printing sixty
   * names under a button that claimed to hide twelve. Below `md` a group also shows at
   * most four rows, because four is what a phone's column holds, and one "Show all N"
   * closes the section either way.
   *
   * A role is printed beside a name only when it differs from the group's heading —
   * "Writer" under "Writer" is the noise pattern 7 names, and the issue count that
   * follows the role is a fact of its own, so it survives the trim.
   */
  const cappedCredits = useMemo(() => {
    let budget = expandedCredits ? Number.POSITIVE_INFINITY : CHIP_CAP;
    return groups.map((group) => {
      // Section-wide at every width; four rows a group is the phone's extra.
      const limit = wide ? budget : Math.min(budget, CREDITS_PER_GROUP);
      const people = group.people.slice(0, Math.max(0, limit));
      budget = Math.max(0, budget - people.length);
      return {
        role: group.role,
        people: people.map((person) => {
          const heading = group.role.trim().toLowerCase();
          const held = person.roles
            .split(",")
            .map((role) => role.trim())
            .filter((role) => role.length > 0 && role.toLowerCase() !== heading)
            .join(", ");
          const roles = [held, person.issueCount > 1 ? pluralise(person.issueCount, "issue") : ""]
            .filter((part) => part.length > 0)
            .join(" · ");
          // D114: `canonicalId` is present only for a name the index holds once, so an
          // ambiguous or unknown name prints as plain text.
          return {
            name: person.name,
            ...(roles.length === 0 ? {} : { roles }),
            ...(person.canonicalId === undefined
              ? {}
              : {
                  link: {
                    href: creatorHref(person.canonicalId),
                    ...(onOpenCreator
                      ? { onOpen: () => onOpenCreator(person.canonicalId as number) }
                      : {}),
                  },
                }),
          };
        }),
      };
    });
  }, [groups, expandedCredits, wide, onOpenCreator]);

  // D209: the by-id row's validity — empty, non-integer or non-positive keeps the
  // submit disabled, so only a real GCD series id can be POSTed.
  const pairByIdText = pairById.trim();
  const pairByIdValue = Number(pairByIdText);
  const pairByIdValid =
    pairByIdText !== "" && Number.isInteger(pairByIdValue) && pairByIdValue > 0;

  return (
    <section
      data-view-panel="volume"
      data-volume-panel={cvVolumeId}
      data-fetched={page ? (wholeIssues.length > 0 ? "true" : "false") : undefined}
      // D103: this page's colour, from the column the server fills out of the cover.
      // Set once, on the root, and read only inside it — a page with no tint (or no
      // cover) wears the app's accent, so it looks exactly as it did before.
      className="entity-page"
      style={{ "--tint": entityTint(page?.header.tint ?? null) } as CSSProperties}
    >
      <div className="mb-3">
        <a
          href={backHref}
          data-volume-back="true"
          onClick={(event) => plainClick(event, onBack)}
          className={backLink}
        >
          <span className="inline-flex items-center gap-1.5">
            <IoArrowBackOutline className="h-3.5 w-3.5" />
            Back
          </span>
        </a>
      </div>

      {error ? (
        <p role="alert" className="mb-4 text-sm text-rose-400">
          {error}
        </p>
      ) : null}

      {!page && !error ? <p className="text-sm text-muted">Loading…</p> : null}

      {page && header ? (
        <>
          <EntityHeader
            kind="Volume"
            title={header.name}
            // D113: the whole name, always. A volume's title is the one thing on this
            // page a reader must never read through a hover.
            titleClamp={false}
            // D63: the cover a Library card crosses to.
            morphTo={volumeHref(cvVolumeId)}
            cover={header.cover_url}
            coverAction={
              header.series_id === null ? undefined : (
                <CoverStar
                  favourite={header.favourite}
                  busy={busy === -1}
                  onToggle={() => void toggleFavourite()}
                />
              )
            }
            badge={
              // Shelf membership and the run's state, side by side: an unlinked
              // volume prints only the first, because nothing states the second.
              <span
                data-header-badges
                data-ongoing={ongoingState(header.ongoing)}
                className="flex flex-wrap items-center gap-x-3 gap-y-1"
              >
                {header.on_shelf ? <OnShelfBadge hidden={header.hidden} /> : null}
                <OngoingBadge current={header.ongoing} />
                {/* D121: no live crosswalk row is what "CV only" means. Muted, never
                    tinted: D103's rule is that no text takes its colour from --tint. */}
                {header.paired === false ? (
                  <span data-cv-only="true" className={`${stateBadge} text-muted`}>
                    CV only
                  </span>
                ) : null}
              </span>
            }
            // D103: the owner asked for the run's progress as a bar directly under the
            // badge row, as wide as the title block, filled with the page's colour. The
            // numbers are the same ones the read line below prints.
            readProgress={{ read: header.read_total, total: header.issue_total }}
            lightboxName={header.name}
            meta={
              <>
                <span data-read-line title={readLine(header)} className="block">
                  {compactMetaLine(header)}
                </span>
                {compactReadLine(header) && (
                  <span className="block text-xs text-dim">{compactReadLine(header)}</span>
                )}
                <span className="block">
                  {nextRelease ? (
                    <span data-next-release={header.next_release.source}>
                      {nextRelease}
                      <button
                        type="button"
                        data-next-release-advance
                        disabled={nextReleaseBusy}
                        onClick={() => void advanceNextRelease()}
                        // Pattern 8's affordance, not a third bordered button: the
                        // action row keeps its two and the overflow menu.
                        className="ml-2 px-1 text-sm text-muted transition-colors hover:text-accent disabled:opacity-40"
                      >
                        Advance
                      </button>
                    </span>
                  ) : null}
                  {showsNextRelease(header) ? (
                    // D57a: pattern 9 holds actions, so the date moved here, beside the
                    // line it writes, in D57's popover. Set writes the owner's date,
                    // Clear hands the estimate its say back. D113: only for a run that
                    // is still going — on a finished volume the control wrote a date
                    // nothing would print.
                    <span className="relative block">
                      <button
                        type="button"
                        data-next-release-open
                        aria-haspopup="dialog"
                        aria-expanded={nextReleaseOpen}
                        onClick={() => setNextReleaseOpen((value) => !value)}
                        className="px-1 text-sm text-muted transition-colors hover:text-accent"
                      >
                        Set date
                      </button>
                      <Popover align="left" open={nextReleaseOpen} label="Next release date">
                        <div data-next-release-form className="px-2 pb-1 pt-1">
                          <label
                            className={`${labelClass} block`}
                            htmlFor="next-release-date"
                          >
                            Next release
                          </label>
                          <input
                            id="next-release-date"
                            type="date"
                            value={nextReleaseDate}
                            onChange={(event) => setNextReleaseDate(event.target.value)}
                            className={`${inputClass} mt-1 w-full`}
                          />
                          <div className="mt-2 flex items-center justify-end gap-2">
                            <button
                              type="button"
                              data-next-release-clear
                              disabled={nextReleaseBusy}
                              onClick={() => void saveNextRelease(null)}
                              className={buttonSecondary}
                            >
                              Clear
                            </button>
                            <button
                              type="button"
                              data-next-release-set
                              disabled={!nextReleaseDate || nextReleaseBusy}
                              onClick={() => void saveNextRelease(nextReleaseDate)}
                              className={buttonSecondary}
                            >
                              Set
                            </button>
                          </div>
                        </div>
                      </Popover>
                    </span>
                  ) : null}
                </span>
              </>
            }
            // D44: the volunteer description, in the Prose line role, with the
            // owner's pencil beside it. The deck is folded into `prose` server-side,
            // so a volume with no catalogue copy still prints its one-liner.
            prose={header.prose ?? undefined}
            proseAction={
              <DescriptionEditor
                id={header.series_id}
                label={header.name}
                onSaved={() => void refresh()}
              />
            }
            coverCorner={
              // D18: the cover's own editor, opposite the star.
              <CoverEditor
                id={header.series_id}
                label={header.name}
                onSaved={() => void refresh()}
              />
            }
            actions={
              <>
                {nextIssue && nextId != null && onOpenIssue && (
                  <a
                    href={issueHref(nextId)}
                    data-next-issue={nextId}
                    onClick={(event) => plainClick(event, () => onOpenIssue(nextId))}
                    className={`${buttonPrimary} inline-flex min-h-10 items-center gap-1.5`}
                  >
                    <IoPlayOutline aria-hidden="true" className="size-4" />
                    {header.read_total ? "Continue" : "Start"} #{displayNumber(nextIssue.number)}
                  </a>
                )}
                {header.series_id === null ? null : (
                  <>
                    <button
                      type="button"
                      data-reading-toggle
                      aria-pressed={header.reading}
                      aria-busy={busy === -1 || undefined}
                      // D113: an icon button, with the word kept as the accessible
                      // name and the tooltip. "Reading" and "Mark all read" were the
                      // two longest things in the action row and both pushed the ⋯
                      // off its line on a phone.
                      aria-label="Reading"
                      title="Reading"
                      onClick={() => void toggleReading()}
                      // D20: the flag is the only Reading control, so "on" has to
                      // read as pressed at a glance and not as a tinted outline.
                      // D170: the icon button's own pressed form, centred on the same
                      // square at both widths.
                      className={header.reading ? buttonIconPressed : buttonIcon}
                    >
                      <IoBookOutline className="h-4 w-4" />
                    </button>
                    {/* D196: one seat, two jobs. A volume with nothing left to
                        mark offers the way back; every other volume offers the way
                        in. Decided by the header's own numbers, never by local state. */}
                    {header.read_total === header.issue_total ? (
                      <UnmarkAllRead
                        busy={marking}
                        onUnmark={() => void unmarkAllRead()}
                      />
                    ) : (
                      <MarkAllRead
                        busy={marking}
                        onMark={(readAt) => void markAllRead(readAt)}
                      />
                    )}
                  </>
                )}
                {/* The menu is always here: a catalogue volume has no shelf marks to
                    write, but refreshing and exporting are exactly what it needs. */}
                <ActionsMenu compact label="Volume actions"
                  items={[
                    {
                      group: "Update",
                      icon: IoRefreshOutline,
                      // D118: the item says what the populations are before it is
                      // clicked — the record, and the issue pages. D120: the click
                      // re-pulls the issue list every time (it used to refuse with
                      // "volume already fetched" after the first pull), so the label
                      // names the half it refreshes; "Fetch volume details" below is
                      // the catalogue record, which is the half that does not drift.
                      label: fetching ? "Refreshing…" : "Refresh issue list from ComicVine",
                      hint: cvState?.refresh_hint,
                      disabled: fetching,
                      onSelect: () => void refreshFromComicVine(),
                    },
                    ...(header.paired === false
                      ? [
                          {
                            // D121: the matcher, on demand. It writes a crosswalk
                            // row, so it is offered only while there is one to write.
                            group: "Update",
                            icon: IoGitCompareOutline,
                            label: matching ? "Matching…" : "Match to GCD",
                            hint: "runs the matcher, no ComicVine call",
                            disabled: matching,
                            onSelect: () => void matchToGcd(),
                          },
                        ]
                      : []),
                    {
                      // D18: one call, for the volume whose cover and deck the
                      // catalogue has never been asked about. D44: the menu says
                      // whether that call would do anything, before it is clicked —
                      // the route refuses a no-op with `queued: false`, and a button
                      // that can only be refused is a button that should be disabled.
                      group: "Update",
                      icon: IoCloudDownloadOutline,
                      label: enriching ? "Fetching details…" : "Fetch volume details",
                      hint: detailsOnFile ? "details on file" : "no details on file",
                      disabled: enriching || detailsOnFile,
                      onSelect: () => void enrichDetails(),
                    },
                    {
                      // D88: the click opens the picker instead of spending the
                      // whole queue. The label is the one it always had — the item
                      // is still "Deep fetch" — and the hint still says what a fetch
                      // would find, so the menu states the job before it is chosen.
                      group: "Update",
                      icon: IoLayersOutline,
                      label: deepFetching ? "Deep fetching…" : "Deep fetch",
                      hint: deepFetchHint(totals),
                      disabled: deepFetching || fetching || totals.plan === 0,
                      onSelect: openPicker,
                    },
                    {
                      group: "Export",
                      icon: IoDownloadOutline,
                      label: exporting ? "Reading YAML…" : "Export YAML",
                      disabled: exporting,
                      onSelect: () => void requestExport(),
                    },
                    ...(header.series_id === null
                      ? []
                      : [
                          {
                            // D113: the owner's own on/off. The label states the
                            // outcome — a running volume offers "Mark as finished" —
                            // and a clear item appears only when he has overridden
                            // the catalogue, so the way back is never hidden.
                            group: "Library",
                            icon: IoBookmarkOutline,
                            label: ongoingToggleLabel(header),
                            hint:
                              header.ongoing_override === null
                                ? "as the catalogue says"
                                : "your call",
                            disabled: busy === -1,
                            onSelect: () => void toggleOngoing(),
                          },
                          ...(header.ongoing_override === null
                            ? []
                            : [
                                {
                                  group: "Library",
                                  icon: IoBookmarkOutline,
                                  label: "Clear ongoing override",
                                  disabled: busy === -1,
                                  onSelect: () => void clearOngoing(),
                                },
                              ]),
                          {
                            group: "Library",
                            icon: IoEyeOffOutline,
                            label: hideLabel(header.hidden),
                            disabled: busy === -1,
                            onSelect: () => void toggleHidden(),
                          },
                        ]),
                    {
                      // D218: the volume-level ignore, on every volume — a wrong pull
                      // has no series to hang D4b's hide on, which is exactly the case
                      // this exists for. The label states the outcome, so the way back
                      // is always offered.
                      group: "Library",
                      icon: IoBanOutline,
                      label: ignoreLabel(header.cv_volume_hidden === true),
                      disabled: busy === -1,
                      onSelect: () => void toggleIgnored(),
                    },
                  ]}
                />
              </>
            }
          />

          <FetchProgress job={deepJob} />
          <VolumeJob job={deepJob} scope="deep-fetch" failed={failedJobs.has("deep-fetch")} />
          <VolumeJob job={refreshJob} scope="refresh" failed={failedJobs.has("refresh")} />

          {/* D88: the deep fetch's issue picker. It is a panel under the action row
              rather than a longer menu, because a checklist is a control and pattern
              9 keeps the menu for commands (the export panel below is the same
              shape). The ticks open on everything a plain click would have planned;
              unticking, or a "#1 to #3" band, is the narrowing the owner asked for. */}
          {pickerOpen ? (
            <section
              data-deep-picker
              className="mb-6 rounded-xl border border-line bg-surface p-4"
            >
              <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
                <h2 className={labelClass}>Issues to fetch</h2>
                <span data-pick-count className={monoMuted}>
                  {picked.size} of {thousands(unfetched.length)} chosen
                </span>
              </div>
              <div className="mb-3 flex flex-wrap items-center gap-2">
                <label className={`${labelClass}`} htmlFor="deep-range-from">
                  From
                </label>
                <input
                  id="deep-range-from"
                  type="text"
                  inputMode="decimal"
                  data-deep-range-from
                  value={rangeFrom}
                  onChange={(event) => setRangeFrom(event.target.value)}
                  placeholder="#"
                  className={`${inputClass} w-16 font-mono text-xs tabular-nums`}
                />
                <label className={`${labelClass}`} htmlFor="deep-range-to">
                  to
                </label>
                <input
                  id="deep-range-to"
                  type="text"
                  inputMode="decimal"
                  data-deep-range-to
                  value={rangeTo}
                  onChange={(event) => setRangeTo(event.target.value)}
                  placeholder="#"
                  className={`${inputClass} w-16 font-mono text-xs tabular-nums`}
                />
                <button
                  type="button"
                  data-deep-range-pick
                  disabled={!rangeFrom.trim() || !rangeTo.trim()}
                  onClick={pickRange}
                  className={buttonSecondary}
                >
                  Select range
                </button>
                <button
                  type="button"
                  data-deep-pick-all
                  onClick={openPicker}
                  className="px-1 text-sm text-muted transition-colors hover:text-accent"
                >
                  All unfetched
                </button>
                <button
                  type="button"
                  data-deep-pick-none
                  onClick={() => setPicked(new Set())}
                  className="px-1 text-sm text-muted transition-colors hover:text-accent"
                >
                  Clear
                </button>
              </div>
              {/* D118: every row of the run, not only the queue. A row whose page is
                  on file reads as already done, and a row ComicVine has no issue for is
                  listed and unticked — it is part of the run, and there is nothing to
                  ask for by id. */}
              <ul className="max-h-64 list-none overflow-y-auto border-t border-line/60 p-0">
                {wholeIssues.map((issue) => {
                  const pickable =
                    Boolean(issue.fetchable) &&
                    !issue.page_stored &&
                    issue.cv_issue_id != null;
                  return (
                    <li
                      key={issueKey(issue)}
                      data-deep-row={issueKey(issue)}
                      className="flex items-center gap-2.5 border-b border-line/60 py-1.5"
                    >
                      <input
                        type="checkbox"
                        data-deep-pick={pickable ? issue.cv_issue_id : undefined}
                        aria-label={`Fetch issue #${issue.number}`}
                        checked={
                          pickable
                            ? picked.has(issue.cv_issue_id as number)
                            : Boolean(issue.page_stored)
                        }
                        disabled={!pickable}
                        onChange={() => {
                          if (issue.cv_issue_id != null) togglePicked(issue.cv_issue_id);
                        }}
                        className="h-4 w-4 shrink-0 accent-accent disabled:opacity-40"
                      />
                      {/* Numbers are mono and countable; the title is prose and the
                          date is a count, so each takes the role it belongs to. */}
                      <span className={`w-14 shrink-0 ${mono}`}>
                        #{displayNumber(issue.number)}
                      </span>
                      <span
                        className="min-w-0 flex-1 truncate text-sm text-body"
                        title={issue.title ?? undefined}
                      >
                        {issue.title || "Untitled"}
                      </span>
                      <span className={`shrink-0 ${monoMuted}`}>
                        {issue.page_stored
                          ? "on file"
                          : issue.fetchable
                            ? shortDate(issue.store_date)
                            : "no ComicVine issue"}
                      </span>
                    </li>
                  );
                })}
              </ul>
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  data-deep-fetch-picked
                  disabled={deepFetching || picked.size === 0}
                  onClick={() => void deepFetchDetails([...picked])}
                  className={buttonSecondary}
                >
                  {deepFetching
                    ? "Deep fetching…"
                    : `Fetch ${pluralise(picked.size, "issue")}`}
                </button>
                <button
                  type="button"
                  data-deep-picker-close
                  onClick={() => setPickerOpen(false)}
                  className="px-1 text-sm text-muted transition-colors hover:text-body"
                >
                  Cancel
                </button>
              </div>
            </section>
          ) : null}

          {pairing && !pairing.paired && pairing.candidates.length > 0 ? (
            <p
              data-pairing-status={pairing.decision}
              className="mb-4 font-mono text-xs text-muted"
            >
              unpaired ·{" "}
              {pairing.candidates.length === 1
                ? "1 candidate"
                : `${thousands(pairing.candidates.length)} candidates`}
            </p>
          ) : null}

          {header.series_id === null ? null : (
            <TagRow
              tags={header.tags}
              suggestions={header.tag_suggestions}
              busy={tagBusy}
              onChange={(tags) => void saveTags(tags)}
            />
          )}

          {exported ? (
            <section
              data-export-panel={exported.cv_volume_id}
              className="mb-6 rounded-xl border border-line bg-surface p-5"
            >
              <div className="mb-2 flex items-center justify-between gap-3">
                <h2 className="text-sm text-body">
                  Obsidian frontmatter ·{" "}
                  <span className={mono}>{exported.fields.app_url}</span>
                </h2>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    data-export-copy="true"
                    onClick={() => void copyExport()}
                    className={buttonSecondary}
                  >
                    Copy
                  </button>
                  <button
                    type="button"
                    data-export-close="true"
                    onClick={() => setExported(null)}
                    className={buttonSecondary}
                  >
                    Done
                  </button>
                </div>
              </div>
              <textarea
                data-export-yaml-text="true"
                aria-label="Exported YAML"
                readOnly
                spellCheck={false}
                rows={12}
                value={exported.yaml}
                className={`${inputClass} w-full font-mono text-xs`}
              />
            </section>
          ) : null}

          <section className="mb-6 md:mb-10">
            <div className="mb-3 flex flex-wrap items-center gap-2 border-b border-line-soft pb-2">
              <h2 className="mr-auto font-display text-xl font-medium">Issues</h2>
              <select
                data-issue-filters="true"
                aria-label="Filter issues"
                className={filterSelect}
                value={filter}
                onChange={(event) => setFilter(event.target.value as IssueFilter)}
              >
                {ISSUE_FILTERS.map((value) => (
                  <option key={value} data-issue-filter={value} value={value}>
                    {FILTER_LABELS[value]} ({thousands(counts[value])})
                  </option>
                ))}
              </select>
              <div role="group" aria-label="Issue layout" className="flex">
                {(["cards", "table"] as const).map((layout) => {
                  const Icon = layout === "cards" ? IoGridOutline : IoListOutline;
                  const label = layout === "cards" ? "Cards" : "Table";
                  return (
                    <button key={layout} type="button" aria-pressed={mode === layout}
                      title={label} aria-label={label} onClick={() => setMode(layout)}
                      className={`${buttonIcon} aria-pressed:bg-raised aria-pressed:text-accent-soft`}>
                      <Icon aria-hidden="true" className="size-4" />
                    </button>
                  );
                })}
              </div>
            </div>

            {wholeIssues.length === 0 ? (
              <p className="text-sm text-muted">
                No issues stored yet. Open Volume actions to refresh the issue list.
              </p>
            ) : (
              <>
                {shown.length === 0 && <p className="text-sm text-muted">No issues match this filter.</p>}
                {mode === "cards" ? (
                  <IssueScroller
                    key={filter}
                    issues={scrollerIssues}
                    onToggleRead={(issue, read) => {
                      const match = issueFor.get(issue);
                      if (match) void toggleRead(match, read);
                    }}
                    canToggle={(issue) => {
                      const match = issueFor.get(issue);
                      return Boolean(match && match.canonical_issue_id !== null);
                    }}
                    linkFor={
                      onOpenIssue
                        ? (issue) => {
                            const match = issueFor.get(issue);
                            if (match?.canonical_issue_id == null) return null;
                            const id = match.canonical_issue_id;
                            return { href: issueHref(id), onOpen: () => onOpenIssue(id) };
                          }
                        : undefined
                    }
                  />
                ) : (
                  <>
                    {selected.size > 0 ? (
                      <div
                        data-bulk-read-bar
                        className="mb-3 flex flex-wrap items-center gap-3 rounded-lg border border-line bg-surface px-3 py-2"
                      >
                        <span className="text-sm text-body">
                          {pluralise(selected.size, "issue")} selected
                        </span>
                        <label className={`${labelClass} flex items-center gap-1`}>
                          Read on
                          <input
                            id="bulk-read-date"
                            data-bulk-read-date
                            type="date"
                            value={bulkReadAt}
                            onChange={(event) => setBulkReadAt(event.target.value)}
                            className={inputClass}
                          />
                        </label>
                        <button
                          type="button"
                          data-bulk-read-confirm
                          disabled={bulkBusy || !bulkReadAt}
                          onClick={() => void markSelectedRead(bulkReadAt)}
                          className={buttonSecondary}
                        >
                          Mark read
                        </button>
                      </div>
                    ) : null}
                    <IssueTable
                      issues={shown}
                      onOpenIssue={onOpenIssue}
                      busy={busy}
                      onToggleRead={(issue, read) => void toggleRead(issue, read)}
                      selected={selected}
                      onToggleSelected={toggleSelected}
                      onTogglePage={togglePage}
                    />
                  </>
                )}
              </>
            )}
          </section>

          <section className="mb-6 md:mb-10" data-collected-in>
            <h2 className={sectionTitle}>Collected in</h2>
            {page.editions.length === 0 ? (
              <p className="text-sm text-muted">
                No reprint of these issues is recorded.
              </p>
            ) : (
              <>
                <ScrollRow count={page.editions.length}>
                  {page.editions.map((edition) => (
                    <div
                      key={edition.edition_id}
                      data-edition-card={edition.edition_id}
                      className="w-32 shrink-0 snap-start md:w-44"
                    >
                      <VolumeCard
                        name={edition.name}
                        // D36: what kind of book it is, and the run it reprints.
                        // The badge is the server's word (`kind_label`), so this
                        // card and an Editions row cannot spell a kind twice.
                        subtitle={
                          <>
                            <KindBadge label={edition.kind_label} />
                            <span className="ml-1.5 font-mono">
                              {editionRange(edition) || editionSubtitle(edition)}
                            </span>
                          </>
                        }
                        // D37: the owner's jacket, else the book's first issue;
                        // `VolumeCard` draws a monogram when there is neither.
                        cover={edition.cover_url}
                        coverCorner={
                          <CoverEditor
                            target="edition"
                            id={edition.edition_id}
                            label={edition.name}
                            onSaved={() => void refresh()}
                          />
                        }
                        footer={editionFooter(edition)}
                        href={`#/editions?ed=${edition.edition_id}`}
                        action={
                          <button
                            type="button"
                            data-owned-toggle={edition.edition_id}
                            data-owned={edition.owned ? "true" : "false"}
                            aria-pressed={edition.owned}
                            aria-label={
                              edition.owned
                                ? `Mark ${edition.name} as not owned`
                                : `Mark ${edition.name} as owned`
                            }
                            disabled={busy === edition.edition_id}
                            onClick={() => void toggleEdition(edition)}
                            className="inline-flex h-9 w-9 items-center justify-center rounded-full bg-base/80 text-white/85 backdrop-blur transition-colors hover:text-accent-soft disabled:opacity-40"
                          >
                            <IoLibraryOutline className="h-4 w-4" />
                          </button>
                        }
                      />
                    </div>
                  ))}
                </ScrollRow>
                <p className={`mt-2 ${mono}`} data-edition-total>
                  {collectedLine(page.edition_total)}
                </p>
              </>
            )}
          </section>

          <section className="mb-6 md:mb-10" data-characters>
            <h2 className={sectionTitle}>Characters</h2>
            {characters.length === 0 ? (
              <p className="text-sm text-muted">No character credit is recorded here.</p>
            ) : (
              <div className={`${chipRow} gap-1.5`}>
                {characterList.map((character) => {
                  const page = characterPages.get(character.name);
                  const body = (
                    <span title={characterTitle(character)}>{character.name}</span>
                  );
                  return (
                    <span
                      key={character.character_id}
                      data-character-chip={character.character_id}
                    >
                      {page === undefined ? (
                        <Chip>{body}</Chip>
                      ) : (
                        <Chip
                          link={{
                            href: characterHref(page),
                            ...(onOpenCharacter
                              ? { onOpen: () => onOpenCharacter(page) }
                              : {}),
                          }}
                        >
                          {body}
                        </Chip>
                      )}
                    </span>
                  );
                })}
                {showAllLabel(page.character_total, expandedCharacters) ? (
                  <button
                    type="button"
                    data-show-characters
                    onClick={() => setExpandedCharacters((value) => !value)}
                    className="px-1 text-sm text-muted transition-colors hover:text-accent"
                  >
                    {showAllLabel(page.character_total, expandedCharacters)}
                  </button>
                ) : null}
              </div>
            )}
          </section>

          <section className="mb-6 md:mb-10" data-credits>
            <h2 className={sectionTitle}>Creators</h2>
            <CreditsBlock
              groups={cappedCredits}
              emptyCopy="No credit is recorded for these issues."
            />
            {creditsLabel ? (
              <button
                type="button"
                data-show-credits
                onClick={() => setExpandedCredits((value) => !value)}
                className="mt-2 px-1 text-sm text-muted transition-colors hover:text-accent"
              >
                {creditsLabel}
              </button>
            ) : null}
          </section>
        </>
      ) : null}

      {pairChoices ? (
        <Modal
          title="Which GCD series is this volume?"
          onCancel={() => setPairChoices(null)}
          focusRef={pickerClose}
          footer={
            <button
              ref={pickerClose}
              type="button"
              onClick={() => setPairChoices(null)}
              className={buttonSecondary}
            >
              Cancel
            </button>
          }
        >
          {pairChoices.length > 0 ? (
            <p className="mt-2 text-sm text-muted">
              The matcher could not settle this one. Each candidate shows how many of
              this volume&apos;s {pluralise(run.length, "issue")} it would pair.
            </p>
          ) : (
            <p className="mt-2 text-sm text-muted">
              No candidate matched — pair by id below.
            </p>
          )}
          <ul className="mt-3 list-none p-0" data-pair-candidates>
            {pairChoices.map((candidate) => (
              <li
                key={candidate.gcd_series_id}
                data-pair-candidate={candidate.gcd_series_id}
                className="flex items-center gap-3 border-t border-line-soft py-2"
              >
                <span className="min-w-0 flex-1">
                  <span className="block text-sm text-body">{candidate.name}</span>
                  <span className={`block ${monoMuted}`}>
                    {[candidate.year_began, candidate.year_ended]
                      .filter((year) => year !== null)
                      .join("–") || "years unknown"}{" "}
                    · score {candidate.name_score.toFixed(3)} · pairs{" "}
                    {candidate.pair_issues}/{run.length} issues
                  </span>
                </span>
                <button
                  type="button"
                  data-pair-candidate-pair={candidate.gcd_series_id}
                  disabled={picking !== null}
                  onClick={() => void pairWith(candidate.gcd_series_id, candidate.name)}
                  className={buttonSecondary}
                >
                  {picking === candidate.gcd_series_id ? "Pairing…" : "Pair"}
                </button>
              </li>
            ))}
          </ul>
          {/* D209: when every computed candidate is wrong (or there are none), the owner
              pairs by GCD series id — the route accepts any catalog id and records the
              pick as manual. Same success path as a candidate click; a 404 keeps the
              modal open with the server's words in the toast. */}
          <div
            className="mt-3 flex flex-wrap items-center gap-2 border-t border-line-soft pt-3"
            data-pair-by-id-row
          >
            <label className={`${labelClass} flex items-center gap-1`}>
              GCD series id
              <input
                data-pair-by-id-input
                type="number"
                value={pairById}
                onChange={(event) => setPairById(event.target.value)}
                placeholder="e.g. 53178"
                className={inputClass}
              />
            </label>
            <button
              type="button"
              data-pair-by-id-submit
              disabled={!pairByIdValid || picking !== null}
              onClick={() => void pairWith(pairByIdValue, `GCD series ${pairByIdValue}`)}
              className={buttonSecondary}
            >
              Pair this id
            </button>
          </div>
        </Modal>
      ) : null}

      {toast ? <Toast toast={toast} /> : null}
    </section>
  );
}
