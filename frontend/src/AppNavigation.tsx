import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  IoAlbumsOutline,
  IoTimeOutline,
  IoListOutline,
  IoGridOutline,
  IoBookOutline,
  IoChevronDownOutline,
  IoCompassOutline,
  IoMenuOutline,
  IoLibraryOutline,
  IoNotificationsOutline,
  IoSearchOutline,
} from "react-icons/io5";

import { plainClick } from "./components/ui/EntityLink";
import { menuMotion } from "./components/ui/OverflowMenu";
import { buttonIcon, shadowModal } from "./components/ui/kit";
import { NAV_QUERY, useMediaQuery } from "./lib/media";
import { durationMs, useReducedMotion } from "./lib/motion";
import { usePresence } from "./lib/presence";
import { prefetchRoute } from "./lib/routes";
import type { RouteParams, View } from "./router";

const labels: Record<View, string> = {
  issues: "Issues",
  search: "Search",
  library: "Library",
  discover: "Discover",
  characters: "Characters",
  creators: "Creators",
  editions: "Editions",
  history: "History",
  pending: "Pending",
  notifications: "Notifications",
  "up-next": "Up next",
};

const primary = [
  ["up-next", IoBookOutline],
  ["library", IoLibraryOutline],
  ["discover", IoAlbumsOutline],
] as const;
const explore: View[] = ["characters", "creators"];
const utilities: View[] = ["editions", "history", "pending"];

type NavigationProps = {
  view: View;
  go: (path: string) => void;
  unreadCount: number;
};

function routeEvents(item: View) {
  // The dashboard and inbox own their fresh reads.
  if (item === "up-next" || item === "notifications") return {};
  const warm = () => prefetchRoute(`#/${item}`);
  return { onMouseEnter: warm, onFocus: warm };
}

// Disclosure with ordinary links. Tab follows the document order and modified
// clicks keep the browser's link behaviour.
function NavGroup({
  view, go, items, label, children, className, above = false,
}: Omit<NavigationProps, "unreadCount"> & {
  items: View[];
  label: string;
  children: ReactNode;
  className: string;
  above?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const wrapper = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const presence = usePresence(open, durationMs("press"));
  const reduced = useReducedMotion();
  const id = `nav-${label.toLowerCase()}`;

  useEffect(() => setOpen(false), [view, above]);
  useEffect(() => {
    if (!open) return;
    function outside(event: PointerEvent) {
      if (!wrapper.current?.contains(event.target as Node)) setOpen(false);
    }
    function escape(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setOpen(false);
        trigger.current?.focus();
      }
    }
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  return (
    <div
      ref={wrapper}
      data-component="NavMenu"
      className="relative"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
    >
      <button
        ref={trigger}
        type="button"
        data-nav-toggle={label === "Menu" || undefined}
        aria-label={label}
        title={label}
        aria-controls={presence.mounted ? id : undefined}
        aria-expanded={open}
        className={className}
        onClick={() => setOpen((value) => !value)}
      >
        {children}
      </button>
      {presence.mounted ? (
        <div
          id={id}
          inert={!open}
          data-nav-menu={label}
          data-state={presence.phase}
          data-motion={reduced ? "instant" : "animate"}
          onTransitionEnd={presence.onTransitionEnd}
          className={`absolute z-50 max-h-[calc(100dvh-8rem)] w-44 max-w-[85vw] overflow-y-auto rounded-lg border border-line bg-surface p-1 ${shadowModal} ${menuMotion(presence, reduced)} ${above ? "right-2 bottom-full mb-2 origin-bottom-right" : "right-0 top-full mt-2 origin-top-right"}`}
        >
          {items.map((item) => (
            <a
              key={item}
              data-view={item}
              href={`#/${item}`}
              aria-current={view === item ? "page" : undefined}
              {...routeEvents(item)}
              onClick={(event) => plainClick(event, () => {
                setOpen(false);
                trigger.current?.focus();
                go(`/${item}`);
              })}
              className="flex min-h-10 items-center rounded-md px-3 text-sm transition-colors hover:bg-raised aria-[current=page]:text-accent"
            >
              {labels[item]}
            </a>
          ))}
        </div>
      ) : null}
    </div>
  );
}

export function AppNavigation({ view, go, unreadCount }: NavigationProps) {
  const wide = useMediaQuery(NAV_QUERY);
  const inLibrary = ["issues", "editions", "history"].includes(view);
  const surface = wide ? "wide" : "mobile";
  const navItem = wide
    ? "flex h-14 items-center gap-1.5 border-b-2 px-2 text-sm transition-colors"
    : "flex h-14 w-full flex-col items-center justify-center gap-1 border-t-2 text-xs transition-colors";
  const navStyle = (active: boolean) =>
    `${navItem} ${active ? "border-accent text-accent-soft" : "border-transparent text-muted hover:text-body"}`;

  return (
    <header className="sticky top-0 z-50 border-b border-line-soft bg-base">
      <div className="mx-auto flex max-w-7xl items-center justify-between gap-3 px-4 md:px-6">
        <a
          href="#/library"
          onClick={(event) => plainClick(event, () => go("/library"))}
          className="pt-1 font-display text-xl font-medium tracking-tight"
        >
          Longbox
        </a>
        <nav
          aria-label="Views"
          className={wide
            ? "flex items-center gap-4"
            : "fixed inset-x-0 bottom-0 grid grid-cols-4 border-t border-line-soft bg-base pb-[env(safe-area-inset-bottom)]"}
        >
          {primary.map(([item, Icon]) => (
            <a
              key={item}
              href={`#/${item}`}
              data-view={item === "up-next" ? undefined : item}
              aria-label={labels[item]}
              data-up-next-link={item === "up-next" ? surface : undefined}
              aria-current={view === item ? "page" : item === "library" && inLibrary ? "location" : undefined}
              className={navStyle(view === item || (item === "library" && inLibrary))}
              {...routeEvents(item)}
              onClick={(event) => plainClick(event, () => go(`/${item}`))}
            >
              {!wide && <Icon aria-hidden="true" className="size-5" />}
              {labels[item]}
            </a>
          ))}
          <NavGroup
            view={view} go={go} items={explore} label="Explore"
            className={navStyle(explore.includes(view))} above={!wide}
          >
            {!wide && <IoCompassOutline aria-hidden="true" className="size-5" />}
            Explore
            {wide && <IoChevronDownOutline aria-hidden="true" className="size-3" />}
          </NavGroup>
        </nav>
        <div className="flex items-center gap-1 py-1.5">
          <a
            href="#/search"
            data-view="search"
            title="Search"
            aria-label="Search"
            aria-current={view === "search" ? "page" : undefined}
            className={`${buttonIcon} aria-[current=page]:text-accent`}
            {...routeEvents("search")}
            onClick={(event) => plainClick(event, () => go("/search"))}
          >
            <IoSearchOutline aria-hidden="true" className="size-5" />
          </a>
          <a
            href="#/notifications"
            data-notifications-bell={surface}
            aria-label="Notifications"
            aria-description={unreadCount > 0 ? `${unreadCount} unread` : undefined}
            title="Notifications"
            aria-current={view === "notifications" ? "page" : undefined}
            onClick={(event) => plainClick(event, () => go("/notifications"))}
            className={`relative ${buttonIcon} aria-[current=page]:text-accent`}
          >
            <IoNotificationsOutline aria-hidden="true" className="size-5" />
            {unreadCount > 0 && (
              <span
                data-notification-badge="true"
                aria-hidden="true"
                className="absolute -right-1 top-0 min-w-4 rounded-md bg-accent px-1 text-center font-mono text-[0.65rem] font-semibold leading-4 tabular-nums text-surface"
              >
                {unreadCount}
              </span>
            )}
          </a>
          <NavGroup
            view={view} go={go} items={utilities} label="Menu"
            className={`${buttonIcon} aria-expanded:bg-raised ${utilities.includes(view) ? "bg-raised" : ""}`}
          >
            <IoMenuOutline aria-hidden="true" className="size-5" />
          </NavGroup>
        </div>
      </div>
    </header>
  );
}

const sections = [
  ["library", "Volumes", IoLibraryOutline],
  ["issues", "Issues", IoGridOutline],
  ["lists", "Lists", IoListOutline],
  ["editions", "Editions", IoAlbumsOutline],
  ["history", "History", IoTimeOutline],
] as const;

export function LibrarySections({ active, go, choose, listCount }: {
  active: (typeof sections)[number][0];
  go: (path: string, params?: RouteParams) => void;
  choose?: (tab: "all" | "lists") => void;
  listCount?: number;
}) {
  return (
    <nav aria-label="Library sections" className="mb-5 flex items-center justify-between gap-2 overflow-x-auto border-b border-line-soft @min-[32rem]:justify-start @min-[32rem]:gap-6">
      {sections.map(([key, title, Icon]) => {
        const path = key === "lists" ? "/library" : `/${key}`;
        const current = active === key;
        return (
          <a
            key={key}
            href={key === "lists" ? "#/library?tab=lists" : `#${path}`}
            aria-current={current ? "page" : undefined}
            className={`inline-flex min-h-10 shrink-0 items-center gap-1.5 border-b-2 focus-visible:-outline-offset-2 py-2 text-xs transition-colors @min-[32rem]:text-sm ${current ? "border-accent text-accent-soft" : "border-transparent text-muted hover:text-body"}`}
            onClick={(event) => plainClick(event, () => {
              if (current) return;
              if (choose && (key === "library" || key === "lists")) {
                choose(key === "lists" ? "lists" : "all");
              } else {
                go(path, key === "lists" ? { tab: "lists" } : {});
              }
            })}
          >
            <Icon aria-hidden="true" className="hidden size-4 @min-[36rem]:block" />
            {title}
            {key === "lists" && listCount !== undefined && (
              <span className="hidden text-xs tabular-nums text-dim @min-[32rem]:inline">{listCount}</span>
            )}
          </a>
        );
      })}
    </nav>
  );
}
