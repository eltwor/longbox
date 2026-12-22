import { useCallback, useEffect, useRef, useState } from "react";
import { IssueGallery } from "./IssueGallery";
import { AppNavigation, LibrarySections } from "./AppNavigation";
import { fetchLibrary, fetchUnreadCount, type ReadState } from "./api";
import { CharactersView } from "./CharactersView";
import { CreatorsView } from "./CreatorsView";
import { DiscoverView } from "./DiscoverView";
import { EditionsView } from "./EditionsView";
import { HistoryView } from "./HistoryView";
import { LibraryView } from "./LibraryView";
import { NotificationsView } from "./NotificationsView";
import { PendingView } from "./PendingView";
import { IssueView } from "./IssueView";
import { UpNextView } from "./UpNextView";
import {
  HOME,
  currentRoute,
  destination,
  formatHash,
  navigate,
  parseHash,
  redirectOf,
  useRoute,
  type RouteParams,
  type View,
} from "./router";
import { SearchView } from "./SearchView";
import { Toast as ToastBanner, type ToastState } from "./Toast";
import type { LibraryData, LibraryIssue } from "./types";
import { errorMessage } from "./lib/errors";

export function LibraryPage({ data }: { data?: LibraryData }) {
  // P1: the shelf's issues load only where a consumer asks for them — the
  // Editions picker below, and the Issues gallery, which reads its own copy.
  // A caller that already holds the shelf hands it over as `data` and nothing
  // is asked; `null` means "not loaded yet". The Library's own page is a card
  // gallery that asks /library/gallery for what it shows (D3).
  const [issues, setIssues] = useState<LibraryIssue[] | null>(data?.issues ?? null);
  const [toast, setToast] = useState<ToastState | null>(null);
  // R3: the header bell's unread badge; refreshed on mount, route changes and
  // after the inbox's read/dismiss actions. No background polling.
  const [unreadCount, setUnreadCount] = useState(0);
  // The address bar is the source of truth for where we are. The shelf and its
  // filters stay in this component's state, so a URL is enough to come back.
  const route = useRoute();
  const target = destination(route.path);
  const view: View = target.view;
  const openIssueId = target.issueId;

  // D146: `#/gallery` no longer names a view. The route table already folds an
  // unknown path onto the Library, so the shelf paints either way; this rewrites
  // the address too, so a reload (or Back, which replaces rather than pushes) does
  // not resurrect a page that is gone.
  const retired = redirectOf(route.path);
  useEffect(() => {
    if (retired !== null) navigate({ path: retired, params: {} }, { replace: true });
  }, [retired]);

  // P1: the edition issue picker reads the full shelf, so it asks for it the
  // moment it needs it — while its filter holds a query — not when the Editions
  // tab or a book's pane opens. The read goes through the client cache, so it
  // joins the Issues gallery's own ask when both are open. A failed read stores
  // nothing: the shelf stays unloaded, the refusal is said (the toast and the
  // picker's own line) instead of drawn as an empty shelf, and the next
  // keystroke asks again.
  const [shelfError, setShelfError] = useState<string | null>(null);
  const shelfLoading = useRef(false);

  const ensureShelf = useCallback(() => {
    if (issues !== null || shelfLoading.current) return;
    shelfLoading.current = true;
    setShelfError(null);
    fetchLibrary()
      .then((library) => {
        setIssues(library.issues);
      })
      .catch((reason: unknown) => {
        const message = errorMessage(reason);
        setShelfError(message);
        setToast({ kind: "error", message });
      })
      .finally(() => {
        shelfLoading.current = false;
      });
  }, [issues]);

  // Where an in-app Back returns to. A stack, because "the previous screen" is
  // not always a list: an issue page links to a character page, and Back from
  // there belongs on the issue page. Browser Back is separate — it walks the
  // same entries from the other side, and clears this stack because the reader
  // has already gone somewhere the stack does not know about.
  const backStack = useRef<string[]>([]);

  function go(path: string, params: RouteParams = {}): void {
    backStack.current.push(formatHash(currentRoute()));
    navigate({ path, params });
  }

  function goBack(fallback: string): void {
    const target = backStack.current.pop();
    // Replace rather than push: the detail screen is where the reader was, and
    // walking forward from the list back into it is not a place they asked for.
    navigate(parseHash(target ?? fallback), { replace: true });
  }

  useEffect(() => {
    const clear = () => {
      backStack.current = [];
    };
    window.addEventListener("popstate", clear);
    return () => window.removeEventListener("popstate", clear);
  }, []);

  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(null), 2000);
    return () => clearTimeout(timer);
  }, [toast]);

  // R3/R4/P3: one fresh count at mount and on each route change keeps the
  // bell's badge on the server's unread count, without loading any event
  // details. On `/notifications` and `/up-next` the view itself makes the one
  // fresh stream read and reports its count, so the header does not ask
  // twice. A failure leaves the badge alone; the view owns its own error
  // state.
  useEffect(() => {
    if (route.path === "/notifications" || route.path === "/up-next") return;
    let cancelled = false;
    fetchUnreadCount()
      .then((payload) => {
        if (!cancelled) setUnreadCount(payload.unread_count);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [route.path]);

  function showError(message: string) {
    setToast({ kind: "error", message });
  }

  function showSuccess(message: string) {
    setToast({ kind: "success", message });
  }

  // One refetch after a write, never per keystroke: the list counts come from
  // the server, and the shelf itself is 4,592 rows that were not touched.

  function applyReadState(state: ReadState) {
    setIssues((previous) =>
      previous === null
        ? previous
        : previous.map((issue) =>
            issue.canonical_issue_id === state.canonical_issue_id
              ? { ...issue, read: state.read, read_at: state.read_at }
              : issue,
          ),
    );
  }

  function openCharacter(characterId: number) {
    go(`/characters/${characterId}`);
  }

  return (
    <div className="min-h-screen bg-base pb-[var(--nav-clearance)] text-body">
      <AppNavigation view={view} unreadCount={unreadCount} go={go} />

      {/* D34: this is the page-level container. Every page-level `@min-*` rule —
          the card grids, the entity header, the page title — asks the content
          column this element establishes. Without it the nearest container above
          a wall was the card itself, and a container-query rule with no container
          ancestor never fires: at 1920 the Library drew its base two columns and
          the entity header stayed stacked. Cards keep their own `@container` for
          their internals; the nearest container wins. */}
      <main className="mx-auto max-w-7xl px-4 py-5 @container md:px-6 md:py-6">
        {(view === "issues" || view === "history" || view === "editions") && (
          <LibrarySections active={view} go={go} />
        )}
        {view === "issues" && (
          <IssueGallery onOpen={(id) => go(`/issues/${id}`)} onReadChange={applyReadState} />
        )}
        {view === "search" ? (
          <SearchView
            onOpenVolume={(cvVolumeId) => go(`/volumes/${cvVolumeId}`)}
            onOpenCharacter={(canonicalCharacterId) =>
              go(`/characters/${canonicalCharacterId}`)
            }
            onOpenCreator={(canonicalCreatorId) =>
              go(`/creators/${canonicalCreatorId}`)
            }
          />
        ) : null}
        {view === "discover" ? (
          <DiscoverView
            openVolumeId={target.volumeId}
            onOpenVolume={(cvVolumeId) =>
              cvVolumeId === null
                ? goBack("/discover")
                : go(`/volumes/${cvVolumeId}`)
            }
            onOpenIssue={(issueId) => go(`/issues/${issueId}`)}
            onOpenCreator={(canonicalCreatorId) => go(`/creators/${canonicalCreatorId}`)}
            onOpenCharacter={(canonicalCharacterId) =>
              go(`/characters/${canonicalCharacterId}`)
            }
          />
        ) : null}
        {view === "characters" ? (
          <CharactersView
            initialOpen={target.characterId}
            onOpenVolume={(cvVolumeId) => go(`/volumes/${cvVolumeId}`)}
            onOpenIssue={(issueId) => go(`/issues/${issueId}`)}
            onOpenChange={(characterId) =>
              characterId === null
                ? go("/characters")
                : go(`/characters/${characterId}`)
            }
            onFindPair={(characterId) =>
              go("/characters", { a: String(characterId) })
            }
          />
        ) : null}
        {view === "creators" ? (
          <CreatorsView
            initialOpen={target.creatorId}
            onOpenVolume={(cvVolumeId) => go(`/volumes/${cvVolumeId}`)}
            onOpenChange={(creatorId) =>
              creatorId === null ? go("/creators") : go(`/creators/${creatorId}`)
            }
            onOpenIssue={(issueId) => go(`/issues/${issueId}`)}
          />
        ) : null}
        {view === "editions" ? (
          <EditionsView
            issues={issues}
            onNeedShelf={ensureShelf}
            shelfError={shelfError}
            onOpenVolume={(cvVolumeId) => go(`/volumes/${cvVolumeId}`)}
            onOpenIssue={(issueId) => go(`/issues/${issueId}`)}
          />
        ) : null}
        {view === "pending" ? <PendingView /> : null}
        {view === "up-next" ? (
          <UpNextView
            onOpenVolume={(cvVolumeId) => go(`/volumes/${cvVolumeId}`)}
            onOpenList={(listId) =>
              go("/library", { tab: "lists", list: String(listId) })
            }
            onOpenAllLists={() => go("/library", { tab: "lists" })}
            onUnreadCount={setUnreadCount}
          />
        ) : null}
        {view === "notifications" ? (
          <NotificationsView
            onOpenVolume={(cvVolumeId) => go(`/volumes/${cvVolumeId}`)}
            onUnreadCount={setUnreadCount}
          />
        ) : null}
        {view === "history" ? (
          <HistoryView
            onOpenIssue={(issueId) => go(`/issues/${issueId}`)}
            onOpenVolume={(cvVolumeId) => go(`/volumes/${cvVolumeId}`)}
            onOpenEditions={(edition) =>
              go("/editions", {
                ed:
                  edition.kind === "custom"
                    ? `custom:${edition.id}`
                    : String(edition.id),
              })
            }
          />
        ) : null}
        {openIssueId !== null ? (
          <IssueView
            canonicalIssueId={openIssueId}
            onBack={() => goBack(HOME)}
            onOpenCharacter={openCharacter}
            onOpenIssue={(issueId) => go(`/issues/${issueId}`)}
            onOpenVolume={(cvVolumeId) => go(`/volumes/${cvVolumeId}`)}
            onOpenCreator={(canonicalCreatorId) =>
              go(`/creators/${canonicalCreatorId}`)
            }
            onReadChange={applyReadState}
          />
        ) : null}

        {view === "library" && openIssueId === null ? (
          <LibraryView go={go} onOpenVolume={(cvVolumeId) => go(`/volumes/${cvVolumeId}`)} />
        ) : null}
      </main>

      <ToastBanner toast={toast} />
    </div>
  );
}
