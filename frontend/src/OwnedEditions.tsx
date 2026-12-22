/**
 * D8's Owned tab: pattern 5 over the books the owner says they have.
 *
 * The panel rows are the books — cover, title, the kind word, the mono count —
 * and the pane is one book: its name, its mono line, a Progress track, the Own
 * toggle, the pattern 9 menu for a custom book, and its issues grouped by the
 * volume each came from (pattern 4), in reading order, with a read check per row.
 *
 * No row draws a bar or a percentage: DESIGN.md's pattern 5 bans a rate behind a
 * row and its Not inherited section bans ratio bars outright, so the count is a
 * mono number and the only track on the page is the one in the pane's header.
 */
import { useMemo, useState } from "react";

import { type OwnedEditions } from "./api";
import { EmptyState } from "./components/ui/EmptyState";
import { KindBadge } from "./components/ui/KindBadge";
import { MasterDetail, MasterRow } from "./components/ui/MasterDetail";
import { mono } from "./components/ui/kit";
import {
  countLabel,
  emptyPaneCopy,
  filterOwned,
  issuesLabel,
} from "./lib/editions";
import type { LibraryIssue } from "./types";
import { EditionPane } from "./components/ui/EditionPane";

export function OwnedEditions({
  data,
  issues,
  onNeedShelf,
  shelfError,
  selected,
  kindWords,
  onOpenVolume,
  onOpenIssue,
  onSelect,
  onToggleOwned,
  onChanged,
  onKindChanged,
  showToast,
}: {
  data: OwnedEditions | null;
  /** P1: the shelf, or `null` while the page's on-demand read is still out. */
  issues: LibraryIssue[] | null;
  /** P1: ask the page for the shelf when the picker's filter needs it. */
  onNeedShelf?: () => void;
  /** P1: what the shelf read failed with, so the picker can say so. */
  shelfError?: string | null;
  selected: { kind: "edition" | "custom"; id: number } | null;
  /** D21: the kinds this library uses, for the rename field's suggestions. */
  kindWords: string[];
  onSelect: (value: { kind: "edition" | "custom"; id: number } | null) => void;
  /** D19: what the detail pane's group labels and issue numbers open. */
  onOpenVolume?: (cvVolumeId: number) => void;
  onOpenIssue?: (canonicalIssueId: number) => void;
  onToggleOwned: (
    kind: "edition" | "custom",
    id: number,
    owned: boolean,
  ) => Promise<boolean>;
  onChanged: () => Promise<void> | void;
  /** D21: fired after a kind write, so Browse re-reads its rows. */
  onKindChanged?: () => void;
  showToast: (kind: "success" | "error", message: string) => void;
}) {
  const [filter, setFilter] = useState("");
  // D132: which book's pane is on screen, reported up by the pane itself.
  const [readyKey, setReadyKey] = useState("");
  const rows = useMemo(
    () => filterOwned(data?.items ?? [], filter),
    [data, filter],
  );

  return (
    <MasterDetail
      label="Owned editions"
      panelLabel={issuesLabel(data?.items.length ?? 0)}
      filter={{
        value: filter,
        onChange: setFilter,
        placeholder: "Filter owned books…",
      }}
      detailOpen={selected !== null}
      detailKey={selected === null ? "" : `${selected.kind}:${selected.id}`}
      readyKey={selected === null ? "" : readyKey}
      detailOrder={rows.map((item) => `${item.kind}:${item.edition_id}`)}
      onBack={() => onSelect(null)}
      backHref="#/editions"
      backLabel="Editions"
      rows={
        rows.length === 0 ? (
          data === null ? (
            <p className={`px-2.5 py-2 ${mono}`}>Loading…</p>
          ) : (
            <div className="px-2.5 py-2">
              <EmptyState>{emptyPaneCopy(false)}</EmptyState>
            </div>
          )
        ) : (
          rows.map((item) => (
            <MasterRow
              key={`${item.kind}:${item.edition_id}`}
              name={item.display_title}
              meta={countLabel(item.read_issues, item.issue_count)}
              cover={item.cover}
              monogram
              stacked
              badge={<KindBadge label={item.kind_label} />}
              active={
                selected?.kind === item.kind && selected?.id === item.edition_id
              }
              onSelect={() => onSelect({ kind: item.kind, id: item.edition_id })}
            />
          ))
        )
      }
      detail={
        selected === null ? (
          <EmptyState>{emptyPaneCopy((data?.items.length ?? 0) > 0)}</EmptyState>
        ) : (
          <EditionPane
            selected={selected}
            onOpenVolume={onOpenVolume}
            onOpenIssue={onOpenIssue}
            issues={issues}
            onNeedShelf={onNeedShelf}
            shelfError={shelfError}
            kindWords={kindWords}
            onToggleOwned={onToggleOwned}
            onChanged={onChanged}
            onKindChanged={onKindChanged}
            showToast={showToast}
            onForked={(customId) => onSelect({ kind: "custom", id: customId })}
            onReady={setReadyKey}
          />
        )
      }
    />
  );
}
