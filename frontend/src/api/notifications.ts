// R2/R3: the notification stream — new-issue events, read and dismiss.
//
// The bell reads the server's unread count, the inbox lists visible events
// newest first, and only the explicit read route stamps `read_at`. Viewing the
// list marks nothing read. Dismissed events leave the visible list.

import { request } from "./client";

export const NOTIFICATION_LIMIT = 50;

export type NotificationIssue = {
  cv_issue_id: number;
  issue_number: string;
};

export type NotificationPayload = {
  cv_volume_id: number;
  volume_name: string | null;
  canonical_series_id: number | null;
  new_issues: NotificationIssue[];
};

export type NotificationEvent = {
  id: number;
  kind: string;
  cv_volume_id: number;
  canonical_series_id: number | null;
  payload: NotificationPayload;
  created_at: string;
  read_at: string | null;
  dismissed_at: string | null;
  unread: boolean;
};

export type NotificationPage = {
  events: NotificationEvent[];
  unread_count: number;
};

export type UnreadCount = {
  unread_count: number;
};

/** P3: just the server's unread count — one count query, no event rows. */
export function fetchUnreadCount(): Promise<UnreadCount> {
  return request<UnreadCount>("/notifications/unread-count");
}

/** Visible events newest first, plus the server-side unread count. */
export function fetchNotifications(
  limit: number = NOTIFICATION_LIMIT,
): Promise<NotificationPage> {
  return request<NotificationPage>(`/notifications?limit=${limit}`);
}

/** Mark one event read, idempotently; it stays visible. */
export function markNotificationRead(id: number): Promise<NotificationEvent> {
  return request<NotificationEvent>(`/notifications/${id}/read`, {
    method: "POST",
  });
}

/** Dismiss one event, idempotently; it leaves the visible list. */
export function dismissNotification(id: number): Promise<NotificationEvent> {
  return request<NotificationEvent>(`/notifications/${id}/dismiss`, {
    method: "POST",
  });
}
