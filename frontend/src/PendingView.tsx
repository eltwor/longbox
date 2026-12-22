import { useCallback, useEffect, useState, type ReactNode } from "react";

import {
  fetchIssuePage,
  fetchPending,
  forgetLibrary,
  forgetVolume,
  pairVolume,
  setVolumeIgnored,
  type PairingOutcome,
  type PendingIssue,
  type PendingPage,
  type PendingVolume,
} from "./api";
import { IoChevronDownOutline } from "react-icons/io5";
import { Chip } from "./components/ui/Chip";
import { EmptyState } from "./components/ui/EmptyState";
import { issueHref, volumeHref } from "./components/ui/EntityLink";
import { PageHeader } from "./components/ui/PageHeader";
import { buttonSecondary, mono, monoMuted } from "./components/ui/kit";
import { errorMessage } from "./lib/errors";
import { watchFetch } from "./lib/fetches";
import { pairingLine } from "./lib/pairing";
import { Toast, useToast } from "./Toast";

/**
 * DESIGN.md, the Search page's section heading: a title, its count in mono, the rows
 * under it. Three sections read as one page of three questions rather than as three
 * tables, and the count is the server's.
 */
function Section({
  section,
  title,
  count,
  children,
}: {
  section: string;
  title: string;
  count: number;
  children: ReactNode;
}) {
  return (
    <details data-pending-section={section} open={count > 0} className="group/section border-t border-line-soft py-2">
      <summary className="cursor-pointer list-none rounded py-3 [&::-webkit-details-marker]:hidden">
        <h2 className="flex items-center gap-3 font-display text-xl font-medium text-body">
          {title}
          <span data-pending-count={section} className="font-sans text-sm tabular-nums text-muted">
            {count}
          </span>
          <IoChevronDownOutline aria-hidden="true" className="ml-auto size-4 shrink-0 text-muted group-open/section:rotate-180" />
        </h2>
      </summary>
      <div className="pb-4">{children}</div>
    </details>
  );
}

/**
 * One entry: the pill that opens it, the facts, and the button that would answer it.
 *
 * The pill is `Chip` with a `link` — DESIGN.md's chip, and the app's only pill that
 * carries an address (D19/D114). The action sits beside it rather than inside it: a
 * chip that is also a button is two affordances in one box, and this chip's job is to
 * be a door.
 */
function PillRow({
  href,
  label,
  row,
  meta,
  action,
  outcome,
}: {
  href: string;
  label: string;
  row: string;
  meta: string;
  action: ReactNode;
  /** D144: what the last press on this entry answered, printed under it. */
  outcome?: PairingOutcome | null;
}) {
  return (
    <li
      data-pending-row={row}
      className="flex flex-wrap items-center gap-3 border-b border-line-soft py-3 [overflow-wrap:anywhere] last:border-b-0"
    >
      <Chip link={{ href }}>{label}</Chip>
      <span className={monoMuted}>{meta}</span>
      <span className="ml-auto">{action}</span>
      {outcome ? (
        <span data-pending-outcome={row} className={`w-full ${monoMuted}`}>
          {pairingLine(outcome)}
        </span>
      ) : null}
    </li>
  );
}

/** "26 issues" / "1 issue": a count, in the words the rest of the app uses. */
function issuesWord(count: number): string {
  return count === 1 ? "1 issue" : `${count.toLocaleString("en-GB")} issues`;
}

/** "2016 · 26 issues · 26 on the shelf" — the facts, never an id and never a source. */
function volumeMeta(volume: PendingVolume): string {
  const facts: string[] = [];
  if (volume.start_year !== null) facts.push(String(volume.start_year));
  if (volume.cv_issue_count !== null) facts.push(issuesWord(volume.cv_issue_count));
  facts.push(`${volume.canonical_issue_count} on the shelf`);
  return facts.join(" · ");
}

/**
 * D125: Pending — everything waiting on ComicVine or on GCD, and the action for each.
 *
 * The owner's question was where the Batman 2026 annual went: it has no characters, no
 * creators and no page of its own, because ComicVine knows the volume and the
 * 2026-11-15 dump cannot describe it yet. One volume is a search; a hundred is not, so
 * the three lists share one page and every entry carries the button that would answer
 * it. `Match` runs the matcher (`POST /volumes/{id}/pair`, local data, no ComicVine
 * call); `Fetch page` stores that issue's own ComicVine page (`POST /issues/{id}/fetch`).
 *
 * Nothing is fetched on load. The page is a read until a button is pressed, and after
 * one is answered the list is asked again, which is how an entry drops off.
 */
export function PendingView() {
  const [pending, setPending] = useState<PendingPage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  //: D144: what each entry's last press answered, by row key, plus the most recent one
  //: for the footer — a row that leaves the list takes its line with it, and the footer
  //: is then the only place the sentence survives.
  const [outcomes, setOutcomes] = useState<Record<string, PairingOutcome>>({});
  const [lastOutcome, setLastOutcome] = useState<PairingOutcome | null>(null);
  const { toast, show } = useToast();

  const load = useCallback(async () => {
    try {
      setPending(await fetchPending());
      setError(null);
    } catch (reason: unknown) {
      setError(errorMessage(reason));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  /**
   * D144: keep one action's verdict, and forget the volume's cached reads.
   *
   * The forget is the other half of the owner's follow-up: a pairing that lands inside
   * a background pass commits after the POST cleared the store, so a volume page drawn
   * in that window kept the CV-only badge until a reload. Dropping that volume's bodies
   * makes the next visit ask again, which is what "shows paired without reload" means.
   */
  function answered(key: string, outcome: PairingOutcome | null | undefined) {
    if (!outcome) return;
    setOutcomes((seen) => ({ ...seen, [key]: outcome }));
    setLastOutcome(outcome);
    forgetVolume(outcome.cv_volume_id);
  }

  /**
   * D121's Match: the matcher on this one volume, now.
   *
   * The route answers with its verdict rather than a job — there is no ComicVine call
   * and nothing to watch — so a success and a refusal are the same shape and the
   * toast carries whichever it is. A volume that matches drops off the list when the
   * page asks again.
   */
  async function match(volume: PendingVolume) {
    if (busy !== null) return;
    setBusy(`volume:${volume.cv_volume_id}`);
    try {
      const result = await pairVolume(volume.cv_volume_id);
      // D144: one sentence either way, from the record's own word and reason.
      const outcome: PairingOutcome = {
        cv_volume_id: volume.cv_volume_id,
        decision: result.decision,
        paired: result.volume_paired,
        reason: result.reason ?? "the matcher left it alone",
        gcd_series_id: result.gcd_series_id,
        gcd_series_name: result.gcd_series_name,
        candidates: result.candidates,
      };
      if (result.volume_paired) {
        show("success", pairingLine(outcome));
      } else if (result.already_paired) {
        show("success", "Already matched");
      } else {
        show("error", pairingLine(outcome));
      }
      answered(`volume:${volume.cv_volume_id}`, outcome);
      await load();
    } catch (reason: unknown) {
      show("error", errorMessage(reason));
    } finally {
      setBusy(null);
    }
  }

  /** D87's page fetch: one ComicVine call, followed to its end, then the list again. */
  async function fetchPage(issue: PendingIssue) {
    if (busy !== null) return;
    setBusy(`issue:${issue.canonical_issue_id}`);
    try {
      const plan = await fetchIssuePage(issue.canonical_issue_id);
      if (!plan.queued) {
        show("error", plan.reason ?? "The issue could not be fetched now");
        return;
      }
      const job = await watchFetch(() => undefined);
      if (job && (job.state === "failed" || job.reason)) {
        show("error", job.reason ?? "The issue could not be fetched now");
        return;
      }
      // D144: the pass paired the volume on its way out, so its answer is the outcome —
      // "Page fetched" alone was what left the owner without a reason.
      const outcome = job?.pairing ?? null;
      show("success", outcome ? pairingLine(outcome) : "Page fetched");
      answered(`issue:${issue.canonical_issue_id}`, outcome);
      // D166: the pass may have added issues to a shelf volume's run, so the Library's
      // counts are stale for the same reason the volume's own were.
      forgetLibrary();
      await load();
    } catch (reason: unknown) {
      show("error", errorMessage(reason));
    } finally {
      setBusy(null);
    }
  }

  /**
   * D218: ignore the ComicVine volume this row came from.
   *
   * The owner's four "52" paperbacks are the case: ComicVine files a collected volume
   * as if it held singular issues, so the rows have no GCD identity and no series
   * either, and a series hide has nothing to key on. The flag is on the volume, so one
   * press takes every issue of it off this page at once — no confirmation, because the
   * action is stored and reversible from the volume's own menu.
   */
  async function ignoreVolume(cvVolumeId: number) {
    if (busy !== null) return;
    setBusy(`ignore:${cvVolumeId}`);
    try {
      await setVolumeIgnored(cvVolumeId, true);
      show("success", "Ignored this volume");
      await load();
    } catch (reason: unknown) {
      show("error", errorMessage(reason));
    } finally {
      setBusy(null);
    }
  }

  const volumes = pending?.cv_only_volumes ?? [];
  const onlyIssues = pending?.cv_only_issues ?? [];
  const missing = pending?.read_issues_missing_data ?? [];

  return (
    <div data-view-panel="pending">
      <PageHeader title="Pending" />

      {error ? (
        <p data-pending-error="true" className="mb-6 text-sm text-rose-400">
          {error}
        </p>
      ) : null}

      <Section
        section="volumes"
        title="Volumes without a catalogue match"
        count={volumes.length}
      >
        {volumes.length === 0 ? (
          <EmptyState>Every volume has a catalogue match.</EmptyState>
        ) : (
          <ul className="list-none p-0">
            {volumes.map((volume) => (
              <PillRow
                key={volume.cv_volume_id}
                href={volumeHref(volume.cv_volume_id)}
                label={volume.name}
                row={`volume:${volume.cv_volume_id}`}
                meta={volumeMeta(volume)}
                outcome={outcomes[`volume:${volume.cv_volume_id}`]}
                action={
                  <span className="flex flex-wrap items-center justify-end gap-2">
                    <button
                      type="button"
                      data-pending-action="match"
                      data-pending-volume={volume.cv_volume_id}
                      aria-busy={busy === `volume:${volume.cv_volume_id}`}
                      disabled={busy !== null}
                      onClick={() => void match(volume)}
                      className={buttonSecondary}
                    >
                      {busy === `volume:${volume.cv_volume_id}` ? "Matching…" : "Match"}
                    </button>
                    {/* D218: the wrong pull, dismissed as a volume. Its issues have no
                        series, so this is the only action that can take the row off. */}
                    <button
                      type="button"
                      data-pending-action="ignore-volume"
                      data-pending-volume={volume.cv_volume_id}
                      disabled={busy !== null}
                      onClick={() => void ignoreVolume(volume.cv_volume_id)}
                      className={buttonSecondary}
                    >
                      Ignore this volume
                    </button>
                  </span>
                }
              />
            ))}
          </ul>
        )}
      </Section>

      <Section section="issues" title="Issues without a GCD match" count={onlyIssues.length}>
        {onlyIssues.length === 0 ? (
          <EmptyState>Every issue has a GCD match.</EmptyState>
        ) : (
          <ul className="list-none p-0">
            {onlyIssues.map((issue) => (
              <PillRow
                key={issue.canonical_issue_id}
                href={issueHref(issue.canonical_issue_id)}
                label={issue.label}
                row={`issue:${issue.canonical_issue_id}`}
                meta={issue.read ? "read" : "unread"}
                outcome={outcomes[`issue:${issue.canonical_issue_id}`]}
                action={
                  <span className="flex flex-wrap items-center justify-end gap-2">
                    {/* D222: the row is a door again. The pair field that used to sit
                        here lives on the issue's own page, in its `⋯` menu, where the
                        issue it changes is the page you are reading. */}
                    <button
                      type="button"
                      data-pending-action="fetch"
                      data-pending-issue={issue.canonical_issue_id}
                      aria-busy={busy === `issue:${issue.canonical_issue_id}`}
                      disabled={busy !== null}
                      onClick={() => void fetchPage(issue)}
                      className={buttonSecondary}
                    >
                      {busy === `issue:${issue.canonical_issue_id}`
                        ? "Fetching…"
                        : "Fetch page"}
                    </button>
                    {/* D218: only when there is a volume to name — an issue with no
                        stored page has nothing behind this action. */}
                    {issue.cv_volume_id ? (
                      <button
                        type="button"
                        data-pending-action="ignore-volume"
                        data-pending-volume={issue.cv_volume_id}
                        disabled={busy !== null}
                        onClick={() => void ignoreVolume(issue.cv_volume_id!)}
                        className={buttonSecondary}
                      >
                        Ignore this volume
                      </button>
                    ) : null}
                  </span>
                }
              />
            ))}
          </ul>
        )}
      </Section>

      <Section
        section="missing"
        title="Read, with no cast or credits"
        count={missing.length}
      >
        {missing.length === 0 ? (
          <EmptyState>Every read issue names someone.</EmptyState>
        ) : (
          <ul className="list-none p-0">
            {missing.map((issue) => (
              <PillRow
                key={issue.canonical_issue_id}
                href={issueHref(issue.canonical_issue_id)}
                label={issue.label}
                row={`missing:${issue.canonical_issue_id}`}
                meta="no characters or credits"
                outcome={outcomes[`missing:${issue.canonical_issue_id}`]}
                action={
                  <button
                    type="button"
                    data-pending-action="fetch"
                    data-pending-issue={issue.canonical_issue_id}
                    aria-busy={busy === `issue:${issue.canonical_issue_id}`}
                    disabled={busy !== null}
                    onClick={() => void fetchPage(issue)}
                    className={buttonSecondary}
                  >
                    {busy === `issue:${issue.canonical_issue_id}`
                      ? "Fetching…"
                      : "Fetch page"}
                  </button>
                }
              />
            ))}
          </ul>
        )}
      </Section>

      {/* D144: the sentence an answered entry leaves behind. A row that drops off the
          list takes its own line with it, and this is where the verdict still shows. */}
      {lastOutcome ? (
        <p data-pending-outcome="last" className={`mt-2 ${monoMuted}`}>
          {pairingLine(lastOutcome)}
        </p>
      ) : null}

      <p className={`mt-2 ${mono}`}>
        Nothing here is fetched until a button is pressed.
      </p>

      <Toast toast={toast} />
    </div>
  );
}
