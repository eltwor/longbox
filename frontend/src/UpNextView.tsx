import { IoArrowForwardOutline, IoListOutline, IoCalendarOutline } from "react-icons/io5";
import { useEffect, useMemo, useRef, useState } from "react";

import {
  fetchLibraryGallery,
  fetchListPreviews,
  fetchNotifications,
  type GalleryVolume,
  type ListPreview,
  type NotificationEvent,
} from "./api";
import { CoverThumb } from "./components/ui/CoverThumb";
import { EmptyState } from "./components/ui/EmptyState";
import { EntityLink, volumeHref } from "./components/ui/EntityLink";
import { PageHeader } from "./components/ui/PageHeader";
import { ScrollRow } from "./components/ui/ScrollRow";
import { SectionHeading } from "./components/ui/SectionHeading";
import { Skeleton } from "./components/ui/Skeleton";
import { VolumeCard } from "./components/ui/VolumeCard";
import { mono, monoMuted } from "./components/ui/kit";
import { errorMessage } from "./lib/errors";
import { cardFooter, volumeYear } from "./lib/library";
import { pluralise } from "./lib/text";
import {
  ALL_LISTS_HREF,
  continueReading,
  eventDate,
  listHref,
  listRowState,
  releaseIssueNumbers,
  visibleLists,
  visibleReleases,
} from "./lib/upNext";

function releaseName(event: NotificationEvent): string {
  const name = event.payload?.volume_name;
  return name && name.trim() !== "" ? name : "Untitled volume";
}

function ContinueSkeleton() {
  return (
    <div data-up-next-loading="continue-reading" className="flex gap-4 overflow-hidden">
      {Array.from({ length: 4 }, (_, index) => (
        <Skeleton
          key={index}
          className="aspect-[450/691] w-32 shrink-0 md:w-44"
        />
      ))}
    </div>
  );
}

function RowsSkeleton({ section }: { section: string }) {
  return (
    <div data-up-next-loading={section} className="flex flex-col gap-3">
      {Array.from({ length: 3 }, (_, index) => (
        <Skeleton key={index} className="h-12 w-full" />
      ))}
    </div>
  );
}

/**
 * R4: Up next — three cover-first sections from existing data.
 *
 * Continue reading reuses `fetchLibraryGallery()` and the wall's own order for
 * derived `in_reading` volumes (capped at twelve); Reading lists shows up to
 * six server-ordered lists from one bounded preview read — counts plus the
 * first unread issue in stored position order, no per-list detail reads; New
 * releases shows the visible R2 notification stream (read and unread alike,
 * dismissed hidden) with volume-only links and issue numbers as mono text.
 *
 * Opening an item is only navigation: this page makes no read or notification
 * write. It performs the page's one fresh `fetchNotifications()` and reports
 * its unread count to the header, so the header skips its duplicate read here.
 */
export function UpNextView({
  onOpenVolume,
  onOpenList,
  onOpenAllLists,
  onUnreadCount,
}: {
  onOpenVolume: (cvVolumeId: number) => void;
  onOpenList: (listId: number) => void;
  onOpenAllLists: () => void;
  onUnreadCount?: (count: number) => void;
}) {
  const [volumes, setVolumes] = useState<GalleryVolume[] | null>(null);
  const [continueError, setContinueError] = useState<string | null>(null);

  const [previews, setPreviews] = useState<ListPreview[] | null>(null);
  const [listsError, setListsError] = useState<string | null>(null);

  const [events, setEvents] = useState<NotificationEvent[] | null>(null);
  const [releasesError, setReleasesError] = useState<string | null>(null);

  const unreadReport = useRef(onUnreadCount);
  unreadReport.current = onUnreadCount;

  useEffect(() => {
    let live = true;
    fetchLibraryGallery()
      .then((payload) => {
        if (!live) return;
        setVolumes(payload.volumes);
        setContinueError(null);
      })
      .catch((reason: unknown) => {
        if (live) setContinueError(errorMessage(reason));
      });
    return () => {
      live = false;
    };
  }, []);

  useEffect(() => {
    let live = true;
    fetchListPreviews()
      .then((payload) => {
        if (!live) return;
        setPreviews(payload);
        setListsError(null);
      })
      .catch((reason: unknown) => {
        if (live) setListsError(errorMessage(reason));
      });
    return () => {
      live = false;
    };
  }, []);

  useEffect(() => {
    let live = true;
    fetchNotifications()
      .then((payload) => {
        if (!live) return;
        setEvents(payload.events);
        setReleasesError(null);
        unreadReport.current?.(payload.unread_count);
      })
      .catch((reason: unknown) => {
        if (live) setReleasesError(errorMessage(reason));
      });
    return () => {
      live = false;
    };
  }, []);

  const continuing = useMemo(
    () => (volumes === null ? [] : continueReading(volumes)),
    [volumes],
  );
  const shownLists = useMemo(
    () => (previews === null ? [] : visibleLists(previews)),
    [previews],
  );
  const releaseRows = useMemo(
    () => (events === null ? [] : visibleReleases(events)),
    [events],
  );

  return (
    <div data-view-panel="up-next">
      <PageHeader title="Up next" />

      <div className="space-y-8">
        <section
          data-up-next-section="continue-reading"
          className="min-w-0"
        >
          <SectionHeading
            count={
              continuing.length > 0
                ? pluralise(continuing.length, "volume")
                : undefined
            }
          >
            Continue reading
          </SectionHeading>
          {continueError ? (
            <p
              role="alert"
              data-up-next-error="continue-reading"
              className="text-sm text-rose-400"
            >
              {continueError}
            </p>
          ) : volumes === null ? (
            <ContinueSkeleton />
          ) : continuing.length === 0 ? (
            <EmptyState>Nothing is marked as reading right now.</EmptyState>
          ) : (
            <ScrollRow count={continuing.length}>
              {continuing.map((volume) => (
                <div
                  key={volume.canonical_series_id}
                  data-up-next-volume={volume.cv_volume_id}
                  className="w-32 shrink-0 snap-start md:w-44"
                >
                  <VolumeCard
                    name={volume.name}
                    subtitle={volumeYear(volume) ?? undefined}
                    cover={volume.cover_url}
                    progress={{ read: volume.read_count, total: volume.issue_count }}
                    footer={cardFooter(volume)}
                    href={volumeHref(volume.cv_volume_id)}
                    onOpen={() => onOpenVolume(volume.cv_volume_id)}
                  />
                </div>
              ))}
            </ScrollRow>
          )}
        </section>

        <div className="grid min-w-0 items-start gap-8 border-t border-line-soft pt-6 @min-[42rem]:grid-cols-2">
          <section
            data-up-next-section="reading-lists"
            className="mb-6 min-w-0 md:mb-10"
          >
            <SectionHeading
              count={
                shownLists.length > 0
                  ? pluralise(shownLists.length, "list")
                  : undefined
              }
            >
              <IoListOutline aria-hidden="true" className="mr-2 inline size-5 text-muted" />Reading lists
            </SectionHeading>
            {listsError ? (
              <p
                role="alert"
                data-up-next-error="reading-lists"
                className="text-sm text-rose-400"
              >
                {listsError}
              </p>
            ) : previews === null ? (
              <RowsSkeleton section="reading-lists" />
            ) : shownLists.length === 0 ? (
              <EmptyState>No reading lists yet.</EmptyState>
            ) : (
              <ul data-up-next-lists="true" className="list-none p-0">
                {shownLists.map((list) => {
                  const row = listRowState(list);
                  const issue = row.kind === "issue" ? row.issue : null;
                  return (
                    <li
                      key={list.id}
                      data-up-next-list={list.id}
                      className="flex items-start gap-3 border-b border-line/60 py-3 last:border-b-0"
                    >
                      <CoverThumb
                        cover={issue?.cover_url ?? null}
                        name={issue?.series_name ?? list.name}
                      />
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                          <EntityLink
                            link={{
                              href: listHref(list.id),
                              onOpen: () => onOpenList(list.id),
                            }}
                            className="min-w-0 truncate text-sm font-medium text-body transition-colors hover:text-accent hover:underline hover:underline-offset-4"
                          >
                            {list.name}
                          </EntityLink>
                          <span className={mono}>
                            {list.read_count} of {list.issue_count} read
                          </span>
                        </div>
                        {row.kind === "empty" ? (
                          <p className="mt-0.5 text-sm text-muted">
                            No issues yet.
                          </p>
                        ) : row.kind === "caught-up" ? (
                          <p
                            data-up-next-list-caught-up={list.id}
                            className="mt-0.5 text-sm text-muted"
                          >
                            Caught up
                          </p>
                        ) : (
                          <p
                            data-up-next-list-issue={row.issue.canonical_issue_id}
                            className="mt-1 min-w-0 text-sm text-accent-soft"
                          >
                            {row.issue.series_name}{" "}
                            <span className={monoMuted}>
                              #{row.issue.issue_number}
                            </span>
                          </p>
                        )}
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
            <div className="mt-3">
              <EntityLink
                link={{ href: ALL_LISTS_HREF, onOpen: onOpenAllLists }}
                data-up-next-all-lists="true"
                className="text-sm text-muted transition-colors hover:text-accent"
              >
                All lists <IoArrowForwardOutline aria-hidden="true" className="ml-1 inline size-4" />
              </EntityLink>
            </div>
          </section>

          <section data-up-next-section="new-releases" className="mb-6 min-w-0">
            <SectionHeading
              count={
                releaseRows.length > 0
                  ? pluralise(releaseRows.length, "release")
                  : undefined
              }
            >
              <IoCalendarOutline aria-hidden="true" className="mr-2 inline size-5 text-muted" />New releases
            </SectionHeading>
            {releasesError ? (
              <p
                role="alert"
                data-up-next-error="new-releases"
                className="text-sm text-rose-400"
              >
                {releasesError}
              </p>
            ) : events === null ? (
              <RowsSkeleton section="new-releases" />
            ) : releaseRows.length === 0 ? (
              <EmptyState>No new releases yet.</EmptyState>
            ) : (
              <ul data-up-next-releases="true" className="list-none p-0">
                {releaseRows.map((event) => {
                  const name = releaseName(event);
                  const numbers = releaseIssueNumbers(event);
                  const issueCount = event.payload?.new_issues?.length ?? 0;
                  return (
                    <li
                      key={event.id}
                      data-up-next-release={event.id}
                      className="flex flex-wrap items-baseline gap-x-3 gap-y-1 border-b border-line/60 py-3 last:border-b-0"
                    >
                      <div className="min-w-0 flex-1">
                        <EntityLink
                          link={{
                            href: volumeHref(event.cv_volume_id),
                            onOpen: () => onOpenVolume(event.cv_volume_id),
                          }}
                          data-up-next-release-volume={event.cv_volume_id}
                          className="text-sm font-medium text-body transition-colors hover:text-accent hover:underline hover:underline-offset-4"
                        >
                          {name}
                        </EntityLink>
                        <p className="mt-0.5 text-sm text-muted">
                          {pluralise(issueCount, "new issue")}
                          {numbers ? (
                            <>
                              {" · "}
                              <span
                                data-up-next-release-issues="true"
                                className={monoMuted}
                              >
                                {numbers}
                              </span>
                            </>
                          ) : null}
                        </p>
                      </div>
                      <time
                        data-up-next-release-date="true"
                        dateTime={event.created_at}
                        className={mono}
                      >
                        {eventDate(event.created_at)}
                      </time>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
