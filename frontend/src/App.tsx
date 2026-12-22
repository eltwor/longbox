import {
  lazy,
  Suspense,
  useEffect,
  useLayoutEffect,
  useState,
  type FormEvent,
} from "react";

import { ApiError, onUnauthorized, openSession } from "./api";
import { routeCommitted } from "./lib/viewTransition";
import { LibraryPage } from "./LibraryPage";
import { useRoute } from "./router";

/**
 * The component kitchen, dev only.
 *
 * Loaded lazily and only when `import.meta.env.DEV` is true, so a production
 * build never parses it and never fetches its chunk. The path is a hash path like
 * every other route (M26), which is why it reads `#/__kitchen` in the address
 * bar.
 */
const Kitchen = import.meta.env.DEV
  ? lazy(() => import("./kitchen/Kitchen"))
  : null;

/**
 * D90: the motion reel, one card per D59-D63 animation, replayable and slowable.
 *
 * The same gate as the kitchen, for the same reason: it is a dev tool that reads the
 * app's own transitions, and a production build must not carry it. Two sub-addresses
 * live under it — the reel itself and the route demo's arrival — so the route matcher
 * takes the prefix rather than one exact path.
 */
const MotionReel = import.meta.env.DEV
  ? lazy(() => import("./kitchen/MotionReel"))
  : null;

/**
 * D98: the cover-tint prototype, behind the kitchen's own gate.
 *
 * A dev tool that reads real shelf volumes and shows a mock entity header in the
 * colour of each cover — the Part B trial, before any real page changes. Loaded the
 * same way as the kitchen and the reel: `DEV` only, so a production build carries
 * neither the file nor a route to it.
 */
const TintReel = import.meta.env.DEV
  ? lazy(() => import("./kitchen/TintReel"))
  : null;

export const KITCHEN_PATH = "/__kitchen";
export const MOTION_PATH = "/__kitchen/motion";
export const TINT_PATH = "/__kitchen/tint";

/**
 * The one screen that is not the library: the gate.
 *
 * `spec/M27` puts every API route behind a signed session token. A browser has
 * no token until the owner pastes the secret once; after that the gate's cookie
 * carries it for a month and this panel never appears again. There are no
 * accounts, so there is no email field, no "forgot password", nothing to
 * register — one input and one button, in the tokens `DESIGN.md` records for
 * inputs and the primary button.
 */
function UnlockPanel({ onUnlocked }: { onUnlocked: () => void }) {
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !secret.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await openSession(secret);
      setSecret("");
      onUnlocked();
    } catch (reason) {
      setError(
        reason instanceof ApiError && reason.status === 401
          ? "That secret is not the one."
          : "The gate did not open. Try again.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      data-session-panel
      className="mx-auto flex min-h-screen max-w-md flex-col justify-center px-6"
    >
      <h1 className="font-display text-[2.5rem] font-medium leading-[1.1] tracking-[-0.01em] text-accent">
        Longbox
      </h1>
      <p className="mt-2 text-sm text-muted">
        This instance is gated. Paste the session secret to open it.
      </p>
      <form onSubmit={submit} className="mt-6 flex items-center gap-2">
        <input
          data-session-secret
          type="password"
          autoComplete="current-password"
          aria-label="Session secret"
          value={secret}
          onChange={(event) => setSecret(event.target.value)}
          placeholder="session secret"
          className="min-w-0 flex-1 rounded-md border border-line bg-surface px-3 py-2 text-sm text-body placeholder:text-muted focus:border-accent focus:outline-none"
        />
        <button
          type="submit"
          data-session-unlock
          disabled={busy || !secret.trim()}
          className="rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-[#1b1720] transition-colors hover:bg-accent-soft disabled:opacity-40"
        >
          Unlock
        </button>
      </form>
      {error ? (
        <p role="alert" data-session-error className="mt-3 text-sm text-rose-400">
          {error}
        </p>
      ) : null}
    </div>
  );
}

/**
 * P1: the app proper. No read decides the gate any more — the route's own
 * protected requests surface a 401 here, centrally, and the unlock remounts the
 * app so a direct route retries the reads it was refused. The full shelf is not
 * one of those reads: it loads only where a consumer asks for it (P1).
 */
function LibraryApp() {
  const [gated, setGated] = useState(false);
  const [session, setSession] = useState(0);

  useEffect(() => onUnauthorized(() => setGated(true)), []);

  if (gated) {
    return (
      <UnlockPanel
        onUnlocked={() => {
          setGated(false);
          // A new key remounts the app: every view re-runs its own reads with
          // the token the gate just issued, which is the retry a direct route
          // needs. openSession's POST also cleared the store, so nothing stale
          // is served on the way back.
          setSession((value) => value + 1);
        }}
      />
    );
  }
  return <StartedApp key={session} />;
}

/**
 * The un-gated app: the route renders on its own reads. P6a (D52 revised): no
 * screen is warmed at startup — a signed-in Library spends its requests on the
 * visible gallery and the unread bell, and every other page warms on navigation
 * intent (a hover or a focus, `lib/routes.ts`) instead of competing at startup.
 * The keyed remount below is still what retries a direct route's reads after an
 * unlock.
 */
function StartedApp() {
  return <LibraryPage />;
}

export default function App() {
  const route = useRoute();

  // D57: tell the navigate wrapper that this route is on screen. It runs in a layout
  // effect, before paint, so a View Transition can resolve its "after" snapshot at the
  // moment the new view is actually in the DOM — and it runs for every route, including
  // the first, where nobody is waiting. See `lib/viewTransition.ts`.
  useLayoutEffect(() => {
    routeCommitted(route);
  }, [route]);

  if (MotionReel && route.path.startsWith(MOTION_PATH)) {
    return (
      <Suspense fallback={null}>
        <MotionReel path={route.path} />
      </Suspense>
    );
  }

  if (TintReel && route.path === TINT_PATH) {
    return (
      <Suspense fallback={null}>
        <TintReel />
      </Suspense>
    );
  }

  // Before anything fetches: the kitchen is a dev tool with sample data, and it
  // must not ask the API for a library it does not use.
  if (Kitchen && route.path === KITCHEN_PATH) {
    return (
      <Suspense fallback={null}>
        <Kitchen />
      </Suspense>
    );
  }

  return <LibraryApp />;
}
