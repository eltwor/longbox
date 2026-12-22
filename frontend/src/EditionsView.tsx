/**
 * D8: Editions, as two tabs over the books this shelf can talk about.
 *
 * Owned (the default) is pattern 5 over the books the owner has, custom ones
 * included, because a book the owner typed in has nowhere else to live: Browse is
 * the derived catalogue from GCD's reprint graph. Browse is search-first — an
 * empty table until there is a question — and pages 50 at a time, because 8,587
 * rows are not a page.
 *
 * The tab, the chosen book and the search all live in the URL (M26), so Back
 * works in both panes and a bookmark of a book is that book.
 */
import { useEffect, useMemo, useState } from "react";

import {
  createUserEdition,
  fetchEditionKinds,
  fetchOwnedEditions,
  setEditionOwned,
  setUserEditionOwned,
  type OwnedEditions as OwnedEditionsData,
} from "./api";
import { IoAddOutline, IoCloseOutline } from "react-icons/io5";
import { BrowseEditions, type BrowseKind } from "./BrowseEditions";
import { OwnedEditions } from "./OwnedEditions";
import { EditionKindField } from "./components/ui/EditionKindField";
import { PageHeader } from "./components/ui/PageHeader";
import { TabSelect, Tabs } from "./components/ui/Tabs";
import { buttonSecondary, input, mono } from "./components/ui/kit";
import { headerMeta, parseSelection, selectionKey } from "./lib/editions";
import { errorMessage } from "./lib/errors";
import { currentParams, syncParams } from "./router";
import { Toast, useToast } from "./Toast";
import type { LibraryIssue } from "./types";

type EditionsTab = "owned" | "browse";

export function EditionsView({
  issues,
  onNeedShelf,
  shelfError,
  onOpenVolume,
  onOpenIssue,
}: {
  /** P1: the shelf, or `null` while the page's on-demand read is still out. */
  issues: LibraryIssue[] | null;
  /** P1: ask the page for the shelf when the picker's filter needs it. */
  onNeedShelf?: () => void;
  /** P1: what the shelf read failed with, so the picker can say so. */
  shelfError?: string | null;
  /** D19: the volume and issue a book's contents open. */
  onOpenVolume?: (cvVolumeId: number) => void;
  onOpenIssue?: (canonicalIssueId: number) => void;
}) {
  const initial = currentParams();
  const [tab, setTab] = useState<EditionsTab>(
    initial.tab === "browse" ? "browse" : "owned",
  );
  const [selected, setSelected] = useState<{ kind: "edition" | "custom"; id: number } | null>(
    () => parseSelection(initial.ed),
  );
  const [query, setQuery] = useState(initial.q ?? "");
  const [kind, setKind] = useState<BrowseKind>(() => {
    const value = initial.kind;
    return value === "singles" || value === "all" ? value : "collections";
  });
  const [page, setPage] = useState(() => {
    const parsed = Number(initial.page ?? "1");
    return Number.isInteger(parsed) && parsed > 0 ? parsed : 1;
  });
  const [owned, setOwned] = useState<OwnedEditionsData | null>(null);
  const [revision, setRevision] = useState(0);
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState("");
  const [newFormat, setNewFormat] = useState("");
  // D21: what this library already calls its books, so a form picks a word instead
  // of spelling one. Read once — the list changes only when the owner adds a kind.
  const [kindWords, setKindWords] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const { toast, show } = useToast();

  // The view is the URL, as everywhere else in the app — but a default value is
  // not written, so the address a reader copies is the short link: selecting a
  // book on the default tab leaves `#/editions?ed=2278`, not a pile of
  // `tab=owned&kind=collections&page=1` around it. While a book is open, `ed` is
  // the whole address — the tab, query and page stay in component state so the
  // UI is unchanged, but the URL a reader copies is just the book.
  useEffect(() => {
    if (selected !== null) {
      // syncParams merges, it does not replace — so the other keys must be
      // passed as "" to be deleted, or tab/q would survive beside ed.
      syncParams(
        {
          ed: selectionKey(selected.kind, selected.id),
          tab: "",
          q: "",
          kind: "",
          page: "",
        },
        "/editions",
      );
      return;
    }
    syncParams(
      {
        tab: tab === "browse" ? "browse" : "",
        ed: "",
        q: query,
        kind: kind === "collections" ? "" : kind,
        page: page === 1 ? "" : String(page),
      },
      "/editions",
    );
  }, [tab, selected, query, kind, page]);

  async function loadOwned() {
    try {
      setOwned(await fetchOwnedEditions());
    } catch (reason) {
      show("error", errorMessage(reason));
    }
  }

  useEffect(() => {
    void loadOwned();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    fetchEditionKinds()
      .then((payload) => setKindWords(payload.kinds))
      // A form without suggestions is a working form; a page that refuses to open
      // because a nicety failed is not.
      .catch(() => setKindWords([]));
  }, []);

  /**
   * The one Own write, from either tab.
   *
   * Derived books live in `user_edition_owned`, custom ones carry their own flag,
   * so the two verbs differ but the answer does not: the panel and the header are
   * re-read from the server, never patched by hand.
   */
  async function toggleOwned(
    bookKind: "edition" | "custom",
    id: number,
    ownedNow: boolean,
  ): Promise<boolean> {
    try {
      if (bookKind === "custom") await setUserEditionOwned(id, ownedNow);
      else await setEditionOwned(id, ownedNow);
      // A derived book that is no longer owned is no longer in this panel, so the
      // pane would be showing a book the list beside it does not hold. A custom
      // book stays: the panel is its only home either way.
      if (bookKind === "edition" && !ownedNow) setSelected(null);
      await loadOwned();
      setRevision((value) => value + 1);
      return true;
    } catch (reason) {
      show("error", errorMessage(reason));
      return false;
    }
  }

  async function createBook() {
    const trimmed = newName.trim();
    if (!trimmed || saving) return;
    setSaving(true);
    try {
      const created = await createUserEdition(trimmed, newFormat);
      setNewName("");
      setNewFormat("");
      setCreating(false);
      await loadOwned();
      // A book you just typed in is the book you want to look at.
      setTab("owned");
      setSelected({ kind: "custom", id: created.id });
      show("success", `Added “${created.name}”`);
    } catch (reason) {
      show("error", errorMessage(reason));
    } finally {
      setSaving(false);
    }
  }

  const meta = useMemo(
    () => headerMeta(owned?.owned_total ?? 0, owned?.shelf_total ?? 0),
    [owned],
  );

  const tabs = [
    { value: "owned" as const, label: "Owned", count: owned?.owned_total },
    {
      value: "browse" as const,
      label: "Browse",
      count: owned?.shelf_total,
    },
  ];

  /**
   * D77: a tab swap puts the chosen book down.
   *
   * `?ed=` is one book's address — for sharing a link, and for finding a book again —
   * and both tabs honour it: Owned opens its pane, Browse narrows its table to that
   * single row. That is exactly why it must not survive a tab change: the owner picked
   * a book, clicked Browse to look for another, and got "page 1 of 1" holding the book
   * they had just closed, with the search box unable to move it. Choosing a book
   * *within* a tab keeps the address, and a link that already names one still opens it
   * — the swap is the reader saying "not this book".
   */
  function chooseTab(next: EditionsTab): void {
    if (next !== tab) setSelected(null);
    setTab(next);
  }

  return (
    <section data-view-panel="editions">
      <PageHeader
        title="Editions"
        meta={meta}
        actions={
          <button
            type="button"
            data-new-edition
            onClick={() => setCreating((value) => !value)}
            aria-expanded={creating}
            className={`${buttonSecondary} inline-flex min-h-10 items-center gap-1.5`}
          >
            {creating ? <IoCloseOutline aria-hidden="true" /> : <IoAddOutline aria-hidden="true" />}
            {creating ? "Cancel" : "New edition"}
          </button>
        }
      />

      {creating ? (
        <form
          data-new-edition-form
          className="mb-6 flex flex-col gap-2 sm:flex-row sm:items-center"
          onSubmit={(event) => {
            event.preventDefault();
            void createBook();
          }}
        >
          <label htmlFor="new-edition-name" className="sr-only">
            New edition name
          </label>
          <input
            id="new-edition-name"
            value={newName}
            onChange={(event) => setNewName(event.target.value)}
            placeholder="Name, e.g. my 52 reading order"
            className={`${input} sm:w-80`}
          />
          <label htmlFor="new-edition-format" className="sr-only">
            Kind
          </label>
          {/* D69: a select of the server's words, with "Custom…" for a new one. */}
          <EditionKindField
            id="new-edition-format"
            words={kindWords}
            value={newFormat}
            ariaLabel="Kind"
            placeholder="Kind (optional)"
            emptyLabel="Kind (optional)"
            onChange={setNewFormat}
          />
          <button
            type="submit"
            disabled={!newName.trim() || saving}
            className={buttonSecondary}
          >
            Create
          </button>
        </form>
      ) : null}

      <div className="mb-6 hidden md:block">
        <Tabs tabs={tabs} value={tab} onChange={chooseTab} ariaLabel="Editions tabs" />
      </div>
      <div className="mb-6 md:hidden">
        <TabSelect
          tabs={tabs}
          value={tab}
          onChange={chooseTab}
          ariaLabel="Editions tabs"
        />
      </div>

      {tab === "owned" ? (
        <OwnedEditions
          data={owned}
          issues={issues}
          onNeedShelf={onNeedShelf}
          shelfError={shelfError}
          kindWords={kindWords}
          onOpenVolume={onOpenVolume}
          onOpenIssue={onOpenIssue}
          selected={selected}
          onSelect={setSelected}
          onToggleOwned={toggleOwned}
          onChanged={loadOwned}
          // D21: a relabelled book changes a Browse row too, so that tab re-reads.
          onKindChanged={() => setRevision((value) => value + 1)}
          showToast={show}
        />
      ) : (
        <BrowseEditions
          query={query}
          onQuery={setQuery}
          kind={kind}
          onKind={setKind}
          page={page}
          onPage={setPage}
          onToggleOwned={toggleOwned}
          showToast={show}
          revision={revision}
          // D36: a `?ed=` link opens its book in this tab too; Browse's row is
          // the book, so the selection narrows the table to it.
          selected={selected}
          // D204: the row's title button makes the same selection, so the book's
          // full pane opens under the narrowed list — the same pane a shared
          // `?ed=` link lands on.
          onSelect={setSelected}
          issues={issues}
          onNeedShelf={onNeedShelf}
          shelfError={shelfError}
          kindWords={kindWords}
          onOpenVolume={onOpenVolume}
          onOpenIssue={onOpenIssue}
          onChanged={loadOwned}
          // D21: a relabelled book changes a Browse row too, so that tab re-reads.
          onKindChanged={() => setRevision((value) => value + 1)}
          // A fork is a custom book, and custom books live in the Owned tab.
          onForked={(customId) => {
            setTab("owned");
            setSelected({ kind: "custom", id: customId });
          }}
        />
      )}

      {owned !== null && owned.custom_total === 0 && tab === "owned" ? (
        <p className={`mt-6 ${mono}`}>
          A book GCD does not know about — a reading order, a self-bound set — can be
          added with “New edition”, then filled from its own pane.
        </p>
      ) : null}

      <Toast toast={toast} />
    </section>
  );
}
