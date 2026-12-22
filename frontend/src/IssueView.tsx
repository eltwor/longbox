import { Fragment, useEffect, useRef, useState, type CSSProperties } from "react";
import {
  IoAlbumsOutline,
  IoArrowBackOutline,
  IoCheckmarkCircleOutline,
  IoCloudDownloadOutline,
  IoCreateOutline,
  IoGitCompareOutline,
  IoLibraryOutline,
  IoListOutline,
} from "react-icons/io5";

import {
  addIssueToList,
  createList,
  pairIssueWithGcd,
  pairVolume,
  fetchIssueDetail,
  fetchIssuePage,
  fetchLists,
  forgetLibrary,
  markIssueRead,
  markIssueReadAt,
  setEditionOwned,
  unmarkIssueRead,
  type FetchJobState,
  type IssueCharacter,
  type IssueDetail,
  type ListSummary,
  type ReadState,
} from "./api";
import { Chip } from "./components/ui/Chip";
import { CreditsBlock } from "./components/ui/CreditsBlock";
import { EntityHeader, entityTint } from "./components/ui/EntityHeader";
import { errorMessage } from "./lib/errors";
import { FetchProgress } from "./components/ui/FetchProgress";
import { ActionsMenu, type ActionItem } from "./components/ui/ActionsMenu";
import {
  buttonPrimary,
  backLink,
  buttonSecondary,
  chipRow,
  failureFlash,
  input,
  motionPressColor,
  pressScale,
  label as labelClass,
  mono,
  sectionTitle,
  stateBadge,
} from "./components/ui/kit";
import { watchFetch } from "./lib/fetches";
import { useFailureFlash } from "./lib/mutation";
import { Modal } from "./Modal";
import { displayNumber } from "./lib/pills";
import {
  characterChips,
  characterIds,
  roleTag,
  creditGroups,
  datesLine,
  editionPages,
  editionRows,
  editionTitle,
  editingLabel,
  fetchControl,
  moreEditionsLabel,
  showAllCharacters,
} from "./lib/issue";
import { appendNotice } from "./lib/lists";
import { gcdIssueIdFrom, issuePairingLine } from "./lib/pairing";
import {
  EntityLink,
  characterHref,
  creatorHref,
  editionHref,
  issueHref,
  plainClick,
  volumeHref,
} from "./components/ui/EntityLink";
import { CHIP_CAP } from "./lib/volume";
import { OwnedToggle } from "./OwnedToggle";
import { Toast, useToast } from "./Toast";
import { Arrow } from "./components/ui/IssueArrow";

/**
 * How many lists the picker offers.
 *
 * The same twelve DESIGN.md caps a chip list at: past it the panel stops growing
 * and the footer says how many more the Library holds.
 */
const PICKER_LISTS = 12;

/**
 * The issue page.
 *
 * One screen, one read: the cover and its two arrows on the left, the entity
 * header on the right, then credits, character chips and the collections this
 * issue appears in. It is a **read** page: the only writes are the read mark, an
 * edition's Own toggle and — D87 — one button that asks ComicVine for this issue's
 * own page, which is the only call here and only on a press.
 */
export function IssueView({
  canonicalIssueId,
  onBack,
  backHref = "#/library",
  onOpenCharacter,
  onOpenIssue,
  onOpenVolume,
  onOpenCreator,
  onReadChange,
}: {
  canonicalIssueId: number;
  onBack: () => void;
  /** D70: where Back goes when the app has no history — the address it names. */
  backHref?: string;
  onOpenCharacter: (characterId: number) => void;
  onOpenIssue?: (issueId: number) => void;
  onOpenVolume?: (cvVolumeId: number) => void;
  /** D95: the creator a credit line opens. Without it the browser follows the hash. */
  onOpenCreator?: (canonicalCreatorId: number) => void;
  onReadChange?: (state: ReadState) => void;
}) {
  const [detail, setDetail] = useState<IssueDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reading, setReading] = useState(false);
  const [editionBusy, setEditionBusy] = useState(false);
  // D87: the one ComicVine call this page can make. `fetching` is the button's busy
  // state; the call runs on the server, so `fetchJob` is the counter it polls.
  const [fetching, setFetching] = useState(false);
  // D149: Mobile density, header actions — Issue's Fetch and Match go into the `⋯`
  // below md. Match was already there; Fetch is a whole element either way (a button
  // in the action row, an item in the menu), so the page asks the window which form
  // to build rather than hiding one with a class and leaving it in the tab order.
  const [fetchJob, setFetchJob] = useState<FetchJobState | null>(null);
  const [expandedCharacters, setExpandedCharacters] = useState(false);
  const [editingOpen, setEditingOpen] = useState(false);
  // D16: the list picker. `lists` is null until the picker is opened once, so a
  // reader who never adds to a list never asks the server for one.
  const [lists, setLists] = useState<ListSummary[] | null>(null);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [newListName, setNewListName] = useState("");
  const [listBusy, setListBusy] = useState(false);
  // D121: "Match to GCD" — one local matcher run for this issue's cv volume.
  const [pairing, setPairing] = useState(false);
  // D222: the issue's own pair, in a dialog opened from the menu. `pairError` is the
  // server's refusal, printed inside it rather than in a toast that leaves the reader
  // without the id they typed.
  const [pairOpen, setPairOpen] = useState(false);
  const [gcdPick, setGcdPick] = useState("");
  const [pairError, setPairError] = useState<string | null>(null);
  const [pairingIssue, setPairingIssue] = useState(false);
  const pairField = useRef<HTMLInputElement | null>(null);
  const { toast, show } = useToast();
  // D58: the failed row is the row that says so — the button's rose border is keyed
  // by the canonical issue, so a second issue's write cannot borrow this one's flash.
  const { failed, flash } = useFailureFlash<number>();

  useEffect(() => {
    let cancelled = false;
    setExpandedCharacters(false);
    setEditingOpen(false);
    fetchIssueDetail(canonicalIssueId)
      .then((payload) => {
        if (cancelled) return;
        setDetail(payload);
        setError(null);
      })
      .catch((reason: unknown) => {
        if (cancelled) return;
        setError(errorMessage(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [canonicalIssueId]);

  function settle(state: ReadState, message: string) {
    setDetail((previous) =>
      previous
        ? { ...previous, read: state.read, read_at: state.read_at }
        : previous,
    );
    onReadChange?.(state);
    show("success", message);
  }

  async function toggleRead() {
    if (!detail) return;
    // D58: the mark is drawn and dated on the press, so the control answers the
    // pointer; a failed write puts both back and the button wears the rose border
    // for one `slow` beat, beside the toast that says why.
    const before = { read: detail.read, read_at: detail.read_at };
    const next = !detail.read;
    setReading(true);
    setDetail((previous) =>
      previous
        ? {
            ...previous,
            read: next,
            read_at: next ? (previous.read_at ?? new Date().toISOString().slice(0, 10)) : null,
          }
        : previous,
    );
    try {
      const state = next
        ? await markIssueRead(detail.canonical_issue_id)
        : await unmarkIssueRead(detail.canonical_issue_id);
      settle(state, state.read ? "Marked as read" : "Read mark removed");
    } catch (reason: unknown) {
      setDetail((previous) =>
        previous ? { ...previous, read: before.read, read_at: before.read_at } : previous,
      );
      flash(detail.canonical_issue_id);
      show("error", errorMessage(reason));
    } finally {
      setReading(false);
    }
  }

  /**
   * The date beside the toggle.
   *
   * A mark on a stated day is a delete and an insert when the issue was already
   * read — the endpoint keeps an existing mark's date rather than overwriting it —
   * so a reader who corrects a date gets the date they typed, not the old one.
   */
  async function setReadDate(value: string) {
    if (!detail) return;
    setReading(true);
    try {
      if (!value) {
        settle(await unmarkIssueRead(detail.canonical_issue_id), "Read mark removed");
        return;
      }
      if (detail.read) await unmarkIssueRead(detail.canonical_issue_id);
      settle(await markIssueReadAt(detail.canonical_issue_id, value), `Read ${value}`);
    } catch (reason: unknown) {
      show("error", errorMessage(reason));
    } finally {
      setReading(false);
    }
  }

  /**
   * The list picker: fetch the lists the first time it opens, then let a choice
   * append at the next position. The server owns the position, so the toast
   * quotes what it answered rather than counting locally.
   */
  async function togglePicker() {
    const opening = !pickerOpen;
    setPickerOpen(opening);
    if (!opening || lists !== null) return;
    try {
      setLists(await fetchLists());
    } catch (reason: unknown) {
      show("error", errorMessage(reason));
    }
  }

  async function appendTo(list: ListSummary) {
    if (!detail) return;
    setListBusy(true);
    try {
      const entry = await addIssueToList(list.id, detail.canonical_issue_id);
      show("success", appendNotice(list.name, entry.created, entry.position));
      setPickerOpen(false);
    } catch (reason: unknown) {
      show("error", errorMessage(reason));
    } finally {
      setListBusy(false);
    }
  }

  /** A new list exists to hold this issue, so it is created and filled in one go. */
  async function createListWithIssue() {
    const name = newListName.trim();
    if (!name || listBusy || !detail) return;
    setListBusy(true);
    try {
      const created = await createList(name);
      setNewListName("");
      setLists((previous) => [...(previous ?? []), created]);
      const entry = await addIssueToList(created.id, detail.canonical_issue_id);
      show("success", appendNotice(created.name, entry.created, entry.position));
      setPickerOpen(false);
    } catch (reason: unknown) {
      show("error", errorMessage(reason));
    } finally {
      setListBusy(false);
    }
  }

  /**
   * D87: ask ComicVine for this issue's own page.
   *
   * One call, whether the page has never been stored (`overwrite` false, the plain
   * merge) or is being corrected (`overwrite` true — "Refetch anyway": the deck and
   * copy are replaced and the cast re-read). The POST answers with the plan and the
   * pass runs on the server, so the button follows `watchFetch`'s counter; then the
   * detail is read again, which is how a cover and credits that were absent appear
   * without a reload.
   */
  async function fetchPage(overwrite: boolean) {
    if (!detail) return;
    setFetching(true);
    setFetchJob(null);
    try {
      const plan = await fetchIssuePage(detail.canonical_issue_id, overwrite);
      if (!plan.queued) {
        // A refusal is a 202 with a reason, and the reason is the toast.
        show("error", plan.reason ?? "The issue could not be fetched now");
        return;
      }
      const job = await watchFetch(setFetchJob);
      if (job && (job.state === "failed" || job.reason)) {
        show("error", job.reason ?? "The issue could not be fetched now");
      } else {
        show("success", overwrite ? "Page replaced" : "Fetched from ComicVine");
      }
      // D166: this page's pass can add the issue to its volume's run (D87), which is a
      // count on the Library's card — so the Library's cached bodies go with it.
      forgetLibrary();
      setDetail(await fetchIssueDetail(canonicalIssueId));
    } catch (reason: unknown) {
      show("error", errorMessage(reason));
    } finally {
      setFetching(false);
      setFetchJob(null);
    }
  }

  /**
   * D121: the owner's "Match to GCD" on the issue page.
   *
   * The matcher is a volume operation — an issue's GCD identity comes from its
   * volume's series and its number — so the button runs it for the issue's own cv
   * volume and then refetches this page, which is what makes `gcd_linked` true. The
   * route is local only: no ComicVine call, nothing on the request log.
   */
  async function matchToGcd() {
    const volume = detail?.cv_volume_id ?? null;
    if (volume === null) return;
    setPairing(true);
    try {
      const result = await pairVolume(volume);
      const refreshed = await fetchIssueDetail(canonicalIssueId);
      setDetail(refreshed);
      // D217: the volume's answer is not the issue's. "Already paired" was true of cv
      // volume 773 and false of Superman #1 — the volume has a crosswalk row, the issue
      // has none — so a toast read off the volume told the owner the opposite of what
      // his own page said. The sentence comes from what the page says afterwards.
      if (refreshed.gcd_linked) {
        show("success", "Matched to GCD");
      } else if (result.already_paired || result.volume_paired) {
        show(
          "error",
          "Volume already paired — this issue still has no GCD match",
        );
      } else {
        show("error", "No GCD series matched this volume");
      }
    } catch (reason: unknown) {
      show("error", errorMessage(reason));
    } finally {
      setPairing(false);
    }
  }

  /**
   * D217/D222: pair this one issue, by the id the owner pasted.
   *
   * The matcher works from a volume's series and numbers, so an issue its volume cannot
   * account for is nobody's job — the owner's Superman #1 has a paired volume, a null
   * `gcd_issue_id`, and no rule that will ever look at it again. This is the way out:
   * one GCD issue, named by the id in the comics.org page he is reading. Local data
   * only, and the refetch is what clears the badge — the flag is the payload's.
   *
   * A refusal stays in the dialog: "unknown GCD issue" is the mistake this form makes,
   * and closing the box to say so in a toast would take the id back off him.
   */
  async function pairThisIssue() {
    if (!detail || pairingIssue) return;
    const target = gcdIssueIdFrom(gcdPick);
    if (target === null) return;
    setPairingIssue(true);
    setPairError(null);
    try {
      const paired = await pairIssueWithGcd(detail.canonical_issue_id, target);
      show("success", issuePairingLine(paired));
      setGcdPick("");
      setPairOpen(false);
      forgetLibrary();
      setDetail(await fetchIssueDetail(canonicalIssueId));
    } catch (reason: unknown) {
      setPairError(errorMessage(reason));
    } finally {
      setPairingIssue(false);
    }
  }

  async function toggleOwned(editionId: number, owned: boolean) {
    setEditionBusy(true);
    try {
      await setEditionOwned(editionId, owned);
      // One refetch after the write: the row's own state, nothing else.
      setDetail(await fetchIssueDetail(canonicalIssueId));
      show("success", owned ? "Marked as owned" : "Ownership removed");
    } catch (reason: unknown) {
      show("error", errorMessage(reason));
    } finally {
      setEditionBusy(false);
    }
  }

  if (error) {
    return (
      <section data-view-panel="issue">
        <a
          href={backHref}
          onClick={(event) => plainClick(event, onBack)}
          className={backLink}
        >
          Back
        </a>
        <p role="alert" className="mt-4 text-sm text-rose-400">
          {error}
        </p>
      </section>
    );
  }

  if (!detail) {
    return (
      <section data-view-panel="issue">
        <p className="font-mono text-xs tabular-nums text-dim">Loading…</p>
      </section>
    );
  }

  const shownCharacters = expandedCharacters
    ? detail.characters
    : detail.characters.slice(0, CHIP_CAP);
  const charactersLabel = showAllCharacters(detail.characters.length, expandedCharacters);
  // D68b: the cast is the issue's own credit text first, then the publisher's
  // credits. The second run is introduced once, so eleven chips carry one word
  // between them instead of a badge each.
  const comicvineFrom = shownCharacters.findIndex((c) => c.source === "comicvine");
  // D114: the cast is a row of links, D95's rule — a name with exactly one canonical
  // id gets its page's address, and a name that resolves to none (or to two people
  // who share it) stays text.
  const pages = characterIds(detail.characters);
  // D187: the cast split by the story that names each name. "Jason Todd" is in 52 #8
  // because of "History of the DCU: Part 7", a backup the owner's TPB cuts — the page
  // says so, where before the credit read as "he is in this issue". Consecutive chips
  // of one story stay together; a null title is the issue itself (a ComicVine credit,
  // or an issue whose stories carry only one content story, where the API sends none).
  const castGroups: { title: string | null; entries: { character: IssueCharacter; index: number }[] }[] =
    [];
  shownCharacters.forEach((character, index) => {
    const title = character.story_title ?? null;
    const last = castGroups[castGroups.length - 1];
    if (last && last.title === title) last.entries.push({ character, index });
    else castGroups.push({ title, entries: [{ character, index }] });
  });
  const castHasStories = castGroups.some((group) => group.title !== null);
  // One chip and its role, the D68/D95 shape: a name the index cannot resolve prints
  // without a link, and the source label introduces the publisher's run once.
  const castChip = (character: IssueCharacter, index: number) => {
    const chip = characterChips([character])[0]!;
    const tag = roleTag(character);
    const characterId = character.canonical_character_id;
    const page = pages.get(character.name);
    const story = character.story_title ?? null;
    const body = (
      <>
        <span title={chip.title}>{chip.name}</span>
        {/* D188: the story's own billing — cameo, flashback, unnamed — is padded off the
            name it qualifies rather than sitting flush against it (pattern 8). */}
        {tag ? (
          <span data-issue-character-tag="true" className={`${labelClass} ml-1.5`}>
            {tag}
          </span>
        ) : null}
      </>
    );
    return (
      <Fragment key={`${characterId ?? "unindexed"}-${character.name}-${index}`}>
        {index === comicvineFrom && comicvineFrom > 0 ? (
          <span data-issue-character-source-label="comicvine" className={labelClass}>
            ComicVine
          </span>
        ) : null}
        <span
          // D68: a name the index cannot resolve has no id to key on.
          data-issue-character={characterId ?? "none"}
          data-issue-character-name={character.name}
          data-issue-character-source={character.source}
          {...(story === null ? {} : { "data-issue-character-story": story })}
        >
          {page === undefined ? (
            <Chip>{body}</Chip>
          ) : (
            <Chip
              link={{
                href: characterHref(page),
                onOpen: () => onOpenCharacter(page),
              }}
            >
              {body}
            </Chip>
          )}
        </span>
      </Fragment>
    );
  };
  // D95: a credit line is a link when `detail.creators` names its person with a
  // canonical id, which is the page's own address for them.
  const groups = creditGroups(detail.credits ?? [], detail.creators ?? []).map(
    (group) => ({
      role: group.role,
      people: group.people.map((person) => ({
        name: person.name,
        roles: person.roles,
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
      })),
    }),
  );
  const editing = detail.editing ?? [];
  // D87: nothing to ask about means no button; a stored page means "Refetch anyway".
  const fetchButton = fetchControl(detail);
  const collected = editionRows(detail.editions);
  // Pattern 9's panel: the picker is one item that reveals the lists, and each
  // list is itself an action. The panel holds actions only — the one control it
  // carries (a new list's name) sits in the footer slot.
  const pickerItems: ActionItem[] =
    pickerOpen && lists !== null
      ? lists.slice(0, PICKER_LISTS).map((list) => ({
          group: "Lists",
          label: list.name,
          ariaLabel: `Add to ${list.name}`,
          disabled: listBusy,
          onSelect: () => void appendTo(list),
        }))
      : [];

  // D71: the issue's volume page, whenever the issue names a volume. A CV-only
  // issue — ComicVine knows it, the catalogue has no series row for it — has one
  // too, and `#/volumes/<id>` is addressed by the ComicVine id. Only the app's own
  // navigation is conditional: without a handler the browser follows the hash.
  const volumeRoute =
    detail.cv_volume_id == null
      ? null
      : {
          href: volumeHref(detail.cv_volume_id),
          ...(onOpenVolume
            ? { onOpen: () => onOpenVolume(detail.cv_volume_id as number) }
            : {}),
        };

  return (
    <section
      data-view-panel="issue"
      data-issue-panel={detail.canonical_issue_id}
      // D189: the stored number, which the hero prints as `#1` when GCD has none.
      data-issue-number={detail.issue_number || "—"}
      // D103: an issue has no colour of its own; the page wears its volume's, which is
      // the row it was published in. Null (no volume, or a volume never tinted) is the
      // accent, so the page still has a colour.
      className="entity-page"
      style={{ "--tint": entityTint(detail.tint ?? null) } as CSSProperties}
    >
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <a
          href={backHref}
          data-issue-back="true"
          onClick={(event) => plainClick(event, onBack)}
          className={backLink}
        >
          <span className="inline-flex items-center gap-1.5">
            <IoArrowBackOutline className="h-3.5 w-3.5" />
            Back
          </span>
        </a>
      </div>

      {/* D145: the volume is the issue's parent, so it is a line of small dim text
          above the title rather than a button beside Back — the owner's words: "not a
          button, smaller text than the issue title/number, above them, volume name as a
          link". Same href and the same in-app open as D19's button had, and pattern 7's
          link treatment (names link, at hover accent); no chrome, because a link line is
          not a control. */}
      {volumeRoute ? (
        <p data-issue-volume-line="true" className="mb-2 text-xs text-dim">
          <EntityLink
            link={volumeRoute}
            data-issue-volume="true"
            className="transition-colors hover:text-accent"
          >
            {detail.series_name}
          </EntityLink>
        </p>
      ) : null}

      <EntityHeader
        kind="Issue"
        figure
        // D63: the cover an issue card crosses to.
        morphTo={issueHref(canonicalIssueId)}
        title={`#${displayNumber(detail.issue_number)}`}
        name={detail.title || "Untitled"}
        cover={detail.cover_url}
        lightboxName={`${detail.series_name} #${displayNumber(detail.issue_number) || "—"}`}
        badge={
          detail.on_shelf || detail.owned || detail.gcd_linked === false ? (
            <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
              {detail.on_shelf ? (
                <span data-on-shelf="true" className={`${stateBadge} text-accent`}>
                  <IoLibraryOutline className="h-3.5 w-3.5" />
                  On shelf
                </span>
              ) : null}
              {/* D135: a book on the shelf already reprints this issue, which is the
                  question "On shelf" does not answer — you have it, collected. */}
              {detail.owned ? (
                <span data-owned="true" className={`${stateBadge} text-accent`}>
                  <IoAlbumsOutline className="h-3.5 w-3.5" />
                  Owned
                </span>
              ) : null}
              {/* D121: no GCD identity is what "CV only" means. Muted, never tinted:
                  D103's rule is that no text takes its colour from --tint. */}
              {detail.gcd_linked === false ? (
                <span data-cv-only="true" className={`${stateBadge} text-muted`}>
                  CV only
                </span>
              ) : null}
            </span>
          ) : undefined
        }
        coverFooter={
          // D116: two 36px arrows in a two-column grid sat at the left edge of their
          // cells, so the pair ran off-centre under the cover. Centred, as a pair.
          <div data-issue-arrows className="flex items-center justify-center gap-2">
            <Arrow
              direction="previous"
              neighbour={detail.prev ?? null}
              onOpen={onOpenIssue}
            />
            <Arrow direction="next" neighbour={detail.next ?? null} onOpen={onOpenIssue} />
          </div>
        }
        meta={
          // D145: the series name is its own line above the title, so this is the
          // date and nothing else — one door, one place. D170: one bare date, no
          // counts line; with no second line there is no tail to truncate below md.
          <span className="block" data-issue-dates>
            {datesLine(detail)}
          </span>
        }
        deck={detail.summary ?? undefined}
        actions={
          <>
            {/*
              D116: the mark and its date are one control, in one frame. The caption
              that used to sit beside the picker ("Read at") is gone — a label that is
              only there to say what the thing beside it is, in a row of buttons, is a
              word the reader pays for twice — and the picker keeps that name as its
              own `aria-label`, so the field is still "Read at" to a screen reader. The
              hairline is the frame's inner edge, not a second border: `1px` of
              `border-line` at the full height of the control's content. The button
              carries `motionPressColor` alone: it is the shorthand that tints *and*
              presses, so a second `transition-colors` beside it would be the D99
              cascade conflict over again.
            */}
            <div
              data-read-control
              className="inline-flex max-w-full items-stretch rounded-md bg-surface"
            >
              <button
                type="button"
                data-read-toggle={detail.canonical_issue_id}
                aria-pressed={detail.read}
                aria-busy={reading || undefined}
                data-failed={failed.has(detail.canonical_issue_id) ? "true" : undefined}
                aria-label={detail.read ? "Read" : "Mark read"}
                onClick={() => void toggleRead()}
                className={`inline-flex min-h-10 items-center justify-center gap-1.5 rounded-l-md px-2 py-1.5 text-sm font-medium whitespace-nowrap bg-accent text-surface hover:bg-accent-soft aria-pressed:bg-accent/15 aria-pressed:text-accent-soft ${motionPressColor} ${pressScale} ${
                  failed.has(detail.canonical_issue_id) ? failureFlash : ""
                }`}
              >
                <IoCheckmarkCircleOutline className="h-4 w-4 md:h-3.5 md:w-3.5" />
                <span data-read-toggle-label="true">
                  {detail.read ? "Read" : "Mark read"}
                </span>
              </button>
              <span aria-hidden="true" data-read-divider className="my-1.5 w-px bg-line" />
              <input
                type="date"
                data-read-date="true"
                aria-label="Read at"
                value={detail.read_at ?? ""}
                disabled={reading}
                onChange={(event) => void setReadDate(event.target.value)}
                className="min-w-0 rounded-r-md bg-transparent px-2 py-1 text-xs tabular-nums text-body"
              />
            </div>
            {fetching && <span role="status" className="text-xs text-muted">Fetching…</span>}
            <ActionsMenu compact label="Issue actions"
              items={[
                ...(fetchButton
                  ? [
                      {
                        data: {
                          "data-fetch-page": String(detail.canonical_issue_id),
                          "data-fetch-overwrite": String(fetchButton.overwrite),
                        },
                        group: "Issue",
                        icon: IoCloudDownloadOutline,
                        label: fetching ? "Fetching…" : fetchButton.label,
                        hint: fetchButton.overwrite ? "replaces the stored copy" : undefined,
                        disabled: fetching,
                        onSelect: () => void fetchPage(fetchButton.overwrite),
                      },
                    ]
                  : []),
                {
                  group: "Issue",
                  icon: IoAlbumsOutline,
                  label: "Open the volume",
                  disabled: detail.cv_volume_id === null || detail.cv_volume_id === undefined,
                  onSelect: () => {
                    if (detail.cv_volume_id) onOpenVolume?.(detail.cv_volume_id);
                  },
                },
                ...(detail.gcd_linked === false && detail.cv_volume_id
                  ? [
                      {
                        // D121: the matcher, on demand, for this issue's volume.
                        group: "Issue",
                        icon: IoGitCompareOutline,
                        label: pairing ? "Matching…" : "Match to GCD",
                        hint: "runs the matcher, no ComicVine call",
                        disabled: pairing,
                        onSelect: () => void matchToGcd(),
                      },
                    ]
                  : []),
                ...(detail.gcd_linked === false
                  ? [
                      {
                        // D222: the issue's own pair, which the volume's matcher cannot
                        // reach. The owner's words: the field "should be buried in the
                        // menu button in issue page as GCD Match Manual and open as a
                        // modal".
                        group: "Issue",
                        icon: IoCreateOutline,
                        label: "GCD Match Manual",
                        onSelect: () => {
                          setPairError(null);
                          setPairOpen(true);
                        },
                      },
                    ]
                  : []),
                {
                  group: "Lists",
                  icon: IoListOutline,
                  label: "Add to list…",
                  keepOpen: true,
                  expanded: pickerOpen,
                  onSelect: () => void togglePicker(),
                },
                ...pickerItems,
              ]}
              footer={
                pickerOpen ? (
                  <div className="px-1 pb-1">
                    {lists !== null && lists.length === 0 ? (
                      <p className="px-2 py-1 text-xs text-muted">No lists yet.</p>
                    ) : null}
                    {lists !== null && lists.length > PICKER_LISTS ? (
                      <p className="px-2 py-1 text-xs text-muted">
                        and {lists.length - PICKER_LISTS} more in the Library
                      </p>
                    ) : null}
                    <p className={`px-2 pt-1 ${labelClass}`}>New list</p>
                    <div className="mt-1 flex flex-col gap-1">
                      <input
                        type="text"
                        value={newListName}
                        data-new-list-name="true"
                        onChange={(event) => setNewListName(event.target.value)}
                        onKeyDown={(event) => {
                          if (event.key === "Enter") void createListWithIssue();
                        }}
                        placeholder="Name"
                        aria-label="New list name"
                        className="h-8 w-full rounded-md border border-line bg-base px-2 text-sm text-body placeholder:text-muted focus:border-accent focus:outline-none"
                      />
                      <button
                        type="button"
                        data-new-list-add="true"
                        disabled={!newListName.trim() || listBusy}
                        onClick={() => void createListWithIssue()}
                        className={buttonSecondary}
                      >
                        Create and add
                      </button>
                    </div>
                  </div>
                ) : undefined
              }
            />
            {/* D222: "CV only" is a dead end otherwise, but the field that answers it
                is not the header's business — it was a form on every CV-only page. The
                menu item beside the matcher opens this dialog; one field, one press, and
                the badge above goes because the payload says so. The dialog is mounted
                for every issue and opens only where the item was offered: a pair that
                clears the flag must not unmount it on the frame the exit begins (D60). */}
            <Modal
              open={pairOpen}
              title="GCD Match Manual"
              onCancel={() => {
                setPairOpen(false);
                setPairError(null);
              }}
              focusRef={pairField}
              footer={
                <>
                  <button
                    type="button"
                    onClick={() => {
                      setPairOpen(false);
                      setPairError(null);
                    }}
                    className={buttonSecondary}
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    data-pair-issue-submit="true"
                    aria-busy={pairingIssue || undefined}
                    disabled={pairingIssue || gcdIssueIdFrom(gcdPick) === null}
                    onClick={() => void pairThisIssue()}
                    className={buttonPrimary}
                  >
                    {pairingIssue ? "Pairing…" : "Pair"}
                  </button>
                </>
              }
            >
              <div data-issue-pair-gcd="true">
                <p className="mt-2 text-sm text-muted">
                  Paste the address of the GCD issue this should be, or its id. It is the
                  issue the comic is, however this one is numbered.
                </p>
                <label
                  htmlFor={`pair-gcd-${detail.canonical_issue_id}`}
                  className={`${labelClass} mt-3 flex flex-col gap-1`}
                >
                  GCD issue
                  <input
                    ref={pairField}
                    id={`pair-gcd-${detail.canonical_issue_id}`}
                    type="text"
                    data-pair-issue-input="true"
                    value={gcdPick}
                    placeholder="GCD issue id or comics.org address"
                    spellCheck={false}
                    autoComplete="off"
                    onChange={(event) => setGcdPick(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") void pairThisIssue();
                    }}
                    className={input}
                  />
                </label>
                {pairError ? (
                  <p data-pair-issue-error="true" className="mt-2 text-sm text-rose-400">
                    {pairError}
                  </p>
                ) : null}
              </div>
            </Modal>
          </>
        }
      />

      <FetchProgress job={fetchJob} />

      <div className="grid gap-x-8 border-t border-line-soft pt-6 @min-[52rem]:grid-cols-2">
      <section className="mb-6 min-w-0 md:mb-8" data-credits>
        <h2 className={sectionTitle}>Creators</h2>
        <CreditsBlock
          groups={groups}
          emptyCopy="No credit is recorded for this issue."
        />
        {editing.length > 0 ? (
          <div className="mt-3">
            <button
              type="button"
              data-editing-toggle="true"
              aria-expanded={editingOpen}
              onClick={() => setEditingOpen((value) => !value)}
              className="px-1 text-sm text-muted transition-colors hover:text-accent"
            >
              {editingLabel(editing.length)}
            </button>
            {editingOpen ? (
              <ul data-editing-list className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-sm text-body">
                {editing.map((name) => (
                  <li key={name}>{name}</li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : null}
      </section>

      <section className="mb-6 min-w-0 md:mb-8" data-characters>
        <h2 className={sectionTitle}>Characters</h2>
        {detail.characters.length === 0 ? (
          <p className="text-sm text-muted">
            Character credits are unavailable for this issue.
          </p>
        ) : castHasStories ? (
          // D187: an issue with several stories. Each story is its own mini-heading
          // with its own run of chips underneath, stacked — a heading inside the
          // phone's horizontal chip scroller would be a full-width item in a scrolling
          // row rather than a line above the names it introduces.
          <div className="flex flex-col gap-2">
            {castGroups.map((group, groupIndex) => (
              <div
                key={`${group.title ?? "issue"}-${groupIndex}`}
                data-issue-cast-group={group.title ?? ""}
                className="flex min-w-0 flex-col gap-1"
              >
                {group.title ? (
                  <h3 data-story-heading className="text-sm text-muted">
                    {group.title}
                  </h3>
                ) : null}
                <div className={`${chipRow} gap-1.5`}>
                  {group.entries.map((entry) => castChip(entry.character, entry.index))}
                </div>
              </div>
            ))}
            {charactersLabel ? (
              <button
                type="button"
                data-show-characters="true"
                onClick={() => setExpandedCharacters((value) => !value)}
                className="self-start px-1 text-sm text-muted transition-colors hover:text-accent"
              >
                {charactersLabel}
              </button>
            ) : null}
          </div>
        ) : (
          <div className={`${chipRow} gap-1.5`}>
            {shownCharacters.map((character, index) => castChip(character, index))}
            {charactersLabel ? (
              <button
                type="button"
                data-show-characters="true"
                onClick={() => setExpandedCharacters((value) => !value)}
                className="px-1 text-sm text-muted transition-colors hover:text-accent"
              >
                {charactersLabel}
              </button>
            ) : null}
          </div>
        )}
      </section>

      </div>

      <section className="mb-6 md:mb-8" data-collected-in>
        <h2 className={sectionTitle}>Collected in</h2>
        {detail.editions.length === 0 ? (
          <p className="text-sm text-muted">
            No collected edition in the reprint links contains this issue.
          </p>
        ) : (
          <>
            <ul className="divide-y divide-line-soft">
              {collected.shown.map((edition) => (
                <li
                  key={edition.canonical_edition_id}
                  data-issue-edition={edition.canonical_edition_id}
                  className="flex items-center justify-between gap-3 py-2"
                >
                  <span className="min-w-0 flex items-baseline gap-2">
                    {/* D93: the title is the row's way to its book. DESIGN.md's
                        pattern 1 rules the row is not a button because the title is a
                        link, so the anchor wraps the title and nothing else — the
                        toggle beside it has no link to fall into. */}
                    <EntityLink
                      link={{
                        href: editionHref("edition", edition.canonical_edition_id),
                      }}
                      data-issue-edition-link="true"
                      className="min-w-0 text-sm text-body transition-colors hover:text-accent hover:underline hover:underline-offset-4"
                    >
                      {editionTitle(edition)}
                    </EntityLink>
                    <span className={`shrink-0 ${mono}`}>
                      {editionPages(edition)}
                    </span>
                  </span>
                  <OwnedToggle
                    editionId={edition.canonical_edition_id}
                    owned={edition.owned}
                    busy={editionBusy}
                    onToggle={(editionId, owned) => void toggleOwned(editionId, owned)}
                  />
                </li>
              ))}
            </ul>
            {collected.more > 0 ? (
              <p className={`mt-2 ${mono}`} data-more-editions>
                {moreEditionsLabel(collected.more)}
              </p>
            ) : null}
          </>
        )}
      </section>

      <Toast toast={toast} />
    </section>
  );
}

