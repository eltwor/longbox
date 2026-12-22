// The gate: trading the secret for a token, and giving it back.

import { clearSessionToken, request, setSessionToken } from "./client";

export type SessionState = {
  in_session: boolean;
  expires_at: string;
  token: string;
};

/** Trade the secret for a month-long token. The cookie arrives with it. */
export async function openSession(secret: string): Promise<SessionState> {
  const state = await request<SessionState>("/session", {
    method: "POST",
    body: JSON.stringify({ secret }),
  });
  setSessionToken(state.token);
  return state;
}

/** Drop the token and ask the server to expire the cookie. */
export async function closeSession(): Promise<{ in_session: boolean }> {
  clearSessionToken();
  return request<{ in_session: boolean }>("/session", { method: "DELETE" });
}
