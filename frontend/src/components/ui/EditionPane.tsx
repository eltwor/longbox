import { useEffect, useMemo, useRef, useState } from "react";
import { IoAlbumsOutline, IoPencilOutline, IoSwapHorizontalOutline, IoTrashOutline } from "react-icons/io5";

import {
  addIssueToUserEdition,
  addIssuesToUserEdition,
  deleteUserEdition,
  fetchEditionContents,
  fetchMissingInEdition,
  forkEdition,
  markIssueRead,
  removeIssueFromUserEdition,
  setEditionCover,
  setEditionKind,
  unmarkIssueRead,
  updateUserEdition,
  type EditionContentIssue,
  type EditionContents,
  type FetchJobState,
} from "../../api";
import { ConfirmModal } from "../../Modal";
import { CoverEditor } from "./CoverEditor";
import { EditionKindField } from "./EditionKindField";
import { EmptyState } from "./EmptyState";
import { FetchProgress } from "./FetchProgress";
import { JobTrack } from "./JobTrack";
import { ActionsMenu } from "./ActionsMenu";
import { EntityLink, issueHref, volumeHref } from "./EntityLink";
import { OwnedToggle } from "../../OwnedToggle";
import {
  buttonSecondary,
  failureFlash,
  glyphScale,
  heroTitleFor,
  initials,
  input,
  label as labelClass,
  mono,
  monoMuted,
  motionPressColor,
  pressScale,
  stateBadge,
} from "./kit";
import { errorMessage } from "../../lib/errors";
import { watchFetch } from "../../lib/fetches";
import { useFailureFlash, useOptimisticReads } from "../../lib/mutation";
import { displayNumber } from "../../lib/pills";
import {
  issuesLabel,
  paneStats,
  pickGroups,
  progress,
} from "../../lib/editions";
import { FadeImage } from "./FadeImage";
import type { LibraryIssue } from "../../types";

/**
 * D58: the read share, drawn by `scaleX` on an `origin-left` element.
 *
 * A track that grows by `width` lays the pane out again on every frame; one that
 * scales composites. The percentage stays in the `data-progress` attribute, because
 * that is the number a test and a reader both want and the transform is only how it
 * is drawn. The transition is the Progress row's: `slow` in.
 */
function Progress({ read, total }: { read: number; total: number }) {
  const share = progress(read, total);
  return (
    <span
      data-progress={share}
      className="block h-1 w-40 overflow-hidden rounded-full bg-base"
    >
      <span
        data-progress-fill
        className="block h-1 origin-left rounded-full bg-accent transition-[transform,translate,scale,rotate] duration-slow ease-out"
        style={{ transform: `scaleX(${share / 100})` }}
      />
    </span>
  );
}

/**
 * One book's pane. It owns its contents read and every write inside it, and asks
 * the page to refetch the panel when a write changes a count the panel prints.
 */
export function EditionPane({
  selected,
  onOpenVolume,
  onOpenIssue,
  issues,
  onNeedShelf,
  shelfError,
  kindWords,
  onToggleOwned,
  onChanged,
  onKindChanged,
  showToast,
  onForked,
  onReady,
}: {
  selected: { kind: "edition" | "custom"; id: number };
  /** D19: the volume a group label opens, and the issue a row's number opens. */
  onOpenVolume?: (cvVolumeId: number) => void;
  onOpenIssue?: (canonicalIssueId: number) => void;
  /** P1: the shelf, or `null` while the page's on-demand read is still out. */
  issues: LibraryIssue[] | null;
  /** P1: ask the page for the shelf when this picker's filter needs it. */
  onNeedShelf?: () => void;
  /** P1: what the shelf read failed with, so the picker says so, not "no match". */
  shelfError?: string | null;
  /** D21: what the custom-book form suggests, from `/editions/kinds`. */
  kindWords: string[];
  onToggleOwned: (
    kind: "edition" | "custom",
    id: number,
    owned: boolean,
  ) => Promise<boolean>;
  onChanged: () => Promise<void> | void;
  /** D21: a kind write the Browse tab should see too. */
  onKindChanged?: () => void;
  showToast: (kind: "success" | "error", message: string) => void;
  /**
   * D79: fired with the id of the copy when a derived book is forked, so the page
   * can select the copy — the fork is the book the reader is now editing.
   */
  onForked?: (customId: number) => void;
  /**
   * D132: this book's contents are on screen, so the master–detail may animate them.
   * The key, not a boolean: the pane animates the arrival, one request behind the click.
   */
  onReady?: (key: string) => void;
}) {
  const [contents, setContents] = useState<EditionContents | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState("");
  const [format, setFormat] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [needle, setNeedle] = useState("");
  /** D79: the picker's ticked issues; one batched request carries them. */
  const [picked, setPicked] = useState<Set<number>>(new Set());
  // D21: the kind picker, revealed by the overflow menu's item and kept open by it.
  const [kindPicker, setKindPicker] = useState(false);
  const [kindBusy, setKindBusy] = useState(false);
  // D38: the word the owner types when the list has none that fits.
  const [kindText, setKindText] = useState("");
  // D132: which book the contents on screen belong to. A pane that blanks on every
  // selection has nothing for D116's slide to play over, so the previous book stays
  // mounted (dimmed by the panel) until this one answers.
  const selectionKey = `${selected.kind}:${selected.id}`;
  const [contentsFor, setContentsFor] = useState<string | null>(null);
  const liveKey = useRef(selectionKey);
  liveKey.current = selectionKey;
  const addInput = useRef<HTMLInputElement>(null);
  // D58: the read check is drawn before the server answers and taken back if it
  // does not, and the row that failed wears the rose border for one `slow` beat.
  const reads = useOptimisticReads();
  const { failed, flash } = useFailureFlash<number>();
  // D206: the one-click fetch of the book's unfetched CV pages, followed like D201's.
  const [missingBusy, setMissingBusy] = useState(false);
  const [missingJob, setMissingJob] = useState<FetchJobState | null>(null);

  async function load(forKey = liveKey.current) {
    try {
      const payload = await fetchEditionContents(selected.kind, selected.id);
      // A slower answer for a book the reader has already left must not paint: the pane
      // shows the previous book until the *current* one lands.
      if (liveKey.current !== forKey) return;
      setContents(payload);
      setContentsFor(forKey);
      setError(null);
    } catch (reason) {
      setError(errorMessage(reason));
    }
  }

  useEffect(() => {
    setEditing(false);
    setKindPicker(false);
    setNeedle("");
    setPicked(new Set());
    void load(`${selected.kind}:${selected.id}`);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected.kind, selected.id]);

  // D132: contents on screen for the book the panel has selected, and only then is the
  // pane an arrival the master–detail can animate.
  useEffect(() => {
    if (contentsFor === null) return;
    onReady?.(contentsFor);
  }, [contentsFor, onReady]);

  async function toggleRead(issueId: number, read: boolean) {
    setBusy(true);
    try {
      await reads.write(issueId, !read, async () => {
        if (read) await unmarkIssueRead(issueId);
        else await markIssueRead(issueId);
        await load();
        await onChanged();
      });
    } catch (reason) {
      flash(issueId);
      showToast("error", errorMessage(reason));
    } finally {
      setBusy(false);
    }
  }

  /**
   * D203: an issue's cover in the contents list is the control for the book's
   * cover — click it and the existing PUT stores that issue's raw cover_url, then
   * the pane re-reads so `data-edition-cover` moves. The URL needs no resolving:
   * the contents payload carries `cv.issue.cover_url` itself, and clean_cover_url
   * takes any http(s) image address. Derived books only — `edition_cover` keys on
   * the canonical row, so a custom book's cover is the one the fork copied.
   */
  async function setCoverFromIssue(issue: EditionContentIssue) {
    if (!issue.cover || busy || contents === null) return;
    setBusy(true);
    try {
      await setEditionCover(contents.edition_id, issue.cover);
      await load();
      await onChanged();
      showToast("success", `Cover set to #${displayNumber(issue.number) || "—"}`);
    } catch (reason) {
      showToast("error", errorMessage(reason));
    } finally {
      setBusy(false);
    }
  }

  /**
   * D206: one click fetches the whole book's unfetched CV pages. The POST plans
   * exactly the rows the pane marked `needs_fetch` and returns; the pass runs on
   * the server, followed here with the same `JobTrack`/`FetchProgress` D201's
   * History button uses, and the pane re-reads when it ends — which is what drops
   * the count to zero.
   */
  async function fetchMissingNow() {
    if (missingBusy || contents === null) return;
    setMissingBusy(true);
    setMissingJob(null);
    try {
      const plan = await fetchMissingInEdition(contents.kind, contents.edition_id);
      if (!plan.queued) {
        showToast("success", plan.reason ?? "Nothing to fetch");
        return;
      }
      const job = await watchFetch(setMissingJob);
      if (job && job.state === "failed") {
        showToast("error", `Fetch stopped: ${job.reason ?? "the pass failed"}`);
      } else {
        showToast(
          "success",
          `Fetched ${job?.fetched ?? 0} of ${plan.planned_calls} missing CV pages`,
        );
      }
      await load();
      await onChanged();
    } catch (reason) {
      showToast("error", errorMessage(reason));
    } finally {
      setMissingBusy(false);
      setMissingJob(null);
    }
  }

  /**
   * D79: a derived book cannot be edited in place. `edition_issue` is GCD's
   * statement about a printed book and a rebuild rewrites it, so the first add or
   * remove copies the book into the owner's own one — name, kind, cover, every
   * issue — and the edit lands on the copy. The pane moves to the copy, because
   * that is now the book being edited; the derived book itself is never written.
   */
  async function fork(change: { add?: number[]; remove?: number[] }) {
    const copy = await forkEdition(selected.id, change);
    setPicked(new Set());
    await onChanged();
    onForked?.(copy.id);
    return copy;
  }

  async function finishAdd(added: number) {
    setNeedle("");
    setPicked(new Set());
    await load();
    await onChanged();
    showToast(
      "success",
      added === 1 ? "Issue added to the book" : `${added} issues added to the book`,
    );
  }

  async function removeIssue(issueId: number) {
    setBusy(true);
    try {
      if (contents?.kind === "custom") {
        await removeIssueFromUserEdition(selected.id, issueId);
        await load();
        await onChanged();
        showToast("success", "Issue removed from the book");
      } else {
        const copy = await fork({ remove: [issueId] });
        showToast("success", `Removed, in your own copy: ${copy.name}`);
      }
    } catch (reason) {
      showToast("error", errorMessage(reason));
    } finally {
      setBusy(false);
    }
  }

  /**
   * D79: one issue is the single-entry route; several are one batched request, so
   * "add all 6 from this volume" is a single write and a single reload.
   */
  async function addIssues(issueIds: number[]) {
    if (issueIds.length === 0) return;
    setBusy(true);
    try {
      if (contents?.kind !== "custom") {
        const copy = await fork({ add: issueIds });
        showToast(
          "success",
          `Added, in your own copy: ${copy.name}`,
        );
      } else if (issueIds.length === 1) {
        await addIssueToUserEdition(selected.id, issueIds[0]!);
        await finishAdd(1);
      } else {
        const batch = await addIssuesToUserEdition(selected.id, issueIds);
        await finishAdd(batch.added.length);
      }
    } catch (reason) {
      showToast("error", errorMessage(reason));
    } finally {
      setBusy(false);
    }
  }

  async function saveName() {
    const trimmed = name.trim();
    if (!trimmed) {
      showToast("error", "A book needs a name");
      return;
    }
    setBusy(true);
    try {
      await updateUserEdition(selected.id, {
        name: trimmed,
        format: format.trim() || null,
      });
      setEditing(false);
      await load();
      await onChanged();
      showToast("success", "Book updated");
    } catch (reason) {
      showToast("error", errorMessage(reason));
    } finally {
      setBusy(false);
    }
  }

  /**
   * D21: relabel this book in place. `null` deletes the override, which hands the
   * book back to its own title, size and binding. Nothing else about the book
   * changes — it is the same row, with one word decided by the owner instead.
   */
  async function setKind(word: string | null) {
    setKindBusy(true);
    try {
      const state = await setEditionKind(selected.id, word);
      await load();
      // The panel row's badge and the Browse row's badge are the page's, not this
      // pane's: both are re-read rather than patched by hand.
      await onChanged();
      onKindChanged?.();
      setKindPicker(false);
      setKindText("");

      showToast("success", `${contents?.display_title ?? "Book"}: ${state.kind_label}`);
    } catch (reason) {
      showToast("error", errorMessage(reason));
    } finally {
      setKindBusy(false);
    }
  }

  async function removeBook() {
    setConfirmDelete(false);
    setBusy(true);
    try {
      await deleteUserEdition(selected.id);
      await onChanged();
      showToast("success", "Custom book deleted");
    } catch (reason) {
      showToast("error", errorMessage(reason));
    } finally {
      setBusy(false);
    }
  }

  const onShelf = useMemo(
    () => new Set(contents?.groups.flatMap((group) => group.issues.map((i) => i.canonical_issue_id)) ?? []),
    [contents],
  );
  const matches = useMemo(() => {
    const query = needle.trim().toLowerCase();
    // P1: `null` is the shelf still loading — no matches yet, not no matches.
    if (!query || issues === null) return [];
    return issues
      .filter((issue) => !onShelf.has(issue.canonical_issue_id))
      .filter(
        (issue) =>
          issue.series_name.toLowerCase().includes(query) ||
          `${issue.series_name} #${issue.issue_number}`.toLowerCase().includes(query),
      )
      .slice(0, 60);
  }, [needle, issues, onShelf]);
  /** D79: grouped by volume, biggest run first, so a whole run is one click. */
  const groups = useMemo(() => pickGroups(matches), [matches]);

  // P1: the shelf is asked for only while this picker needs it — the filter
  // holds a query and the shelf is not loaded — never when the tab or the pane
  // opens. The page dedupes a read already on its way, so keystrokes during the
  // read cost nothing extra; a failed read leaves the shelf unloaded, and the
  // next keystroke asks again.
  useEffect(() => {
    if (needle.trim() && issues === null) onNeedShelf?.();
  }, [needle, issues, onNeedShelf]);

  function togglePicked(issueId: number) {
    setPicked((current) => {
      const next = new Set(current);
      if (next.has(issueId)) next.delete(issueId);
      else next.add(issueId);
      return next;
    });
  }

  if (error) {
    return (
      <p role="alert" className="text-sm text-rose-400">
        {error}
      </p>
    );
  }
  if (!contents) return <p className={mono}>Loading the book…</p>;

  const custom = contents.kind === "custom";

  return (
    <div data-edition-pane={`${contents.kind}:${contents.edition_id}`}>
      <header className="mb-6">
        <p className={labelClass}>{custom ? "Custom book" : "Edition"}</p>
        {/*
          D37: the book's own cover, with the pattern-11 monogram when neither the
          owner nor the book's first issue has a picture — and D18's editor over it,
          because this is where a reader looks at one book rather than at a list.
          D79: a fork carries the cover it copied, so a custom book can have one
          too; it has no editor, because `edition_cover` keys on the derived row.
        */}
        {/* D116: the cover takes the row, the name goes under it. A 78px cover and a
            2.5rem serif title share 360px badly — the name was clamped to two lines and
            the second one was cut ("the title truncates"). Stacked below `md`, the name
            gets the whole width, never clamps, and steps down a size. */}
        <div className="mt-2 flex flex-col items-start gap-4 lg:flex-row lg:gap-6">
          {custom ? (
            contents.cover_url ? (
              <FadeImage
                src={contents.cover_url}
                imageAttrs={{ "data-edition-cover": "true" }}
                className="aspect-[450/691] w-28 lg:w-36 shrink-0 rounded"
              />
            ) : null
          ) : (
            // D64: the book's cover is its own group, so the editor appears when the
            // pointer is over the picture rather than anywhere in the pane.
            <div className="group relative shrink-0">
              {contents.cover_url ? (
                <FadeImage
                  src={contents.cover_url}
                  imageAttrs={{ "data-edition-cover": "true" }}
                  className="aspect-[450/691] w-28 lg:w-36 rounded"
                />
              ) : (
                <span
                  aria-hidden="true"
                  data-cover-monogram="true"
                  className="flex aspect-[450/691] w-28 lg:w-36 items-end justify-center rounded bg-raised p-1 text-sm font-semibold leading-none tracking-wide text-muted"
                >
                  {initials(contents.display_title)}
                </span>
              )}
              <div className="absolute left-1 top-1">
                <CoverEditor
                  target="edition"
                  id={contents.edition_id}
                  label={contents.display_title}
                  onSaved={onChanged}
                />
              </div>
            </div>
          )}
          <div className="min-w-0 flex-1">
        {editing ? (
          <div className="mt-1 flex flex-wrap items-center gap-2">
            <input
              aria-label="Book name"
              value={name}
              onChange={(event) => setName(event.target.value)}
              className={`${input} w-64`}
            />
            {/* D69: the same select as the create form — one control, three homes. */}
            <EditionKindField
              words={kindWords}
              value={format}
              ariaLabel="Book kind"
              placeholder="Kind"
              emptyLabel="Kind"
              onChange={setFormat}
              dataAttr="rename"
            />
            <button
              type="button"
              disabled={busy}
              onClick={() => void saveName()}
              className={buttonSecondary}
            >
              Save
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => setEditing(false)}
              className={buttonSecondary}
            >
              Cancel
            </button>
          </div>
        ) : (
          <h2
            data-edition-title
            title={contents.display_title}
            className={`max-[48rem]:text-[1.9rem] ${heroTitleFor(contents.display_title, false)}`}
          >
            {contents.display_title}
          </h2>
        )}
        {contents.subtitle ? (
          <p data-edition-subtitle className={`mt-1 ${monoMuted}`}>
            {contents.subtitle}
          </p>
        ) : null}
          </div>
        </div>
        <p data-edition-stats className={`mt-1 ${mono}`}>
          {paneStats(
            contents.kind_label,
            contents.owned,
            contents.read_issues,
            contents.issue_count,
          )}
        </p>
        {/* D206: the book's missing-CV count, stated where the other counts live —
            only when there is something missing. */}
        {contents.missing_cv > 0 ? (
          <p data-missing-cv-count="true" className={`mt-1 ${monoMuted}`}>
            {contents.missing_cv} of {contents.issue_count} issues missing CV data
          </p>
        ) : null}
        <div className="mt-2">
          <Progress read={contents.read_issues} total={contents.issue_count} />
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-2">
          <OwnedToggle
            editionId={contents.edition_id}
            owned={contents.owned}
            busy={busy}
            onToggle={() => {
              void (async () => {
                const ok = await onToggleOwned(
                  contents.kind,
                  contents.edition_id,
                  !contents.owned,
                );
                // The pane says "owned" in its own line, so it re-reads too.
                if (ok) await load();
              })();
            }}
          />
          {custom ? (
            <ActionsMenu
              items={[
                {
                  icon: IoPencilOutline,
                  label: editing ? "Stop editing" : "Rename this book",
                  onSelect: () => {
                    if (editing) {
                      setEditing(false);
                      return;
                    }
                    setName(contents.display_title.replace(/\s*\([^)]*\)$/, ""));
                    setFormat("");
                    setEditing(true);
                  },
                },
                {
                  icon: IoTrashOutline,
                  label: "Delete this book",
                  danger: true,
                  onSelect: () => setConfirmDelete(true),
                },
              ]}
            />
          ) : (
            // D21: a derived book has one word to argue with. The item reveals the
            // picker and keeps the menu open; the picker is the menu's footer, which
            // is where D15 already puts a control that is not a command.
            <ActionsMenu
              items={[
                {
                  icon: IoSwapHorizontalOutline,
                  label: kindPicker ? "Choose a kind" : "Change kind…",
                  keepOpen: true,
                  expanded: kindPicker,
                  onSelect: () => setKindPicker((value) => !value),
                },
              ]}
              footer={
                kindPicker ? (
                  <div data-kind-picker="true" className="px-1 pb-1">
                    {/* D69: the chips are gone — the select is the list. Choosing a
                        word writes it at once, which is what a click on a chip did;
                        "Custom…" reveals D38's free-text field for a new word. */}
                    <div className="flex items-center gap-1 px-2 py-1">
                      <EditionKindField
                        words={kindWords}
                        value={
                          kindText || contents.kind_override || contents.kind_word || ""
                        }
                        ariaLabel="Your own kind"
                        disabled={kindBusy}
                        withSubmit
                        onChange={setKindText}
                        onSubmit={(word) => void setKind(word)}
                        dataAttr="picker"
                      />
                    </div>
                    {contents.kind_override ? (
                      <button
                        type="button"
                        data-kind-clear="true"
                        disabled={kindBusy}
                        onClick={() => void setKind(null)}
                        className="mt-1 flex w-full items-center rounded-md border-t border-line px-3 pb-1 pt-1.5 text-left text-sm text-muted transition-colors hover:text-body disabled:opacity-40"
                      >
                        Follow the book again
                      </button>
                    ) : null}
                  </div>
                ) : undefined
              }
            />
          )}
          {/* D206: one click fetches the book's unfetched CV pages; the track
              under it is the pass's own, as on History (D201). */}
          {contents.missing_cv > 0 ? (
            <span data-job="missing-cv" className="flex flex-col gap-1">
              <button
                type="button"
                data-fetch-missing="true"
                aria-busy={missingBusy}
                disabled={missingBusy}
                onClick={() => void fetchMissingNow()}
                className={buttonSecondary}
              >
                {missingBusy ? "Fetching…" : "Fetch missing on ComicVine"}
              </button>
              <JobTrack job={missingJob} scope="missing-cv" />
            </span>
          ) : null}
        </div>
        <FetchProgress job={missingJob} />
      </header>

      <section data-edition-contents>
        <h3 className="mb-3 text-xl font-semibold text-body">Contents</h3>
        {contents.groups.length === 0 ? (
          <EmptyState
            action={
              <button
                type="button"
                onClick={() => addInput.current?.focus()}
                className={buttonSecondary}
              >
                Add a shelf issue
              </button>
            }
          >
            {custom
              ? "Empty. Add a shelf issue below."
              : "This book reprints nothing on the shelf. Adding one copies it into a book of your own."}
          </EmptyState>
        ) : (
          contents.groups.map((group) => (
            <div key={group.volume_name} data-volume-group={group.volume_name} className="mb-6">
              {group.cv_volume_id != null && onOpenVolume ? (
                <p className="mb-2">
                  <EntityLink
                    link={{
                      href: volumeHref(group.cv_volume_id),
                      onOpen: () => onOpenVolume(group.cv_volume_id as number),
                    }}
                    data-volume-link="true"
                    className={`${labelClass} transition-colors hover:text-accent`}
                  >
                    {group.volume_name}
                  </EntityLink>
                </p>
              ) : (
                <p className={`mb-2 ${labelClass}`}>{group.volume_name}</p>
              )}
              <ul className="list-none p-0">
                {group.issues.map((issue) => (
                  <li
                    key={issue.canonical_issue_id}
                    data-contents-issue={issue.canonical_issue_id}
                    data-read={issue.read ? "true" : "false"}
                    data-issue-missing={issue.needs_fetch ? "true" : undefined}
                    className="flex flex-wrap items-center gap-x-2.5 gap-y-1 border-t border-line-soft py-2.5"
                  >
                    <button
                      type="button"
                      data-read-check={issue.canonical_issue_id}
                      aria-pressed={issue.read}
                      aria-label={
                        issue.read
                          ? `Mark #${issue.number} unread`
                          : `Mark #${issue.number} read`
                      }
                      aria-busy={busy || undefined}
                      data-failed={failed.has(issue.canonical_issue_id) ? "true" : undefined}
                      onClick={() =>
                        void toggleRead(
                          issue.canonical_issue_id,
                          reads.shown(issue.canonical_issue_id, issue.read),
                        )
                      }
                      className={`inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-md border text-xs ${motionPressColor} ${pressScale} ${
                        reads.shown(issue.canonical_issue_id, issue.read)
                          ? "border-accent/60 bg-accent/10 text-accent-soft"
                          : "border-line bg-surface text-dim hover:border-muted"
                      } ${failed.has(issue.canonical_issue_id) ? failureFlash : ""}`}
                    >
                      <span
                        data-read-glyph
                        className={`inline-flex ${glyphScale} ${
                          reads.shown(issue.canonical_issue_id, issue.read)
                            ? "scale-100"
                            : "scale-[0.85]"
                        }`}
                      >
                        {reads.shown(issue.canonical_issue_id, issue.read) ? "✓" : "○"}
                      </span>
                    </button>
                    {/* D135: the issue is already in another book the owner owns, so
                        the row says so beside the read check — the same State badge the
                        issue page prints, and no second component for it. */}
                    {issue.owned_elsewhere ? (
                      <span
                        data-owned-elsewhere="true"
                        className={`${stateBadge} shrink-0 text-accent`}
                        title="Already in a book you own"
                      >
                        <IoAlbumsOutline className="h-3.5 w-3.5" />
                        Owned
                      </span>
                    ) : null}
                    {issue.cover ? (
                      // D203: the cover is a button — click sets it as the book's
                      // cover. Hover-only affordance (ring + opacity + title), no new
                      // visible control; rows without a cover stay a plain box. Only
                      // derived books: the PUT keys on the canonical edition row.
                      contents.kind === "edition" ? (
                        <button
                          type="button"
                          data-set-cover={issue.canonical_issue_id}
                          title="Set as book cover"
                          aria-label={`Set #${displayNumber(issue.number) || "—"} as the book cover`}
                          disabled={busy}
                          onClick={() => void setCoverFromIssue(issue)}
                          className="group shrink-0 rounded transition-shadow hover:ring-2 hover:ring-accent/70 focus-visible:ring-2 focus-visible:ring-accent/70 disabled:opacity-40"
                        >
                          <FadeImage
                            src={issue.cover}
                            className="aspect-[450/691] w-9 shrink-0 rounded"
                            imageClassName="opacity-90 transition-opacity group-hover:opacity-100"
                          />
                        </button>
                      ) : (
                        <FadeImage
                          src={issue.cover}
                          className="aspect-[450/691] w-9 shrink-0 rounded"
                        />
                      )
                    ) : (
                      <span className="aspect-[450/691] w-9 shrink-0 rounded bg-raised" />
                    )}
                    {onOpenIssue ? (
                      <EntityLink
                        link={{
                          href: issueHref(issue.canonical_issue_id),
                          onOpen: () => onOpenIssue(issue.canonical_issue_id),
                        }}
                        data-issue-link="true"
                        className="shrink-0 font-mono text-xs tabular-nums text-body transition-colors hover:text-accent hover:underline hover:underline-offset-4"
                      >
                        #{displayNumber(issue.number) || "—"}
                      </EntityLink>
                    ) : (
                      <span className="shrink-0 font-mono text-xs tabular-nums text-body">
                        #{displayNumber(issue.number) || "—"}
                      </span>
                    )}
                    {/* D206: the row says which issues still wait on ComicVine. */}
                    {issue.needs_fetch ? (
                      <span
                        data-missing-cv-badge="true"
                        className="shrink-0 rounded-md border border-line/60 px-1.5 py-0.5 text-[0.65rem] font-semibold text-dim"
                      >
                        missing CV
                      </span>
                    ) : null}
                    {issue.issue_date ? (
                      <span className={`shrink-0 ${mono}`}>{issue.issue_date}</span>
                    ) : null}
                    <span className="flex-1" />
                    {/* D79: a derived book's list is editable too — the first
                        remove copies the book and takes the issue out of the copy,
                        which is why the label does not promise anything about the
                        printed book. */}
                    <button
                      type="button"
                      data-remove-contents-issue={issue.canonical_issue_id}
                      aria-label={`Remove #${issue.number} from this book`}
                      disabled={busy}
                      onClick={() => void removeIssue(issue.canonical_issue_id)}
                      className="inline-grid size-10 place-items-center rounded text-muted transition-colors hover:text-rose-400 disabled:opacity-40"
                    >
                      <IoTrashOutline className="h-3.5 w-3.5" />
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ))
        )}

        <div data-add-issue className="mt-6">
          <label htmlFor="add-issue-filter" className="mb-2 block text-sm text-muted">
            Add a shelf issue
          </label>
          <input
            id="add-issue-filter"
            ref={addInput}
            value={needle}
            onChange={(event) => setNeedle(event.target.value)}
            placeholder="Series name or number"
            className={`${input} w-full sm:w-96`}
          />
          {needle.trim() && matches.length === 0 ? (
            <p className="mt-2 text-sm text-muted">
              {issues === null
                ? shelfError
                  ? `The shelf did not load: ${shelfError}. Type again to retry.`
                  : "Loading the shelf…"
                : "No shelf issue matches."}
            </p>
          ) : null}
          {/* D79: the matches are grouped by volume and ticked with checkboxes, so
              a whole run is one action. "Add all N from this volume" and "Add N
              selected" each send one batched POST; a single tick sends the same one
              request with one id in it. */}
          {groups.map((group) => (
            <div key={group.volume} data-pick-volume={group.volume} className="mt-3">
              <div className="mb-1 flex flex-wrap items-baseline justify-between gap-2">
                <p className={labelClass}>{group.volume}</p>
                <button
                  type="button"
                  data-add-volume={group.volume}
                  disabled={busy}
                  onClick={() =>
                    void addIssues(
                      group.issues.map((issue) => issue.canonical_issue_id),
                    )
                  }
                  className="px-1 text-sm text-muted transition-colors hover:text-accent disabled:opacity-40"
                >
                  Add all {group.issues.length} from this volume
                </button>
              </div>
              <ul className="list-none p-0">
                {group.issues.map((issue) => (
                  <li
                    key={issue.canonical_issue_id}
                    className="flex items-center gap-2.5 border-t border-line/60 py-1.5"
                  >
                    <input
                      type="checkbox"
                      data-pick-issue={issue.canonical_issue_id}
                      aria-label={`Select ${issue.series_name} #${issue.issue_number}`}
                      checked={picked.has(issue.canonical_issue_id)}
                      onChange={() => togglePicked(issue.canonical_issue_id)}
                      className="h-4 w-4 shrink-0 accent-accent"
                    />
                    <span className="flex-1 text-sm text-body">
                      {issue.series_name} #{displayNumber(issue.issue_number)}
                    </span>
                    <button
                      type="button"
                      data-add-contents-issue={issue.canonical_issue_id}
                      disabled={busy}
                      onClick={() => void addIssues([issue.canonical_issue_id])}
                      className={buttonSecondary}
                    >
                      Add
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ))}
          {picked.size > 0 ? (
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <button
                type="button"
                data-add-picked
                disabled={busy}
                onClick={() => void addIssues([...picked])}
                className={buttonSecondary}
              >
                Add {picked.size} selected
              </button>
              <button
                type="button"
                onClick={() => setPicked(new Set())}
                className="px-1 text-sm text-muted transition-colors hover:text-body"
              >
                Clear
              </button>
            </div>
          ) : null}
        </div>
      </section>

      {/* D60: mounted before it opens, so the panel has an exit to play. */}
      <ConfirmModal
        open={confirmDelete}
        title="Delete this book"
        message={`Delete “${contents.display_title}”? Its ${issuesLabel(
          contents.issue_count,
        )} stay on your shelf.`}
        confirmLabel="Delete"
        onCancel={() => setConfirmDelete(false)}
        onConfirm={() => void removeBook()}
      />
    </div>
  );
}
