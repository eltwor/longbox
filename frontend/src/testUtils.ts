/**
 * The harness every jsdom spec used to carry a copy of (M2).
 *
 * These are the browser-shaped tests: real `LibraryPage`, real uvicorn, nothing
 * stubbed. What is shared is the plumbing — reading the address the runner passed in,
 * polling, moving the address bar, and logging the requests a test asserts on.
 */
import { waitFor } from "@testing-library/react";

/** The API the python half spawned for this run. */
export const apiBase = process.env.LONGBOX_API_BASE;

/** The session token for that server (M27), when the gate is on. */
export const token = process.env.LONGBOX_TEST_TOKEN;

/** A value the python half read out of the database and named in the environment. */
export function requireEnv(value: string | undefined, name: string): string {
  if (!value) throw new Error(`${name} is not set`);
  return value;
}

/** A number the python half read out of the database; `0` when it is not this run's. */
export function envNumber(value: string | undefined): number {
  return Number(value ?? "0");
}

/** Poll until the page has done the thing, which is a real fetch away. */
export function wait<T>(check: () => T, timeout = 30_000): Promise<T> {
  return waitFor(check, { timeout });
}

/** Put the browser at a URL before mounting: this is what a bookmark does. */
export function at(hash: string): void {
  window.history.replaceState(null, "", `/index.html${hash}`);
}

/** One request the page made, as `fetch` saw it and as the server answered it. */
export type RecordedCall = {
  method: string;
  url: string;
  status: number;
  body?: string | null;
};

/** Every request since the last `recordFetch`. */
export const recorded: RecordedCall[] = [];

const realFetch = globalThis.fetch.bind(globalThis);

/**
 * Log every request and pass it through: the status a test reads is the one uvicorn
 * returned, and `stopRecording` puts the real `fetch` back. A request with no string
 * body logs `""`, which is what the payload assertions compare against.
 */
export function recordFetch(): void {
  recorded.length = 0;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const response = await realFetch(input as RequestInfo, init);
    recorded.push({
      method: (init?.method ?? "GET").toUpperCase(),
      url: String(input),
      status: response.status,
      body: typeof init?.body === "string" ? init.body : "",
    });
    return response;
  }) as typeof fetch;
}

/** Stop logging, and drop a stub the spec installed over `matchMedia` (D130: it would
 * otherwise answer the next spec too). */
export function stopRecording(): void {
  globalThis.fetch = realFetch;
  delete (window as { matchMedia?: unknown }).matchMedia;
}

/** A phone's answer to `(min-width: 48rem)`; the call returns the way back. */
export function narrowWindow(): () => void {
  const real = window.matchMedia;
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    addListener: () => undefined,
    removeListener: () => undefined,
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
  return () => {
    window.matchMedia = real;
  };
}

/** The calls this test made to one path, once the API base is folded out. */
export function calls(method: string, path: string): RecordedCall[] {
  return recorded.filter(
    (call) => call.method === method && call.url === `${apiBase}${path}`,
  );
}
