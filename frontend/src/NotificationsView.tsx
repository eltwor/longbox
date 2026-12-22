import { useCallback, useEffect, useRef, useState } from "react";
import { IoCloseOutline, IoOpenOutline } from "react-icons/io5";

import {
  dismissNotification,
  fetchNotifications,
  markNotificationRead,
  type NotificationEvent,
  type NotificationPage,
} from "./api";
import { EmptyState } from "./components/ui/EmptyState";
import { EntityLink, volumeHref } from "./components/ui/EntityLink";
import { PageHeader } from "./components/ui/PageHeader";
import { buttonIcon, mono, monoMuted } from "./components/ui/kit";
import { errorMessage } from "./lib/errors";
import { pluralise } from "./lib/text";
import { PushToggle } from "./PushToggle";
import { Toast, useToast } from "./Toast";

/** A notification's timestamp as a reader says it: ISO in, "19 Dec 2026" out. */
function eventDate(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  }).format(date);
}

/** The volume's name from the event payload, never its id. */
function volumeName(event: NotificationEvent): string {
  const name = event.payload?.volume_name;
  return name && name.trim() !== "" ? name : "Untitled volume";
}

/** The new issue numbers exactly as stored, prefixed with `#`. */
function issueNumbers(event: NotificationEvent): string {
  const issues = event.payload?.new_issues ?? [];
  return issues.map((issue) => `#${issue.issue_number}`).join(", ");
}

/**
 * R3: the notification inbox.
 *
 * Visible events newest first from the R2 stream, with the server's unread
 * count and explicit icon-only Open and Dismiss controls. Merely viewing this
 * page marks nothing read: Open calls the read route and then navigates to the
 * event's volume, using `cv_volume_id` even when `canonical_series_id` is null.
 */
export function NotificationsView({
  onOpenVolume,
  onUnreadCount,
}: {
  onOpenVolume: (cvVolumeId: number) => void;
  onUnreadCount?: (count: number) => void;
}) {
  const [page, setPage] = useState<NotificationPage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  // D57/R3: the in-flight guard is a ref, so a second press in the same tick —
  // before React has re-rendered `busy` — still produces one write and one
  // navigation. The controls keep focus and stay in the tab order (`aria-busy`,
  // never `disabled`).
  const inFlight = useRef(false);
  const { toast, show } = useToast();

  const load = useCallback(async () => {
    try {
      const payload = await fetchNotifications();
      setPage(payload);
      setError(null);
      onUnreadCount?.(payload.unread_count);
      return true;
    } catch (reason: unknown) {
      setError(errorMessage(reason));
      return false;
    }
  }, [onUnreadCount]);

  useEffect(() => {
    void load();
  }, [load]);

  async function open(event: NotificationEvent) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(`open:${event.id}`);
    try {
      await markNotificationRead(event.id);
      // Refresh the list and badge before leaving; the route change refreshes too.
      await load();
      onOpenVolume(event.cv_volume_id);
    } catch (reason: unknown) {
      show("error", errorMessage(reason));
    } finally {
      inFlight.current = false;
      setBusy(null);
    }
  }

  async function dismiss(event: NotificationEvent) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(`dismiss:${event.id}`);
    try {
      await dismissNotification(event.id);
      show("success", "Dismissed");
      await load();
    } catch (reason: unknown) {
      show("error", errorMessage(reason));
    } finally {
      inFlight.current = false;
      setBusy(null);
    }
  }

  const events = page?.events ?? [];

  return (
    <div data-view-panel="notifications">
      <PageHeader
        title="Notifications"
        meta={
          page === null ? undefined : (
            <span data-notifications-unread={page.unread_count}>
              {pluralise(page.unread_count, "unread notification")}
            </span>
          )
        }
        actions={<PushToggle show={show} />}
      />

      {error ? (
        <p
          role="alert"
          data-notifications-error="true"
          className="mb-6 text-sm text-rose-400"
        >
          {error}
        </p>
      ) : null}

      {page !== null && events.length === 0 ? (
        <EmptyState>No notifications yet.</EmptyState>
      ) : null}

      {events.length > 0 ? (
        <ul data-notifications-list="true" className="list-none p-0">
          {events.map((event) => {
            const name = volumeName(event);
            const numbers = issueNumbers(event);
            const issueCount = event.payload?.new_issues?.length ?? 0;
            return (
              <li
                key={event.id}
                data-notification-id={event.id}
                data-notification-unread={event.unread ? "true" : "false"}
                className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 border-b border-line-soft py-4 last:border-b-0 md:grid-cols-[minmax(0,1fr)_auto_auto]"
              >
                <div className="min-w-0 [overflow-wrap:anywhere]">
                  {event.unread && (
                    <span className="mr-2 inline-block size-2 rounded-full bg-accent">
                      <span className="sr-only">Unread</span>
                    </span>
                  )}
                  <EntityLink
                    link={{
                      href: volumeHref(event.cv_volume_id),
                      onOpen: () => onOpenVolume(event.cv_volume_id),
                    }}
                    data-notification-volume={event.cv_volume_id}
                    className="text-sm font-medium text-body transition-colors hover:text-accent hover:underline hover:underline-offset-4"
                  >
                    {name}
                  </EntityLink>
                  <p data-notification-context="true" className="mt-0.5 text-sm text-muted">
                    {pluralise(issueCount, "new issue")}
                    {numbers ? (
                      <>
                        {" · "}
                        <span className={monoMuted}>{numbers}</span>
                      </>
                    ) : null}
                  </p>
                </div>

                <time
                  data-notification-date="true"
                  dateTime={event.created_at}
                  className={mono}
                >
                  {eventDate(event.created_at)}
                </time>

                <div className="col-start-2 row-start-1 row-span-2 flex items-center gap-1 md:col-start-3 md:row-span-1">
                  <button
                    type="button"
                    data-notification-action="open"
                    data-notification-id={event.id}
                    aria-label={`Open ${name}`}
                    title={`Open ${name}`}
                    aria-busy={busy === `open:${event.id}` ? true : undefined}
                    onClick={() => void open(event)}
                    className={buttonIcon}
                  >
                    <IoOpenOutline aria-hidden="true" className="h-4 w-4" />
                  </button>
                  <button
                    type="button"
                    data-notification-action="dismiss"
                    data-notification-id={event.id}
                    aria-label={`Dismiss ${name} notification`}
                    title={`Dismiss ${name} notification`}
                    aria-busy={busy === `dismiss:${event.id}` ? true : undefined}
                    onClick={() => void dismiss(event)}
                    className={buttonIcon}
                  >
                    <IoCloseOutline aria-hidden="true" className="h-4 w-4" />
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      ) : null}

      <Toast toast={toast} />
    </div>
  );
}
