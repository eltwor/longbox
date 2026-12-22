import { useEffect, useMemo, useRef, useState, type DragEvent } from "react";
import {
  IoAddOutline,
  IoAlbumsOutline,
  IoCheckmarkOutline,
  IoChevronDownOutline,
  IoChevronUpOutline,
  IoCloseOutline,
  IoReorderThreeOutline,
  IoReorderTwoOutline,
} from "react-icons/io5";

import {
  type GalleryList,
  type ListDetail,
  type ListIssue,
} from "./api";
import { ActionsMenu, useIsSheet, type ActionItem } from "./components/ui/ActionsMenu";
import { Collapse, CollapseChevron } from "./components/ui/Collapse";
import { EntityLink, issueHref, volumeHref } from "./components/ui/EntityLink";
import { EmptyState } from "./components/ui/EmptyState";
import { IssuePill } from "./components/ui/IssuePill";
import { MasterDetail, MasterRow } from "./components/ui/MasterDetail";
import { OverflowMenu } from "./components/ui/OverflowMenu";
import {
  buttonIcon,
  buttonPrimary,
  buttonSecondary,
  input,
  mono,
  monoMuted,
} from "./components/ui/kit";
import {
  type ListRun,
  type RunPlacement,
  blockMeta,
  groupOptions,
  insertionAt,
  listMeta,
  listRowMeta,
  listRuns,
  moveRunTo,
  volumeBlocks,
} from "./lib/lists";
import { selectionKey } from "./lib/editions";
import { pluralise } from "./lib/text";
import { CoverThumb } from "./components/ui/CoverThumb";

/**
 * D150: the Library's Lists tab as master–detail (DESIGN.md pattern 5).
 *
 * The left pane is the lists; the right pane is one list's contents as **run rows** —
 * consecutive entries of one volume, in position order, drawn as a row with the
 * volume's name and one mono line. A reading list is built across volumes, so a flat
 * table of forty issues says nothing about the order the reader composed; the runs say
 * it in four lines and open to the pills inside.
 *
 * Three things this pane owns, and one it refuses to:
 *
 * - **The reorder is optimistic.** A move applies the new order locally, sends one
 *   `PUT /lists/{id}/order`, and puts the old order back if the server refuses — the
 *   answer, never a locally counted position, is what the pane settles on.
 * - **Moving a run moves its issues together**, and their internal order is preserved:
 *   a run is a block of the order, so `#1–#6` stays `#1–#6` when it moves down.
 * - **The overflow menu is the chrome.** Rename and delete live behind `⋯` (pattern 9);
 *   the header carries the name, the mono count and the primary Add. Delete asks
 *   through the page's `ConfirmModal` — the add flow (D151) is the other dialog.
 *
 * D224 gives the pane the owner's "quiet reading, one Edit mode": a list at rest is a
 * flow of pills, each with its read circle (`IssuePill`), and one labelled Edit toggle
 * turns the pane into the edit surface — ticks, remove-X, the group field, the drag
 * grips. Nothing destructive or structural is drawn outside Edit, and a run's own
 * reorder lives behind the grip plus the arrows (which is the only reorder a touch
 * screen has). Per-issue arrows are gone by the owner's ruling: an issue row in Edit is
 * tick, pill and remove, nothing else.
 *
 * Below `md` it is one pane at a time: the list, then the detail with `← Lists` back.
 * The open list lives in the URL, so a phone's Back button walks the panes.
 */
export function ListsPane({
  lists,
  name,
  onName,
  onCreate,
  createBusy,
  createError,
  openId,
  onOpen,
  onBack,
  detail,
  busy,
  onAdd,
  onRename,
  onDelete,
  onRemove,
  onReorder,
  onGroupCreate,
  onGroupRename,
  onGroupUngroup,
  onGroupMove,
  onGroupDelete,
  onMarkRead,
  onMarkUnread,
}: {
  lists: GalleryList[];
  name: string;
  onName: (value: string) => void;
  onCreate: () => void;
  createBusy: boolean;
  /** The 409 the inline input shows, or null. */
  createError: string | null;
  openId: number | null;
  onOpen: (id: number) => void;
  onBack: () => void;
  detail: ListDetail | null;
  busy: boolean;
  /** Open the add flow (D151's two-step modal; D150 keeps the D139 pane behind it). */
  onAdd: () => void;
  /** Rename through `PATCH /lists/{id}`; false when the server refused (409/422). */
  onRename: (name: string) => Promise<boolean>;
  onDelete: () => void;
  onRemove: (ids: number[]) => Promise<boolean>;
  /** One `PUT /lists/{id}/order`; false when the server refused. */
  onReorder: (ids: number[]) => Promise<boolean>;
  /** D210: open a named block over these entries; false when the name is taken. */
  onGroupCreate: (issueIds: number[], name: string) => Promise<boolean>;
  /** D210: rename a block; false when the name is taken. */
  onGroupRename: (groupId: number, name: string) => Promise<boolean>;
  /** D210: take these entries out of their group, keeping them on the list. */
  onGroupUngroup: (issueIds: number[]) => Promise<boolean>;
  /** D210b: file these entries under an existing group. */
  onGroupMove: (groupId: number, issueIds: number[]) => Promise<boolean>;
  /** D210: delete a block, keeping every entry it held. */
  onGroupDelete: (groupId: number) => Promise<boolean>;
  /** D224: the read circle's write — `PUT /issues/{id}/read`; false on refusal. */
  onMarkRead?: (issueId: number) => Promise<boolean>;
  /** D224: and its undo — `DELETE /issues/{id}/read`; false on refusal. */
  onMarkUnread?: (issueId: number) => Promise<boolean>;
}) {
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set());
  // D156: a run's body stays mounted from its first open, exactly as VolumeGroupRow's
  // does — `Collapse` keeps what it is given while it shuts, and a list nobody opened
  // ships no pills. A ref, because the answer has to be true in the render that opens.
  const everOpened = useRef<Set<string>>(new Set());
  // D224: one mode, and it is named for what it is — a list being *edited*, not one
  // being reordered. The attribute on the toggle stays `data-list-reorder-toggle`.
  const [editing, setEditing] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [renameTerm, setRenameTerm] = useState("");
  //: The optimistic order, or null when the pane is showing the server's.
  const [order, setOrder] = useState<ListIssue[] | null>(null);
  //: The row whose last move was refused: the rollback is visible, not silent.
  const [refused, setRefused] = useState<string | null>(null);
  //: D215: the run in the air, by index, and where it would land if it were let go.
  const [dragging, setDragging] = useState<number | null>(null);
  const [dropAt, setDropAt] = useState<{ index: number; placement: RunPlacement } | null>(
    null,
  );
  //: D224: the read marks this pane has written since the server last answered, and
  //: the one whose write was refused. `readNow` masks `detail.issues` so a press is
  //: instant and the server's answer replaces it on the next refetch.
  const [readNow, setReadNow] = useState<Map<number, boolean>>(() => new Map());
  const [readFailed, setReadFailed] = useState<number | null>(null);
  const readBusy = useRef<Set<number>>(new Set());
  // D224: below `md` a run's actions live in one sheet; from `md` up they are inline.
  // jsdom has no matchMedia, so a test always sees the desktop answer.
  const sheet = useIsSheet();

  const issues = order ?? detail?.issues ?? [];
  const shown = useMemo(
    () =>
      issues.map((issue) =>
        readNow.has(issue.canonical_issue_id)
          ? { ...issue, read: readNow.get(issue.canonical_issue_id)! }
          : issue,
      ),
    [issues, readNow],
  );
  const runs = useMemo(() => listRuns(shown), [shown]);
  const readCount = shown.filter((issue) => issue.read).length;

  // D210: the run whose name is being edited. The editor is inline, like the list's own
  // rename, because a group is one field — DESIGN.md's rule that a dialog holds one
  // decision, and one field is not enough to need one.
  const [groupEdit, setGroupEdit] = useState<{
    runKey: string;
    groupId: number | null;
    name: string;
    issueIds: number[];
  } | null>(null);
  const [groupError, setGroupError] = useState<string | null>(null);
  const [groupBusy, setGroupBusy] = useState(false);
  // D210b: the entries ticked in Edit mode, and the block they are about to become.
  //
  // The owner's case needs *selection*, not a per-row control: the Green Lantern block in
  // his Crisis Era list is ten consecutive runs of ten different series, so naming one run
  // an omnibus was the wrong gesture — the block is made of scattered runs, and only a
  // selection can name them all at once.
  const [selected, setSelected] = useState<Set<number>>(() => new Set());
  const [bulkName, setBulkName] = useState("");
  const [bulkBusy, setBulkBusy] = useState(false);

  // A different list opens collapsed, out of Edit mode, showing the server's order.
  // Only the id, never `issues`: a move refetches the list, and a pane that fell out of
  // Edit mode on every move would make reordering a list of runs one step per click.
  useEffect(() => {
    setOrder(null);
    setExpanded(new Set());
    setEditing(false);
    setRenaming(false);
    setSelected(new Set());
    setGroupEdit(null);
    setGroupError(null);
    setBulkName("");
    setDragging(null);
    setDropAt(null);
    setReadNow(new Map());
    setReadFailed(null);
  }, [detail?.id]);

  // D210b: a selection is a statement about an edit in progress, so leaving Edit mode
  // drops it — the ticks are not drawn any more, and a bar operating on entries a reader
  // can no longer see would be acting on hidden state.
  useEffect(() => {
    if (editing) return;
    setSelected(new Set());
    setGroupEdit(null);
    setGroupError(null);
    setBulkName("");
    setDragging(null);
    setDropAt(null);
  }, [editing]);

  // The server's answer is the truth: when it lands, the optimistic copies go — the
  // order and the read marks alike.
  useEffect(() => {
    setOrder(null);
    setReadNow(new Map());
    setReadFailed(null);
  }, [detail?.issues]);

  async function saveRename() {
    const term = renameTerm.trim();
    if (!term) return;
    if (await onRename(term)) setRenaming(false);
  }

  function toggleRun(key: string) {
    setExpanded((previous) => {
      const next = new Set(previous);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  /** Apply a new order optimistically, then settle on the server's answer. */
  async function commit(next: ListIssue[], key: string) {
    if (busy) return;
    const previous = issues;
    setOrder(next);
    if (await onReorder(next.map((issue) => issue.canonical_issue_id))) {
      // The page has stored the server's order; dropping the local copy shows it.
      setOrder(null);
      return;
    }
    setOrder(previous);
    setRefused(key);
    window.setTimeout(() => setRefused(null), 600);
  }

  /**
   * One run, one step: the block moves whole, and keeps its internal order.
   *
   * D215: the array is `moveRunTo`'s, the same call a drop makes — a step down is "drop
   * after the run below", a step up is "drop before the run above", so the arrows and the
   * drag cannot drift apart.
   */
  function moveRun(index: number, direction: -1 | 1) {
    const run = runs[index];
    if (!run) return;
    const next = moveRunTo(
      issues,
      runs,
      index,
      index + direction,
      direction === 1 ? "after" : "before",
    );
    if (next === null) return;
    void commit(next, run.key);
  }

  /**
   * D224: one issue's read mark, optimistically.
   *
   * The circle is drawn on a surface the reader is *reading*, so a press has to land
   * before the round trip: the pane masks the entry, sends one write, and — when the
   * server refuses — drops the mask and flashes the ring rose for one `slow` beat, which
   * is DESIGN.md's failure feedback for a control that is not a page. A second press
   * while the first is in the air is ignored rather than disabled, so the control never
   * leaves the tab order under the reader's finger.
   */
  async function setRead(issue: ListIssue, next: boolean): Promise<boolean> {
    const id = issue.canonical_issue_id;
    const write = next ? onMarkRead : onMarkUnread;
    if (!write || readBusy.current.has(id)) return false;
    readBusy.current.add(id);
    setReadNow((previous) => new Map(previous).set(id, next));
    let ok = false;
    try {
      ok = await write(id);
    } finally {
      readBusy.current.delete(id);
    }
    if (ok) return true;
    setReadNow((previous) => {
      const rolled = new Map(previous);
      rolled.delete(id);
      return rolled;
    });
    setReadFailed(id);
    window.setTimeout(() => setReadFailed(null), 600);
    return false;
  }

  /** D215: pick a run up. Outside Edit mode a row is a link and a fold, never cargo. */
  function startDrag(event: DragEvent<HTMLElement>, index: number) {
    if (!editing || busy) {
      event.preventDefault();
      return;
    }
    // Firefox only starts a drag once something is on the transfer, and the index keeps
    // a second pane's own drag from being read as this one's.
    const transfer = event.dataTransfer;
    if (transfer) {
      transfer.setData("text/plain", String(index));
      transfer.effectAllowed = "move";
    }
    setDragging(index);
    setDropAt(null);
  }

  /**
   * D215: which gap the pointer is over, while it is over a row.
   *
   * Every row accepts the drag (`preventDefault`) so the pointer never shows a "no drop"
   * cursor between two valid places to put a run.
   */
  function dragOverRun(event: DragEvent<HTMLElement>, index: number) {
    if (!editing || dragging === null) return;
    event.preventDefault();
    const transfer = event.dataTransfer;
    if (transfer) transfer.dropEffect = "move";
    const placement = insertionAt(
      event.clientY,
      event.currentTarget.getBoundingClientRect(),
    );
    setDropAt((previous) =>
      previous !== null && previous.index === index && previous.placement === placement
        ? previous
        : { index, placement },
    );
  }

  function endDrag() {
    setDragging(null);
    setDropAt(null);
  }

  /** D215: the drop is the move — one helper, one commit, the same as a click. */
  function dropRun(event: DragEvent<HTMLElement>, index: number) {
    if (!editing || dragging === null) return;
    event.preventDefault();
    const from = dragging;
    const run = runs[from];
    // The line the reader can see is the answer, not a second guess from the pointer.
    const placement =
      dropAt !== null && dropAt.index === index
        ? dropAt.placement
        : insertionAt(event.clientY, event.currentTarget.getBoundingClientRect());
    endDrag();
    const next = moveRunTo(issues, runs, from, index, placement);
    if (next === null || !run) return;
    void commit(next, run.key);
  }

  /** D210: open the inline editor for a run — a new name, or the one it already has. */
  function openGroup(run: ListRun) {
    setGroupEdit({
      runKey: run.key,
      groupId: run.groupId,
      name: run.groupName ?? run.seriesName,
      issueIds: run.entries.map((entry) => entry.canonical_issue_id),
    });
    setGroupError(null);
  }

  function closeGroup() {
    setGroupEdit(null);
    setGroupError(null);
  }

  async function saveGroup() {
    if (!groupEdit) return;
    const name = groupEdit.name.trim();
    if (!name) {
      setGroupError("A group needs a name.");
      return;
    }
    setGroupBusy(true);
    try {
      const stored =
        groupEdit.groupId === null
          ? await onGroupCreate(groupEdit.issueIds, name)
          : await onGroupRename(groupEdit.groupId, name);
      if (stored) closeGroup();
      else setGroupError("That name is already used in this list.");
    } finally {
      setGroupBusy(false);
    }
  }

  async function ungroup() {
    if (!groupEdit) return;
    setGroupBusy(true);
    try {
      if (await onGroupUngroup(groupEdit.issueIds)) closeGroup();
      else setGroupError("The group could not be opened.");
    } finally {
      setGroupBusy(false);
    }
  }

  async function dissolve() {
    if (!groupEdit || groupEdit.groupId === null) return;
    setGroupBusy(true);
    try {
      if (await onGroupDelete(groupEdit.groupId)) closeGroup();
      else setGroupError("The group could not be deleted.");
    } finally {
      setGroupBusy(false);
    }
  }

  /** D210b: tick or untick one run — the whole run, or one entry inside it. */
  function toggleSelected(ids: number[]) {
    setSelected((previous) => {
      const next = new Set(previous);
      const all = ids.every((id) => next.has(id));
      for (const id of ids) {
        if (all) next.delete(id);
        else next.add(id);
      }
      return next;
    });
  }

  /** D210b: the runs the current selection touches, which is what the bar names. */
  const selectedRuns = runs.filter((run) =>
    run.entries.some((entry) => selected.has(entry.canonical_issue_id)),
  );

  /** D224: the group the typed name already belongs to, if any. */
  const pickedGroup = !detail
    ? undefined
    : groupOptions(detail.groups).find(
        (group) =>
          group.name.trim().toLocaleLowerCase() === bulkName.trim().toLocaleLowerCase(),
      );

  /**
   * D210b + D224: name the selection as one block — or file it under one that exists.
   *
   * The owner's gesture, now on one field: tick the ten Green Lantern runs, type "Green
   * Lantern Omnibus", press Group — or type the name of a block the list already holds
   * and press the same button to file the ticks into it. One input, one button, two
   * doors, and the server is still the one that decides whether the name was free.
   */
  async function groupSelection() {
    if (selected.size === 0) return;
    const written = bulkName.trim();
    if (!written) return;
    const ids = [...selected];
    setBulkBusy(true);
    try {
      const done = pickedGroup
        ? await onGroupMove(pickedGroup.id, ids)
        : await onGroupCreate(ids, written);
      if (done) {
        setSelected(new Set());
        setBulkName("");
      } else {
        setGroupError(
          pickedGroup
            ? "That group no longer exists."
            : "A group needs a name this list does not already use.",
        );
      }
    } finally {
      setBulkBusy(false);
    }
  }

  /**
   * D210b: move the selected entries out of their groups, keeping every one on the list.
   *
   * This is the correction for a block that was drawn too wide: a reader who grouped an
   * omnibus and then wants part of it loose again ungroups the selection rather than
   * deleting the group and losing all of it.
   */
  async function ungroupSelection() {
    if (selected.size === 0) return;
    setBulkBusy(true);
    try {
      if (await onGroupUngroup([...selected])) {
        setSelected(new Set());
        setBulkName("");
      } else {
        setGroupError("The selection could not be ungrouped.");
      }
    } finally {
      setBulkBusy(false);
    }
  }

  const rows = (
    <>
      <div className="px-1 pb-2">
        {/* D155: the owner read the input and its button as two controls stacked. One
            row: the field, then its "+" beside it. */}
        <div className="flex items-center gap-1.5">
        <input
          type="text"
          value={name}
          onChange={(event) => onName(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") onCreate();
          }}
          placeholder="New list name"
          aria-label="New list name"
          className={`${input} h-9 min-w-0 flex-1`}
        />
        <button
          type="button"
          data-list-create
          aria-label="New list"
          title="New list"
          disabled={!name.trim() || createBusy}
          onClick={onCreate}
          className={`${buttonSecondary} h-9 w-9 shrink-0 justify-center px-0`}
        >
          {createBusy ? (
            <span aria-hidden="true" className="text-xs">
              …
            </span>
          ) : (
            <IoAddOutline aria-hidden className="h-4 w-4" />
          )}
        </button>
        </div>
        {createError ? (
          <p data-list-create-error role="alert" className="mt-1.5 text-xs text-rose-400">
            {createError}
          </p>
        ) : null}
      </div>
      {lists.length === 0 ? (
        <p className="px-2.5 py-2 text-sm text-muted">No lists yet.</p>
      ) : (
        <ul className="list-none p-0">
          {lists.map((list) => (
            <li key={list.id} data-list-row={list.id}>
              <MasterRow
                name={list.name}
                meta={listRowMeta(list.read_count, list.issue_count)}
                active={list.id === openId}
                onSelect={() => onOpen(list.id)}
              />
            </li>
          ))}
        </ul>
      )}
    </>
  );

  const header = !detail ? null : renaming ? (
    <div data-list-header className="mb-4 flex flex-wrap items-center gap-2">
      <input
        type="text"
        value={renameTerm}
        data-list-rename-input
        aria-label="New name"
        onChange={(event) => setRenameTerm(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter") void saveRename();
          if (event.key === "Escape") setRenaming(false);
        }}
        className={`${input} h-9 w-full sm:w-64`}
      />
      <button type="button" onClick={() => void saveRename()} className={`${buttonSecondary} h-9`}>
        Save
      </button>
      <button
        type="button"
        onClick={() => setRenaming(false)}
        className={`${buttonSecondary} h-9`}
      >
        Cancel
      </button>
    </div>
  ) : (
    <div data-list-header className="mb-4">
      <div className="flex flex-wrap items-start gap-x-3 gap-y-2 max-[48rem]:flex-col">
        <div className="min-w-0 flex-1">
          <h2 className="[overflow-wrap:anywhere] font-display text-2xl leading-tight text-body">
            {detail.name}
          </h2>
          <p data-list-meta className={`mt-1 ${mono}`}>
            {listMeta(issues.length, readCount)}
          </p>
        </div>
        {/* D155: at 390px the action row cut the list name off, so below md it takes
            its own line under the title and the meta.
            D224: three controls, and the middle one says which mode the pane is in —
            "Edit" while the reader is reading, "Done" once the ticks are out. */}
        <div className="flex shrink-0 items-center gap-2 max-[48rem]:w-full">
          <button
            type="button"
            data-list-add-toggle
            data-icon="add"
            aria-label="Add issues"
            title="Add issues"
            onClick={onAdd}
            className={`${buttonPrimary} inline-flex h-10 items-center gap-1.5 max-[48rem]:w-10 max-[48rem]:justify-center max-[48rem]:px-0`}
          >
            <IoAddOutline aria-hidden className="h-4 w-4" />
            <span className="hidden md:inline">Add issues</span>
          </button>
          <button
            type="button"
            data-list-reorder-toggle
            aria-pressed={editing}
            aria-label={editing ? "Done" : "Edit"}
            title={editing ? "Done" : "Edit list"}
            onClick={() => setEditing((open) => !open)}
            className={`${buttonSecondary} inline-flex h-10 items-center gap-1.5 max-[48rem]:w-10 max-[48rem]:justify-center max-[48rem]:px-0 ${
              editing ? "border-accent text-accent-soft" : ""
            }`}
          >
            {editing ? (
              <IoCheckmarkOutline aria-hidden className="h-4 w-4" />
            ) : (
              <IoReorderThreeOutline aria-hidden className="h-4 w-4" />
            )}
            <span className="hidden md:inline">{editing ? "Done" : "Edit"}</span>
          </button>
          <span data-list-overflow className="inline-flex">
            <OverflowMenu
              label={`More actions for ${detail.name}`}
              items={[
                {
                  label: "Rename",
                  onSelect: () => {
                    setRenameTerm(detail.name);
                    setRenaming(true);
                  },
                },
                { label: "Delete list", danger: true, onSelect: onDelete },
              ]}
            />
          </span>
        </div>
      </div>
      {issues.length > 0 && (
        <div aria-hidden="true" className="mt-4 h-1 overflow-hidden rounded-full bg-raised">
          <div className="h-full bg-accent" style={{ width: `${100 * readCount / issues.length}%` }} />
        </div>
      )}
      {editing ? (
        <p data-list-edit-hint className={`mt-2 ${monoMuted}`}>
          Drag a run by its grip, or use its arrows, to change the order. Tick issues to
          name them one group.
        </p>
      ) : null}
    </div>
  );

  // D210b + D224: the selection bar. Only in Edit mode, and only once something is
  // ticked — a bar that states an empty selection is a paragraph about a gesture nobody
  // made. One field names a new block or files the ticks under one the list already
  // holds; the datalist is every name that exists, so the second door is discoverable.
  const selectionBar = !detail || !editing || selected.size === 0 ? null : (
    <div
      data-list-selection-bar
      className="mb-2 rounded-lg border border-line-soft bg-surface p-2.5"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span data-list-selected-count className={mono}>
          {`${pluralise(selected.size, "issue")} selected in ${pluralise(
            selectedRuns.length,
            "run",
          )}`}
        </span>
        <button
          type="button"
          data-list-selection-clear
          disabled={bulkBusy}
          onClick={() => setSelected(new Set())}
          className="px-1 text-xs text-muted transition-colors hover:text-body"
        >
          Clear
        </button>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <label className="flex min-w-0 flex-1 flex-col gap-1 text-xs text-muted">
          Group
          <input
            type="text"
            value={bulkName}
            data-list-group-name
            aria-label="Group name"
            list="list-group-names"
            placeholder="Green Lantern Omnibus"
            onChange={(event) => setBulkName(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") void groupSelection();
            }}
            className={`${input} h-9 w-full`}
          />
        </label>
        <datalist id="list-group-names">
          {groupOptions(detail.groups).map((group) => (
            <option key={group.id} value={group.name} />
          ))}
        </datalist>
        <button
          type="button"
          data-list-group-selection
          disabled={bulkBusy || !bulkName.trim()}
          onClick={() => void groupSelection()}
          className={`${buttonPrimary} h-9 max-[48rem]:w-full`}
        >
          {pickedGroup ? "Add to group" : "Group selected"}
        </button>
        {selectedRuns.some((run) => run.groupId !== null) ? (
          <button
            type="button"
            data-list-ungroup-selection
            disabled={bulkBusy}
            onClick={() => void ungroupSelection()}
            className={`${buttonSecondary} h-9 max-[48rem]:w-full`}
          >
            Ungroup selected
          </button>
        ) : null}
      </div>
      {groupError && !groupEdit ? (
        <p
          data-list-selection-error
          role="alert"
          className="mt-1.5 text-xs text-rose-400"
        >
          {groupError}
        </p>
      ) : null}
    </div>
  );

  /**
   * D224: one issue as a pill — the reading shape.
   *
   * It is `IssuePill` and nothing else: the circle is the read mark, the number is the
   * door, and the wrapper's `data-list-issue` is the same hook the edit rows carry, so a
   * pin can count a run's entries in either mode. `ListIssue` has no off-shelf state, so
   * the pill is read or unread and never outlined.
   */
  function pillUnit(issue: ListIssue) {
    return (
      <IssuePill
        key={issue.canonical_issue_id}
        issueId={issue.canonical_issue_id}
        number={issue.issue_number}
        state={issue.read ? "read" : "unread"}
        name={issue.series_name}
        link={{ href: issueHref(issue.canonical_issue_id) }}
        title={issue.series_name}
        attrs={{
          "data-issue-pill": "true",
          "data-issue-number": issue.issue_number,
          "data-pill-state": issue.read ? "read" : "unread",
        }}
        unitAttrs={{ "data-list-issue": String(issue.canonical_issue_id) }}
        onMarkRead={
          onMarkRead === undefined
            ? undefined
            : async (id) => {
                const entry = issues.find((candidate) => candidate.canonical_issue_id === id);
                return entry ? setRead(entry, true) : false;
              }
        }
        onMarkUnread={
          onMarkUnread === undefined
            ? undefined
            : async (id) => {
                const entry = issues.find((candidate) => candidate.canonical_issue_id === id);
                return entry ? setRead(entry, false) : false;
              }
        }
        failed={readFailed === issue.canonical_issue_id}
      />
    );
  }

  /**
   * D224: one entry's row inside a run, in Edit mode — tick, pill, remove.
   *
   * The owner's correction to the redesign: an issue is not reordered by hand any more,
   * so the two arrows D210c drew beside it are gone. What is left is the whole of what an
   * entry needs while a list is being edited — take it into a selection, open it, take it
   * off the list — and the run above it is what the arrows and the grip move.
   */
  function editRow(issue: ListIssue) {
    return (
      <li
        key={issue.canonical_issue_id}
        data-list-issue={issue.canonical_issue_id}
        className="flex min-h-10 items-center gap-2 py-0.5"
      >
        {/* D210b: the tick that makes an issue part of a selection. It sits before the
            pill so the pill stays the issue's door — an issue is selected, not opened, by
            editing its list. */}
        <input
          type="checkbox"
          data-list-issue-select={issue.canonical_issue_id}
          aria-label={`Select ${issue.series_name} #${issue.issue_number}`}
          checked={selected.has(issue.canonical_issue_id)}
          onChange={() => toggleSelected([issue.canonical_issue_id])}
          className="h-4 w-4 shrink-0"
        />
        {/* The pill without a circle: an edit row is not where a read mark is written,
            and a chip that reserved the circle's padding would carry a hole. */}
        <IssuePill
          issueId={issue.canonical_issue_id}
          number={issue.issue_number}
          state={issue.read ? "read" : "unread"}
          name={issue.series_name}
          link={{ href: issueHref(issue.canonical_issue_id) }}
          title={issue.series_name}
          attrs={{
            "data-issue-pill": "true",
            "data-issue-number": issue.issue_number,
            "data-pill-state": issue.read ? "read" : "unread",
          }}
        />
        <span className="min-w-0 flex-1" />
        <button
          type="button"
          data-remove-from-list={issue.canonical_issue_id}
          data-icon="close"
          aria-label={`Remove ${issue.series_name} #${issue.issue_number}`}
          disabled={busy}
          onClick={() => void onRemove([issue.canonical_issue_id])}
          className={`${buttonIcon} h-9 w-9`}
        >
          <IoCloseOutline aria-hidden className="h-4 w-4" />
        </button>
      </li>
    );
  }

  const runsList = !detail ? null : runs.length === 0 ? (
    <EmptyState
      action={
        <button type="button" onClick={onAdd} className={buttonSecondary}>
          Add issues
        </button>
      }
    >
      This list is still empty.
    </EmptyState>
  ) : (
    <ul data-list-runs className="list-none p-0">
      {runs.map((run, index) => {
        const open = expanded.has(run.key);
        if (open) everOpened.current.add(run.key);
        const body = everOpened.current.has(run.key);
        const bodyId = `list-run-body-${run.key}`;
        const label = `${run.seriesName} ${run.label}`;
        const landing = editing && dropAt !== null && dropAt.index === index;
        // D224: below `md` a phone row has one primary action and the rest in a menu, so
        // the run's arrows, its group editor and its remove live in one sheet. From `md`
        // up the same items are inline buttons, where there is room for them.
        const runItems: ActionItem[] = [
          {
            label: "Move up",
            icon: IoChevronUpOutline,
            disabled: busy || index === 0,
            onSelect: () => moveRun(index, -1),
          },
          {
            label: "Move down",
            icon: IoChevronDownOutline,
            disabled: busy || index === runs.length - 1,
            onSelect: () => moveRun(index, 1),
          },
          ...(run.groupId === null
            ? []
            : [
                {
                  label: "Edit group",
                  icon: IoAlbumsOutline,
                  onSelect: () => openGroup(run),
                },
              ]),
          {
            label: "Remove from list",
            icon: IoCloseOutline,
            danger: true,
            disabled: busy,
            onSelect: () =>
              void onRemove(run.entries.map((entry) => entry.canonical_issue_id)),
          },
        ];
        return (
          <li
            key={run.key}
            data-list-run={run.key}
            data-run-refused={refused === run.key ? "true" : undefined}
            data-dragging={editing && dragging === index ? "true" : undefined}
            onDragOver={(event) => dragOverRun(event, index)}
            onDrop={(event) => dropRun(event, index)}
            className="relative border-t border-line-soft first:border-t-0"
          >
            {/* D215: the insertion line. It is always in the tree in Edit mode and
                only ever changes opacity, so a drag across a list is one colour move per
                row rather than a node appearing (DESIGN.md's motion rules: opacity at
                `fast`, `ease-out`, one declaration). `top-0` is the gap above this row,
                `bottom-0` the gap below it. */}
            {editing ? (
              <span
                aria-hidden="true"
                data-list-drop-line
                data-state={landing ? dropAt.placement : "idle"}
                className={`pointer-events-none absolute inset-x-0 z-10 h-0.5 bg-accent transition-opacity duration-fast ease-out ${
                  landing
                    ? `opacity-100 ${dropAt.placement === "before" ? "top-0" : "bottom-0"}`
                    : "top-0 opacity-0"
                }`}
              />
            ) : null}
            <div
              data-list-run-row={run.key}
              // D215: the row is the handle, and only while editing. A run's own body
              // is not draggable — the pills inside stay the issues' doors.
              draggable={editing || undefined}
              onDragStart={(event) => startDrag(event, index)}
              onDragEnd={endDrag}
              className={`flex min-h-10 items-center gap-3 py-3 transition-opacity duration-fast ease-out ${
                dragging === index ? "opacity-45" : ""
              }`}
            >
              {/* D224: the grip. It is the whole row's marker that the row is cargo —
                  the row itself is the handle, so nothing here is a second target. */}
              {editing ? (
                <IoReorderTwoOutline
                  aria-hidden="true"
                  data-list-run-grip={run.key}
                  className="h-5 w-5 shrink-0 text-dim"
                />
              ) : null}
              {/* D210b: the run's own tick — one click selects the whole run, which is
                  how a block of ten series is gathered without opening ten folds. */}
              {editing ? (
                <input
                  type="checkbox"
                  data-list-run-select={run.key}
                  aria-label={`Select all of ${label}`}
                  checked={run.entries.every((entry) =>
                    selected.has(entry.canonical_issue_id),
                  )}
                  onChange={() =>
                    toggleSelected(run.entries.map((entry) => entry.canonical_issue_id))
                  }
                  className="h-4 w-4 shrink-0"
                />
              ) : null}
              <CoverThumb large={!editing} cover={run.coverUrl} name={run.groupName ?? run.seriesName} />
              <span className="min-w-0 flex-1">
                {/* D155: the run's volume title is a link. The row used to be one
                    button, so the name could be neither a link nor anything else; the
                    fold is its own control now and keeps the "Show/Hide the issues in
                    ..." name the pins and a screen reader read.
                    D210: a grouped run prints the group's name instead of the volume's
                    — "Green Lantern Omnibus", not "Green Lantern" — because the block is
                    the book the reader named, and the volume names live on the pills
                    inside it.
                    D214: a block made from a book *is* that book, so its title opens it —
                    the same `#/editions?ed=<id>` the Editions pane answers and the same
                    link the volume row below draws. A block the reader named by hand has
                    no book behind it and stays text: a group is not always a book. */}
                {run.groupId !== null ? (
                  <span
                    data-list-run-group={run.groupId}
                    className="flex min-w-0 items-baseline gap-1.5"
                  >
                    {run.groupEditionId !== null ? (
                      <EntityLink
                        link={{
                          href: `#/editions?ed=${selectionKey("edition", run.groupEditionId)}`,
                        }}
                        data-list-run-title
                        className="block [overflow-wrap:anywhere] text-sm text-body transition-colors hover:text-accent hover:underline hover:underline-offset-4"
                      >
                        {run.groupName}
                      </EntityLink>
                    ) : (
                      <span
                        data-list-run-title
                        className="block [overflow-wrap:anywhere] text-sm font-medium text-body"
                      >
                        {run.groupName}
                      </span>
                    )}
                  </span>
                ) : run.seriesId === null ? (
                  <span className="block [overflow-wrap:anywhere] text-sm text-body">{run.seriesName}</span>
                ) : (
                  <EntityLink
                    link={{ href: volumeHref(run.seriesId) }}
                    data-list-run-title
                    className="block [overflow-wrap:anywhere] text-sm text-body transition-colors hover:text-accent hover:underline hover:underline-offset-4"
                  >
                    {run.seriesName}
                  </EntityLink>
                )}
                {/* D224: one mono meta line, the way the header states a list: what the
                    row holds, then how much of it is read. */}
                <span className={`mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 ${mono}`}>
                  {run.spansVolumes ? (
                    <>
                      <span data-list-run-spans>
                        {pluralise(
                          new Set(run.entries.map((entry) => entry.series_name)).size,
                          "volume",
                        )}
                      </span>
                      <span aria-hidden="true" className="text-dim">
                        ·
                      </span>
                    </>
                  ) : null}
                  <span data-list-run-label>
                    {run.groupId === null
                      ? run.label
                      : pluralise(run.entries.length, "issue")}
                  </span>
                  <span aria-hidden="true" className="text-dim">
                    ·
                  </span>
                  <span data-list-run-read className="truncate">
                    {run.readCount} / {run.entries.length} read
                  </span>
                </span>
              </span>
              {/* D156: the fold is the shared control, so the row and its marker
                  move on the app's own clocks instead of a bare 150ms flip.
                  D224: bare — a chevron and nothing else, at both widths and in both
                  modes, because folding a run is reading, not editing. */}
              <button
                type="button"
                data-list-run-expand={run.key}
                aria-expanded={open}
                aria-controls={bodyId}
                aria-label={`${open ? "Hide" : "Show"} the issues in ${label}`}
                onClick={() => toggleRun(run.key)}
                className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-md text-muted transition-colors hover:text-body"
              >
                <CollapseChevron open={open} />
              </button>
              {editing ? (
                sheet ? (
                  <ActionsMenu
                    label={`More actions for ${label}`}
                    items={runItems}
                  />
                ) : (
                  <span
                    data-list-run-actions
                    className="flex shrink-0 items-center gap-1.5"
                  >
                    {/* D224: the group control is grouped runs only. An ungrouped run is
                        not an omnibus, and naming one was the gesture D210b replaced with
                        the selection — so this button opens the block's own editor and
                        never ticks a row. */}
                    {run.groupId === null ? null : (
                      <button
                        type="button"
                        data-list-run-group-toggle={run.key}
                        data-icon="group"
                        aria-label={`Edit the group ${run.groupName}`}
                        disabled={busy || groupBusy}
                        onClick={() => openGroup(run)}
                        className={`${buttonIcon} h-9 w-9`}
                      >
                        <IoAlbumsOutline aria-hidden className="h-4 w-4" />
                      </button>
                    )}
                    <button
                      type="button"
                      data-list-run-up={run.key}
                      aria-label={`Move ${label} up`}
                      disabled={busy || index === 0}
                      onClick={() => moveRun(index, -1)}
                      className={`${buttonIcon} h-9 w-9`}
                    >
                      <IoChevronUpOutline aria-hidden className="h-4 w-4" />
                    </button>
                    <button
                      type="button"
                      data-list-run-down={run.key}
                      aria-label={`Move ${label} down`}
                      disabled={busy || index === runs.length - 1}
                      onClick={() => moveRun(index, 1)}
                      className={`${buttonIcon} h-9 w-9`}
                    >
                      <IoChevronDownOutline aria-hidden className="h-4 w-4" />
                    </button>
                    <button
                      type="button"
                      data-list-run-remove={run.key}
                      data-icon="close"
                      aria-label={`Remove ${label} from ${detail.name}`}
                      disabled={busy}
                      onClick={() =>
                        void onRemove(run.entries.map((entry) => entry.canonical_issue_id))
                      }
                      className={`${buttonIcon} h-9 w-9`}
                    >
                      <IoCloseOutline aria-hidden className="h-4 w-4" />
                    </button>
                  </span>
                )
              ) : null}
            </div>
            {groupEdit !== null && groupEdit.runKey === run.key ? (
              <div
                data-list-group-editor={run.key}
                className="mb-2 rounded-lg border border-line-soft bg-base p-2.5"
              >
                <label className="flex flex-col gap-1 text-xs text-muted">
                  Group name
                  <input
                    type="text"
                    value={groupEdit.name}
                    data-list-group-input
                    aria-label="Group name"
                    autoFocus
                    onChange={(event) =>
                      setGroupEdit({ ...groupEdit, name: event.target.value })
                    }
                    onKeyDown={(event) => {
                      if (event.key === "Enter") void saveGroup();
                      if (event.key === "Escape") closeGroup();
                    }}
                    className={`${input} h-9 w-full`}
                  />
                </label>
                <p className={`mt-1 ${monoMuted}`}>
                  {pluralise(groupEdit.issueIds.length, "issue")} will be filed under this
                  name, in their current order.
                </p>
                {groupError ? (
                  <p
                    data-list-group-error
                    role="alert"
                    className="mt-1 text-xs text-rose-400"
                  >
                    {groupError}
                  </p>
                ) : null}
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    data-list-group-save
                    disabled={busy || groupBusy}
                    onClick={() => void saveGroup()}
                    className={`${buttonPrimary} h-9`}
                  >
                    {groupEdit.groupId === null ? "Create group" : "Save name"}
                  </button>
                  {groupEdit.groupId !== null ? (
                    <>
                      <button
                        type="button"
                        data-list-group-ungroup
                        disabled={busy || groupBusy}
                        onClick={() => void ungroup()}
                        className={`${buttonSecondary} h-9`}
                      >
                        Ungroup
                      </button>
                      <button
                        type="button"
                        data-list-group-delete
                        disabled={busy || groupBusy}
                        onClick={() => void dissolve()}
                        className={`${buttonSecondary} h-9 text-rose-400`}
                      >
                        Delete group
                      </button>
                    </>
                  ) : null}
                  <button
                    type="button"
                    data-list-group-cancel
                    disabled={groupBusy}
                    onClick={closeGroup}
                    className={`${buttonSecondary} h-9`}
                  >
                    Cancel
                  </button>
                </div>
              </div>
            ) : null}
            <Collapse open={open} id={bodyId} count={run.entries.length}>
              {body ? (
                run.groupId === null ? (
                  /* An ordinary run: one volume, so its name is the row's own title and
                     the pills below need no second label. D224: a flow of pills while the
                     list is being read, one tick-pill-remove row per entry while it is
                     being edited — the same `data-list-run-issues` hook either way. */
                  editing ? (
                    <ul
                      data-list-run-issues={run.key}
                      className="mb-2 list-none p-0 pl-9"
                    >
                      {run.entries.map((issue) => editRow(issue))}
                    </ul>
                  ) : (
                    <div
                      data-list-run-issues={run.key}
                      className="mb-2 flex flex-wrap gap-x-1.5 gap-y-2 py-1 pl-9"
                    >
                      {run.entries.map((issue) => pillUnit(issue))}
                    </div>
                  )
                ) : (
                  /* D210c: a group is a book, and a book reprints several series — so its
                     body is one block per volume, each named above its own pills. This is
                     History's D188 shape, which is what the owner asked for: before it, a
                     43-issue omnibus drew one undifferentiated run of numbers and told the
                     reader nothing about what belonged where. */
                  <div data-list-run-blocks={run.key} className="mb-2 pl-9">
                    {volumeBlocks(run.entries).map((block) => (
                      <div
                        key={block.key}
                        data-list-block={block.key}
                        className="mb-2.5 last:mb-0"
                      >
                        <div className="flex items-baseline gap-2">
                          {block.seriesId === null ? (
                            <span
                              data-list-block-name
                              className="text-[0.65rem] uppercase tracking-[0.12em] text-dim"
                            >
                              {block.name}
                            </span>
                          ) : (
                            <EntityLink
                              link={{ href: volumeHref(block.seriesId) }}
                              data-list-block-name
                              className="text-[0.65rem] uppercase tracking-[0.12em] text-dim transition-colors hover:text-body hover:underline hover:underline-offset-4"
                            >
                              {block.name}
                            </EntityLink>
                          )}
                          <span
                            data-list-block-meta
                            className="font-mono text-[0.65rem] tabular-nums text-dim"
                          >
                            {blockMeta(block.issues.length, block.readCount)}
                          </span>
                        </div>
                        {editing ? (
                          <ul className="list-none p-0">
                            {block.issues.map((issue) => editRow(issue))}
                          </ul>
                        ) : (
                          <div className="flex flex-wrap gap-x-1.5 gap-y-2 py-1">
                            {block.issues.map((issue) => pillUnit(issue))}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )
              ) : null}
            </Collapse>
          </li>
        );
      })}
    </ul>
  );

  return (
    <div data-lists-pane>
      <MasterDetail
        label="Lists"
        panelLabel={`${lists.length} ${lists.length === 1 ? "list" : "lists"}`}
        rows={rows}
        detail={
          detail ? (
            <div data-list-detail>
              {header}
              {selectionBar}
              {runsList}
            </div>
          ) : (
            <EmptyState>Pick a list to see what is in it.</EmptyState>
          )
        }
        detailOpen={openId !== null}
        onBack={onBack}
        backHref="#/library?tab=lists"
        backLabel="Lists"
        detailKey={detail ? String(detail.id) : ""}
      />
    </div>
  );
}
