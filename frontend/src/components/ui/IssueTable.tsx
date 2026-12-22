import { useState } from "react";
import { IoCheckmarkCircleOutline } from "react-icons/io5";

import type { VolumePageIssue } from "../../api";
import { warmCovers } from "../../lib/covers";
import { issueKey, tablePage, tablePageCount } from "../../lib/volume";
import { EntityLink, issueHref } from "./EntityLink";
import { FadeImage } from "./FadeImage";
import { Pagination } from "./Pagination";
import { stateBadge } from "./kit";

/**
 * Table mode: the five columns DESIGN.md pattern 10 allows, fifty to a page — plus the
 * slim leading select column D208 adds (an explicit amendment to pattern 10's
 * five-column rule: the checkbox column is narrow and carries no heading).
 */
export function IssueTable({
  issues,
  onToggleRead,
  onOpenIssue,
  busy,
  selected,
  onToggleSelected,
  onTogglePage,
}: {
  issues: VolumePageIssue[];
  onToggleRead: (issue: VolumePageIssue, read: boolean) => void;
  /** D19: a row opens its issue. The Read cell stays a button that does not. */
  onOpenIssue?: (canonicalIssueId: number) => void;
  busy: number | null;
  /** D208: the rows the bulk-read bar will mark, by canonical issue id. */
  selected: Set<number>;
  onToggleSelected: (canonicalIssueId: number) => void;
  /** D208: the header checkbox's toggle — handed the current page's selectable ids. */
  onTogglePage: (canonicalIssueIds: number[]) => void;
}) {
  const [page, setPage] = useState(1);
  const pages = tablePageCount(issues.length);
  const current = Math.min(Math.max(1, page), pages);
  const rows = tablePage(issues, current);
  const pageIds = rows
    .map((issue) => issue.canonical_issue_id)
    .filter((id): id is number => id !== null);
  const pageAllSelected = pageIds.length > 0 && pageIds.every((id) => selected.has(id));

  return (
    <div data-issue-table>
      <div className="overflow-x-auto">
        <table className="min-w-[34rem] w-full border-collapse text-left">
          <thead className="bg-surface">
            <tr className="text-xs text-muted">
              <th className="w-8 px-3 py-2 font-medium">
                <input
                  type="checkbox"
                  data-select-page
                  aria-label="Select all issues on this page"
                  checked={pageAllSelected}
                  onChange={() => onTogglePage(pageIds)}
                />
              </th>
              <th className="px-3 py-2 font-medium">Cover</th>
              <th className="px-3 py-2 font-medium">#</th>
              <th className="px-3 py-2 font-medium">Title</th>
              <th className="px-3 py-2 font-medium">Store date</th>
              <th className="px-3 py-2 font-medium">Read</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((issue) => (
              <tr
                key={issueKey(issue)}
                data-issue-row={issue.cv_issue_id ?? issue.canonical_issue_id}
                className="border-t border-line-soft hover:bg-surface"
              >
                <td className="px-3 py-2">
                  {issue.canonical_issue_id === null ? (
                    <span className="text-dim">—</span>
                  ) : (
                    <input
                      type="checkbox"
                      data-issue-select={issue.canonical_issue_id}
                      aria-label={`Select #${issue.number}`}
                      checked={selected.has(issue.canonical_issue_id)}
                      onChange={() =>
                        onToggleSelected(issue.canonical_issue_id as number)
                      }
                    />
                  )}
                </td>
                <td className="px-3 py-2">
                  {issue.cover_url ? (
                    <FadeImage src={issue.cover_url} className="h-14 w-10 rounded" />
                  ) : (
                    <div className="flex h-14 w-10 items-center justify-center rounded bg-raised text-[0.53rem] text-muted">
                      {issue.number}
                    </div>
                  )}
                </td>
                <td className="px-3 py-2 font-mono text-xs tabular-nums text-body">
                  {issue.canonical_issue_id != null && onOpenIssue ? (
                    <EntityLink
                      link={{
                        href: issueHref(issue.canonical_issue_id),
                        onOpen: () => onOpenIssue(issue.canonical_issue_id as number),
                      }}
                      data-issue-link="true"
                      className="transition-colors hover:text-accent hover:underline hover:underline-offset-4"
                    >
                      {issue.number || "—"}
                    </EntityLink>
                  ) : (
                    issue.number || "—"
                  )}
                </td>
                <td className="px-3 py-2 text-sm text-body">
                  {issue.canonical_issue_id != null && onOpenIssue ? (
                    <EntityLink
                      link={{
                        href: issueHref(issue.canonical_issue_id),
                        onOpen: () => onOpenIssue(issue.canonical_issue_id as number),
                      }}
                      className="transition-colors hover:text-accent hover:underline hover:underline-offset-4"
                    >
                      {issue.title ?? "—"}
                    </EntityLink>
                  ) : (
                    issue.title ?? "—"
                  )}
                </td>
                <td className="px-3 py-2 font-mono text-xs tabular-nums text-dim">
                  {issue.store_date ?? "—"}
                </td>
                <td className="px-3 py-2">
                  {issue.canonical_issue_id === null ? (
                    <span className="text-dim">—</span>
                  ) : (
                    <button
                      type="button"
                      data-read-toggle
                      data-read={issue.read ? "true" : "false"}
                      aria-pressed={issue.read}
                      aria-label={
                        issue.read
                          ? `Mark #${issue.number} unread`
                          : `Mark #${issue.number} read`
                      }
                      disabled={busy === issue.canonical_issue_id}
                      onClick={() => onToggleRead(issue, !issue.read)}
                      className={`${stateBadge} transition-colors ${
                        issue.read ? "text-accent-soft" : "text-muted hover:text-body"
                      }`}
                    >
                      <IoCheckmarkCircleOutline className="h-3.5 w-3.5" />
                      {issue.read ? "Read" : "Unread"}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {pages > 1 ? (
        <Pagination
          page={current}
          pageCount={pages}
          onPage={setPage}
          // D199: the next page of rows, asked for while the pointer rests on Next.
          // The table itself draws no covers, but these are the same issues the
          // scroller draws, so the warm is the click's head start, not a duplicate.
          prefetchNext={() =>
            warmCovers(
              tablePage(issues, Math.min(current + 1, pages)).map((issue) => issue.cover_url),
            )
          }
        />
      ) : null}
    </div>
  );
}
