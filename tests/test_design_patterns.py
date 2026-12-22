"""D0b, D0c and D28 done-checks: the recipes and patterns match the patch lists."""

from __future__ import annotations

import re
from pathlib import Path

from support import ROOT
DESIGN = ROOT / "spec" / "DESIGN.md"


def text() -> str:
    return DESIGN.read_text(encoding="utf-8")


def section(name: str) -> str:
    """The body of a `## name` section, up to the next `## `."""
    body = text()
    head = f"## {name}\n"
    assert head in body, f"DESIGN.md has no `{head.strip()}` section"
    rest = body.split(head, 1)[1]
    cut = rest.find("\n## ")
    return rest if cut < 0 else rest[:cut]


def pattern(start: str) -> str:
    """The body of a `### …` pattern, including any `#### 13a`-style children."""
    body = text()
    assert start in body, f"DESIGN.md has no pattern heading starting `{start}`"
    rest = body.split(start, 1)[1]
    cuts = [at for at in (rest.find("\n### "), rest.find("\n## ")) if at >= 0]
    return rest[: min(cuts)] if cuts else rest


def flat(value: str) -> str:
    """The text with its line breaks collapsed, so a wrap cannot fail a clause."""
    return " ".join(value.split())


def recipes() -> dict[str, str]:
    """`| **Library** | … |` → {"Library": "…"}."""
    rows: dict[str, str] = {}
    for line in section("Page recipes").splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) >= 2 and cells[0].startswith("**"):
            label = cells[0].replace("**", "").strip()
            rows[label] = cells[1]
    assert rows, "the recipes table is empty"
    return rows


def recipe(label: str) -> str:
    """A recipe row by its label, ignoring a trailing "(shelf)"-style qualifier."""
    for key, row in recipes().items():
        if key == label or key.startswith(f"{label} ("):
            return flat(row)
    raise AssertionError(f"the recipes table has no {label!r} row")


# --- 1. Page recipes --------------------------------------------------------


def test_library_recipe_preserves_status_tags_and_pagination() -> None:
    body = recipe("Library")
    for part in ('status and tag dropdowns', 'Clear filters', 'volume grid', 'pagination', 'URL state'):
        assert part in body, part


def test_issues_recipe_preserves_search_and_read_filters() -> None:
    body = recipe("Issues")
    for part in ('series, title or number', 'read status dropdown', 'captioned issue grid', 'pagination'):
        assert part in body, part


def test_volume_reading_and_bulk_tools() -> None:
    body = recipe("Volume")
    for part in ('Cards or Table', 'range and jump', 'bulk table', 'Collected in', 'characters and credits'):
        assert part in body, part


def test_pair_picker_precedes_most_read() -> None:
    row = recipe("Characters")
    assert row.index("Pair picker") < row.index("Most read") < row.index("Show more")
    assert "scope dropdown" in row


def test_character_detail_results_before_aliases() -> None:
    row = recipe("Character")
    assert row.index("scope selector") < row.index("coverage") < row.index("grouped issues") < row.index("aliases capped at six")


def test_history_months_export_and_read_groups() -> None:
    body = recipe("History")
    for part in ('Export CSV', 'compact counts', 'months (3)', 'groups (1)', 'issue pills (2)'):
        assert part in body, part


# --- 2 and 3. Pattern 3 orders by size, pattern 10 loses the shelf sentence --


def test_month_groups_are_ordered_by_issue_count() -> None:
    body = pattern("### 3. Month accordion")
    assert "ordered by issue count descending, then by name" in body
    assert "ordered by label" not in body


def test_table_rule_no_longer_mentions_the_shelf_series_table() -> None:
    body = pattern("### 10. Table rules")
    assert "The shelf's series table" not in body
    assert "Never more than 5 columns" in body
    assert "No id columns" in body
    assert "No source columns" in body


# --- 4. Pattern 13, 13a and 13b --------------------------------------------


def test_issue_scroller_range_and_jump_contract() -> None:
    body = flat(pattern("### 13."))
    for part in ('snap points', 'w-32 md:w-40', 'reduced motion', 'First, Next unread and Latest', 'Only the selected range is mounted', '701–713'):
        assert part in body, part


def test_pattern_14_pair_picker() -> None:
    body = pattern("### 14. Pair picker")
    assert "grid grid-cols-1 gap-3 sm:grid-cols-2" in body
    assert "`Character`" in body
    assert "`Second character (optional)`" in body
    assert "24px round portrait" in flat(body)
    assert "`h-6 w-6 shrink-0 rounded-full object-cover`" in body
    assert "**8 rows**" in body
    assert "text-xs text-dim" in body
    assert "ml-auto font-mono text-xs tabular-nums text-muted" in body
    assert "shadow-[0_20px_60px_-20px_rgba(0,0,0,0.9)]" in body
    assert "`disabled:opacity-40`" in body
    assert '"A + B"' in body
    assert "`128 issues · 29 volumes`" in body


# --- 6 and 7. Plain-English copy, and the pluralise rule --------------------


def test_pattern_12_forbids_plumbing_jargon_in_prose() -> None:
    body = pattern("### 12. Hide the plumbing")
    assert "**Copy is plain English too.**" in body
    banned = flat(body)
    for word in ("crosswalk", "canonical", "index", "matched in our own tables"):
        assert f'"{word}"' in banned, f"the copy rule does not ban {word!r}"
    assert "one dim mono line" in body


def test_layout_has_the_pluralise_rule() -> None:
    body = section("Layout")
    assert "Counts are pluralised, always" in body
    assert '`pluralise(1, "issue")`' in body
    assert '"1 issue"' in body and '"2 issues"' in body
    assert '"1 issues" is a defect' in body


# --- No token and no component changed --------------------------------------


def test_approved_palette() -> None:
    body = text()
    for token, value in {
        "--color-base": "#141416",
        "--color-surface": "#1c1c20",
        "--color-raised": "#26262b",
        "--color-line": "#343439",
        "--color-line-soft": "#29292e",
        "--color-body": "#f0ede7",
        "--color-muted": "#aaa8ae",
        "--color-dim": "#98969f",
        "--color-accent": "#b9a6e5",
        "--color-accent-soft": "#d4c5f3",
    }.items():
        assert f"`{token}` | `{value}`" in body, f"{token} moved"


def test_approved_component_recipes() -> None:
    body = section("Components")
    for component in ("Volume card", "Issue card", "Table", "Buttons", "Inputs", "Chips",
                      "Filter selectors", "Tabs", "Modal", "Toast", "State badge", "Progress"):
        assert f"**{component}.**" in body
    for part in ("450/691", "4px corners", "0 3px 10px", "accessible label",
                 "rounded-md border border-line", "z-[100]", "text-[0.68rem]", "bg-accent"):
        assert part in flat(body)


def test_patterns_one_to_twelve_survive() -> None:
    body = text()
    for number in range(1, 13):
        assert f"\n### {number}. " in body, f"pattern {number} is gone"


# --- D0c: the editorial pass (ten edits) ------------------------------------


def test_reviewed_type_roles() -> None:
    body = source("components/ui/kit.ts")
    for part in ('text-[1.875rem]', '@min-[48rem]:text-[2rem]', 'text-[2.625rem]', 'text-[2.125rem]', 'text-[1.625rem]', 'font-display text-xl font-medium', 'text-xs tabular-nums'):
        assert part in body, part


def test_label_size_uses_rem() -> None:
    roles = section("Type")
    assert "text-[0.65rem] uppercase tracking-[0.12em]" in roles
    assert not re.search(r"text-\[\d+(?:\.\d+)?px\]", roles)


def test_tabular_newsreader_roles() -> None:
    body = flat(section("Type"))
    for part in ('lining tabular Newsreader', 'figure strip', 'hero issue number', 'tabular mono'):
        assert part in body, part


def test_compact_figure_strip() -> None:
    body = source("components/ui/FigureStrip.tsx")
    for part in ('items.slice(0, 3)', 'grid-flow-col auto-cols-fr', '@min-[36rem]:flex', 'figureStripNumber', 'data-pulse', 'item.label'):
        assert part in body, part


def test_gallery_card_links_and_read_control() -> None:
    body = source("components/ui/IssueCard.tsx")
    for part in ('data-morph-source', 'aspect-[450/691]', 'data-issue-link', 'data-read-toggle', 'aria-pressed={read}', 'aria-busy', 'aria-label', 'data-failed', 'data-no-cover'):
        assert part in body, part


def test_portrait_monogram_and_identity() -> None:
    body = source("components/ui/PortraitCard.tsx")
    for part in ('aspect-[3/4]', 'initials(name).slice(0, 1)', 'placeholder={placeholder}', 'aria-hidden="true"', 'realName', 'issueCount', 'readCount'):
        assert part in body, part


def test_reading_and_activity_recipes() -> None:
    assert "first unread issue in stored order" in recipe("Up next")
    assert "Opening an item changes neither read state nor notifications" in recipe("Up next")
    assert "Open and Dismiss" in recipe("Notifications")
    assert "Viewing the page writes nothing" in recipe("Notifications")
    assert "grouping, ordering and selection" in recipe("Reading lists")


def test_d0c_pattern_3_trades_the_track_for_a_day_strip() -> None:
    body = flat(pattern("### 3. Month accordion"))
    assert "Day strip" in body
    # One cell per day, three absolute tints, nothing for a day with no reads.
    assert "one cell per day of the month" in body
    assert "`bg-accent/20` for one issue" in body
    assert "`bg-accent/45` for two or three" in body
    assert "`bg-accent/80` for four or more" in body
    assert "no fill at all for a day nothing was read on" in body
    assert "steps are **absolute**" in body
    # The scaled track and its spec are gone.
    assert "Track:" not in body
    assert "busiest month of the period on screen" not in body
    assert "bg-raised` with its fill" not in body


def test_d0c_empty_states_are_a_serif_sentence_and_one_action() -> None:
    body = flat(section("Page patterns"))
    assert "**Empty states.**" in body
    assert "One sentence in the Prose line role" in body
    assert "then **one** action" in body
    assert "empty state is the skeleton's" in flat(pattern("### 4. Grouped issue list"))


def test_d0c_the_font_note_names_the_package_and_its_axes() -> None:
    body = section("Type")
    assert "**The package, not a CDN.**" in body
    assert "@fontsource-variable/newsreader" in body
    for entry in ("`opsz.css`", "`opsz-italic.css`", "`wght-italic.css`", "`index.css`"):
        assert entry in body, f"the note lost {entry}"
    assert "Never a `<link>` to a CDN" in body
    assert "font-optical-sizing: auto" in body

# --- 6. D28: the spec, reconciled with what D27 built ----------------------


def test_entity_header_tracks_available_width() -> None:
    body = source("components/ui/EntityHeader.tsx")
    for part in ('w-24', '@min-[34rem]:row-span-2', '@min-[34rem]:w-44', '@min-[55rem]:w-56', '@min-[34rem]:col-span-1'):
        assert part in body, part


def test_captions_follow_unobscured_artwork() -> None:
    for name, caption in (("VolumeCard", "data-card-caption"), ("IssueCard", "text-left text-sm"), ("PortraitCard", "<h3")):
        card = source(f"components/ui/{name}.tsx")
        assert card.index("data-morph-source") < card.index(caption)
        assert "shadowVolume" in card
        assert "cardScrim" not in card and "bg-gradient" not in card


def test_d28_the_kitchen_passes_are_widths_not_grids() -> None:
    layout = section("Layout")
    body = flat(layout)
    assert "**The dev kitchen (`#/__kitchen`, dev only).**" in body
    assert "*width* \u2014 `@container` at full width, `@container mx-auto w-full md:w-1/2`" in body
    assert "`@container mx-auto w-[360px] max-w-full`" in body
    # The one-child-grid defect is named, so nobody rebuilds it.
    assert "only child is the whole sample stream" in body
    assert "a layout defect dressed as a test range" in body
    assert "`cardGrid`, `cardGridDense`" in body
    # And the mobile header rule the kitchen shows.
    assert "icon-only below `md` and icon plus label from `md` up" in body


def test_d45_the_icon_family_has_no_exception() -> None:
    """D45 retired the kitchen's Lucide sample: one family, said without a caveat."""
    source = section("Source")
    body = flat(source)
    assert "**Icons are the Ionic set.**" in body
    assert "`react-icons/io5`" in body
    assert "does not mix families" in body
    # The exception is gone, and the paragraph says how it went, so nobody re-adds it.
    assert "There is no exception" in body
    assert "D45 retired" in body
    assert "`IoDownloadOutline`" in body
    assert "`LuDownload`" in body  # named as retired, never as allowed
    assert "it becomes" not in body
    assert "Until then" not in body


def test_d28_the_type_paragraph_is_no_longer_a_promise_to_load_the_italic() -> None:
    body = flat(section("Type"))
    # D0d imported the pair; the spec says so instead of asking for it next time.
    assert "`index.css` imports the pair that carries both" in body
    assert "the app currently imports only the upright face" not in body
    assert "a synthesized oblique is not the Prose line" in body


# --- 7. D30: the list and grid pages carry the language, not px sizes -------

#: D146 dropped the Gallery page, so the wall's own source is gone; the pages below are
#: the ones that still carry the language.
D30_PAGES = (
    "LibraryView.tsx",
    "SearchView.tsx",
    "DiscoverView.tsx",
    "HistoryView.tsx",
)


def test_d30_no_px_sized_label_survives_on_a_page() -> None:
    """A pixel size is not a type role: every one of them is a rem step now."""
    for name in D30_PAGES:
        source = (ROOT / "frontend" / "src" / name).read_text(encoding="utf-8")
        for px in ("text-[9px]", "text-[10px]", "text-[11px]"):
            assert px not in source, f"{name} still carries {px}"
        assert "text-[0.65rem]" in source or "label" in source, (
            f"{name} does not reach for the Uppercase label role"
        )


def test_d30_the_pages_use_the_shared_empty_state_and_figure_strip() -> None:
    """Pattern 15 and the skeleton's empty state are components, not copies."""
    library = (ROOT / "frontend" / "src" / "LibraryView.tsx").read_text(encoding="utf-8")
    history = (ROOT / "frontend" / "src" / "HistoryView.tsx").read_text(encoding="utf-8")
    for name, source in (("Library", library), ("History", history)):
        assert "FigureStrip" in source and "data-figure" in library
        assert 'from "./components/ui/EmptyState"' in source, f"{name} has no empty state"
    assert 'from "./components/ui/FigureStrip"' in history
    assert 'data-kit-pattern="figure-strip"' in library
    gallery = (ROOT / "frontend" / "src" / "IssueGallery.tsx").read_text(encoding="utf-8")
    assert "<IssueGridCard" in gallery and "<EmptyState" in gallery
    volume = (ROOT / "frontend" / "src" / "VolumeView.tsx").read_text(encoding="utf-8")
    assert "aspect-[450/691]" not in volume, "the volume page draws its own card"
    for page in ("SearchView.tsx", "DiscoverView.tsx"):
        source = (ROOT / "frontend" / "src" / page).read_text(encoding="utf-8")
        assert 'from "./components/ui/EmptyState"' in source, f"{page} has no empty state"


D31_PAGES = (
    "VolumeView.tsx",
    "IssueView.tsx",
    "CharacterPage.tsx",
    "CreatorsView.tsx",
    "CreatorPage.tsx",
    "EditionsView.tsx",
    "OwnedEditions.tsx",
    "BrowseEditions.tsx",
)


def test_d31_no_px_sized_label_survives_on_an_entity_page() -> None:
    """D31's sweep: the entity pages carry the rem label role, never a pixel size."""
    for name in D31_PAGES:
        source = (ROOT / "frontend" / "src" / name).read_text(encoding="utf-8")
        for px in ("text-[9px]", "text-[10px]", "text-[11px]"):
            assert px not in source, f"{name} still carries {px}"


def test_d31_the_entity_pages_carry_their_recipe_piece() -> None:
    """Every D31 item is a component or a token role, not a copy of one."""
    def page(name: str) -> str:
        return (ROOT / "frontend" / "src" / name).read_text(encoding="utf-8")

    # Volume: 13a's two rows — heading + Jump group on one line, ranges on their own.
    volume = page("VolumeView.tsx")
    assert 'aria-label="Issue layout"' in volume and 'aria-label="Filter issues"' in volume, "the volume page draws no heading row"
    assert "sectionTitle" in volume, "the Issues heading is not the section heading role"
    assert "data-scroller" not in volume, "the volume page still lays out the scroller row"
    # Issue: the hero takes the figure settings.
    assert "figure" in page("IssueView.tsx"), "the issue hero is not a figure"
    # Character: strip, capped aliases, coverage under the tabs, no header counts.
    character = page("CharacterPage.tsx")
    assert 'from "./components/ui/FigureStrip"' in character
    assert 'from "./components/ui/EmptyState"' in character
    assert "cap={6}" in character, "aliases are not capped at six"
    assert "data-coverage" in character
    assert "data-counts" not in character, "the character header still prints a sentence"
    # Creator: the pane opens itself from md up, and only from md up.
    creators = page("CreatorsView.tsx")
    assert "(min-width: 48rem)" in creators
    assert "window.innerWidth >= 768" in creators
    # Editions: the empty cases are the shared component.
    for name in ("OwnedEditions.tsx", "BrowseEditions.tsx"):
        assert 'from "./components/ui/EmptyState"' in page(name), f"{name} has no empty state"
# --- 8. D32: the spec, reconciled with D29's container queries -------------


def test_counts_wrap_inside_title_cell() -> None:
    body = source("components/ui/PageHeader.tsx")
    for part in ('flex flex-wrap', 'data-page-meta', 'tabular-nums', '[overflow-wrap:anywhere]', 'data-page-actions', '@min-[48rem]:w-auto'):
        assert part in body, part


def test_cover_grid_uses_container_breakpoints() -> None:
    grid = source("components/ui/kit.ts").split("export const volumeGrid =", 1)[1].split(";", 1)[0]
    assert "grid-cols-2" in grid
    for columns, width in enumerate((28, 38, 49, 60, 72), start=3):
        assert f"@min-[{width}rem]:grid-cols-{columns}" in grid
    for page in ("LibraryView", "IssueGallery", "DiscoverView", "CharactersView"):
        assert "volumeGrid" in source(page + ".tsx")


def test_portrait_identity_and_counts_wrap() -> None:
    caption = source("components/ui/PortraitCard.tsx").split("data-morph-source", 1)[1]
    assert "[overflow-wrap:anywhere]" in caption
    assert "line-clamp" not in caption and "truncate" not in caption
    assert caption.index("<h3") < caption.index("realName") < caption.index("readCount")


def test_scroll_arrows_are_accessible_and_reduce_motion() -> None:
    body = source("components/ui/ScrollRow.tsx")
    for part in ('aria-label="Scroll left"', 'aria-label="Scroll right"', 'size-10', 'hidden', 'md:flex', 'prefersReducedMotion() ? "auto" : "smooth"', 'snap-x', 'overflow-x-auto'):
        assert part in body, part


def test_gallery_read_control_has_touch_target() -> None:
    body = source("components/ui/IssueCard.tsx")
    for part in ('size-10', 'md:size-9', 'IoCheckmarkCircle', 'IoEllipseOutline', 'if (!busy)', 'aria-pressed'):
        assert part in body, part


def test_figure_scopes() -> None:
    body = flat(pattern("### 15."))
    for part in ('all reads', 'months and busiest month', 'read and on shelf', 'read on the shelf', 'Filter', 'zero values'):
        assert part in body, part


def test_d32_pagination_is_one_tight_row() -> None:
    """D29's fifth fix, which its own drift list left out."""
    skeleton = flat(section("Page patterns"))
    assert "**Pagination.** `mt-6 flex flex-wrap items-center gap-2`" in skeleton
    assert "one tight row, not the" in skeleton
    assert "`page 2 of 195`" in skeleton
    assert "`disabled:opacity-40`" in skeleton

# --- 9. D34: the page-level container ---------------------------------------


def source(name: str) -> str:
    """A frontend source file, as text — a class list is what this pins."""
    return (ROOT / "frontend" / "src" / name).read_text(encoding="utf-8")


def test_page_container_and_mobile_clearance() -> None:
    page = source("LibraryPage.tsx")
    assert '<main className="mx-auto max-w-7xl px-4 py-5 @container md:px-6 md:py-6">' in page
    assert "pb-[var(--nav-clearance)]" in page
    assert "scroll-padding-bottom: var(--nav-clearance)" in source("index.css")
    assert "Grid widths follow the nearest container" in flat(section("Layout"))


def test_discover_uses_shared_cover_grid() -> None:
    page = source("DiscoverView.tsx")
    assert 'data-discover-grid="true" className={volumeGrid}' in page
    assert "<DiscoverCard" in page and "grid-cols-" not in page
    assert "<VolumeCard" in source("components/ui/DiscoverCard.tsx")


def test_d34_the_overlay_is_portalled_out_of_the_containers() -> None:
    """A container is a containing block for `position: fixed`."""
    modal = source("Modal.tsx")
    assert 'from "react-dom"' in modal
    assert "createPortal(" in modal
    assert "document.body," in modal
    assert "layout-containment box is the containing" in flat(modal)
    assert "instead of the window" in flat(modal)


# --- 8. D50: one icon family, enforced in the code as well as the spec ------


def icon_families() -> dict[str, list[str]]:
    """Every `react-icons/<family>` the app's own source imports, with its files."""
    found: dict[str, list[str]] = {}
    for path in sorted((ROOT / "frontend" / "src").rglob("*")):
        if path.suffix not in {".ts", ".tsx"} or path.name.endswith(".test.tsx"):
            continue
        relative = str(path.relative_to(ROOT / "frontend" / "src"))
        for chunk in path.read_text(encoding="utf-8").split('from "react-icons/')[1:]:
            found.setdefault(chunk.split('"', 1)[0], []).append(relative)
    return found


def test_d50_the_description_pencil_is_the_ionic_set() -> None:
    """D44 reached for Font Awesome's pencil; D50 hands it back to the Ionic set."""
    pencil = source("components/ui/DescriptionEditor.tsx")
    assert 'from "react-icons/io5"' in pencil
    assert "<IoPencilOutline" in pencil
    # The retired glyph is allowed to be *named* in the comment that retires it, and
    # never to be rendered or imported: `<FaRegEdit` and the family import, not `Fa`.
    assert "<FaRegEdit" not in pencil
    assert 'from "react-icons/fa"' not in pencil
    # One family, everywhere the app renders a glyph.
    families = icon_families()
    assert set(families) == {"io5"}, families


# --- 10. M0: the Motion section ----------------------------------------------

#: The motion tokens, and the only values they may hold: five durations and three
#: curves. The names are Tailwind's namespaces, not the ones the queuing block used:
#: `duration-*` resolves `--transition-duration-*` and `ease-*` resolves `--ease-*`, so
#: a bare `--duration-base` would be a variable no utility reads and no pixel moves.
#:
#: D106 added the last two: an enter that moves runs its fade at `fast` and its movement
#: at `move`, on `ease-move`, so the fade is over while the element is still travelling.
MOTION_TOKENS = {
    "--transition-duration-press": "80ms",
    "--transition-duration-fast": "150ms",
    "--transition-duration-base": "200ms",
    "--transition-duration-slow": "300ms",
    "--transition-duration-move": "320ms",
    "--ease-out": "cubic-bezier(0.22, 1, 0.36, 1)",
    "--ease-in": "cubic-bezier(0.4, 0, 1, 1)",
    "--ease-move": "cubic-bezier(0.25, 1, 0.5, 1)",
}

#: Every surface the recipes table has to answer for.
MOTION_SURFACES = (
    "Mark-read",
    "Toggles",
    "Progress",
    "Tabs",
    "Filter swap",
    "Cover fade-in",
    "Skeleton",
    "Route change, shared cover",
    "Accordion",
    "Popover",
    "Modal",
    "Toast",
    "Scroller landing ring",
    "Master-detail, desktop",
    "Master-detail, mobile",
    "Pair picker",
    "Background job",
)


def theme_block() -> str:
    """The `@theme` block of the global stylesheet, without its braces."""
    css = (ROOT / "frontend" / "src" / "index.css").read_text(encoding="utf-8")
    assert "@theme {" in css, "index.css has no @theme block"
    return css.split("@theme {", 1)[1].split("\n}", 1)[0]


def motion_recipes() -> dict[str, str]:
    """The `| Surface | Enter | Exit | Duration |` rows, keyed by surface."""
    rows: dict[str, str] = {}
    for line in section("Motion").splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) != 4 or cells[0] in {"Surface", "---"}:
            continue
        rows[cells[0].split(" (", 1)[0]] = " | ".join(cells[1:])
    assert rows, "the Motion recipes table is empty"
    return rows


def test_m0_the_stylesheet_declares_every_motion_token() -> None:
    """A duration is a token, or it is a number somebody guessed at 2am."""
    block = theme_block()
    for token, value in MOTION_TOKENS.items():
        assert f"{token}: {value};" in block, f"index.css does not declare {token}: {value}"
    # And no dead twin: `--duration-base` next to `--transition-duration-base` reads
    # like a token, resolves in no utility, and emits nothing. Declarations only —
    # the comment above the block is allowed to name the one that does not work.
    declared = [
        line.split(":", 1)[0].strip()
        for line in block.splitlines()
        if line.strip().startswith("--")
    ]
    dead = [name for name in declared if name.startswith("--duration-")]
    assert not dead, f"index.css declares tokens no utility reads: {dead}"


def test_m0_the_spec_declares_the_same_tokens() -> None:
    """The stylesheet and the spec cannot disagree about a duration."""
    tokens = flat(section("Tokens"))
    for token, value in MOTION_TOKENS.items():
        assert f"`{token}` | `{value}`" in tokens, f"DESIGN.md lost {token}"


def test_m0_one_rule_picks_the_duration() -> None:
    """Enters are `base`, exits are `fast`, presses are `press` — stated once."""
    tokens = flat(section("Tokens"))
    assert "enters are `base`, exits are `fast` — about 25% shorter" in tokens
    assert "presses are `press`" in tokens
    assert "The classes are `duration-press`, `duration-fast`, `duration-base`" in tokens
    # The namespace note, because the token names are not the obvious ones.
    assert "`duration-*` resolves\n`--transition-duration-*`" in section("Tokens")
    assert "`--duration-base`\nin the block would be a variable no utility reads" in section(
        "Tokens"
    )


def test_m0_the_motion_rules_are_all_stated() -> None:
    """The eight rules, verbatim, so a later edit cannot quietly drop one."""
    body = flat(section("Motion"))
    for clause in (
        (
            "Animate `transform`, `opacity`, `background-color`, `border-color`, "
            "`color` and `outline-color`."
        ),
        "Progress is `scaleX` on an `origin-left` element, never `width`.",
        (
            "An accordion may animate `grid-template-rows` (`0fr` → `1fr`, the child "
            "`overflow-hidden`) and nothing else layout-related."
        ),
        (
            "`transition-all` is forbidden, and so is any arbitrary duration "
            "(`duration-[160ms]`)."
        ),
        "Every animation is user-initiated.",
        (
            "Nothing animates on first paint, on route mount, or when data arrives — the "
            "image fade-in and the skeleton pulse are the two exceptions"
        ),
        "D52's cache renders a route from memory",
        "No animation on a list of more than 100 nodes.",
        (
            "`prefers-reduced-motion: reduce` sends transform, size and scroll durations "
            "to `0.01ms`, and skips View Transitions and `scroll-behavior: smooth` "
            "entirely."
        ),
        "The skeleton stays a pulse; the spinner stops.",
        "Skeletons are an opacity pulse, never a gradient shimmer",
        "Two keyframe loops exist and no others",
    ):
        assert clause in body, f"the Motion rules lost: {clause}"


def test_m0_the_recipes_cover_every_surface() -> None:
    """Every surface the app animates has a row: enter, exit, duration, easing."""
    rows = motion_recipes()
    missing = sorted(set(MOTION_SURFACES) - set(rows))
    assert not missing, f"the Motion recipes table has no row for {missing}"
    # The curves are stated once for the table, and only a row that deviates names
    # one: 17 copies of `ease-out` would be 17 chances to disagree.
    assert "the enter curve is `ease-out` and the exit curve is `ease-in`" in flat(
        section("Motion")
    )
    for surface, row in rows.items():
        enter, leave, timing = row.split(" | ")
        assert enter and leave, f"{surface}: enter and exit both have to be described"
        # A token duration, or one of the two keyframe loops the rules allow.
        assert any(
            word in timing
            for word in ("press", "fast", "base", "slow", "1s", "1.6s")
        ), f"{surface}: the duration column names no token"


def test_m0_no_transition_all_and_no_arbitrary_duration() -> None:
    """The enforcement half of the rule, over the app's own source."""
    source_root = ROOT / "frontend" / "src"
    offenders: list[str] = []
    for path in sorted(source_root.rglob("*")):
        if path.suffix not in {".ts", ".tsx"} or path.name.endswith(".test.tsx"):
            continue
        relative = path.relative_to(ROOT / "frontend")
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for forbidden in ("transition-all", "duration-["):
                if forbidden in line:
                    offenders.append(f"{relative}:{number}: {forbidden}")
    assert not offenders, "DESIGN.md Motion forbids these: " + "; ".join(offenders)


def test_d106_no_off_token_duration_or_blanket_transition_in_a_class() -> None:
    """Step 2 of the block: the leftovers that made an enter read as a fade."""
    source_root = ROOT / "frontend" / "src"
    forbidden = ("duration-300", "duration-500", "transition-all", "md:transition-none")
    offenders: list[str] = []
    for path in sorted(source_root.rglob("*")):
        if path.suffix not in {".ts", ".tsx"} or ".test." in path.name:
            continue
        relative = path.relative_to(source_root).as_posix()
        text = path.read_text(encoding="utf-8")
        for pattern in (CLASSNAME_VALUE, CLASS_CONSTANT):
            for match in pattern.finditer(text):
                value = next(
                    (group for group in reversed(match.groups()) if group is not None),
                    "",
                )
                for word in forbidden:
                    if word in value:
                        line = text.count("\n", 0, match.start()) + 1
                        offenders.append(f"{relative}:{line}: {word}")
    assert not offenders, (
        "D106: these are the pre-token numbers and the blanket transitions; nothing may"
        " carry one: " + "; ".join(sorted(set(offenders)))
    )
    # And the two that shipped with a whitelist reason: the card frames and their cover
    # zooms moved to `duration-slow`, which is the 300ms DESIGN.md already named and the
    # nearest token to the 500ms the zoom had. Nothing else needs an exemption.
    assert "duration-slow" in (source_root / "components" / "ui" / "kit.ts").read_text(
        encoding="utf-8"
    )


#: D96: the only three places a transition may name `transform` alone. Each animates
#: an inline `style.transform` — a `scaleX` progress bar, the tab underline — which is
#: that property, and none of them uses a `translate-*`/`scale-*`/`rotate-*` utility, so
#: there is no other property to name.
INLINE_TRANSFORM_SITES = {
    "components/ui/JobTrack.tsx",
    "components/ui/Tabs.tsx",
    "OwnedEditions.tsx",
    # D103's read-progress fill, which is D62's own shape and moves by `scaleX`.
    "components/ui/EntityHeader.tsx",
}

#: The properties Tailwind v4's movement utilities actually set.
MOVEMENT_PROPERTIES = ("translate", "scale", "rotate")


def test_d96_a_transition_that_moves_names_the_properties_that_move() -> None:
    """The owner's Firefox/Edge report: only opacity animated, the movement snapped."""
    source_root = ROOT / "frontend" / "src"
    offenders: list[str] = []
    for path in sorted(source_root.rglob("*")):
        if path.suffix not in {".ts", ".tsx"} or ".test." in path.name:
            continue
        relative = path.relative_to(source_root).as_posix()
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            # 1. arbitrary property lists, and the hand-written shorthand D65 uses.
            for pattern in (r"transition-\[([^\]]*)\]", r"\[transition:([^\]]*)\]"):
                for match in re.finditer(pattern, line):
                    declared = {
                        part.split("_var(")[0].split("_")[0].strip()
                        for part in match.group(1).split(",")
                    }
                    if "transform" not in declared:
                        continue
                    missing = [
                        name for name in MOVEMENT_PROPERTIES if name not in declared
                    ]
                    if missing:
                        offenders.append(
                            f"{relative}:{number}: names transform without {missing}"
                        )
            # 2. the shorthand utility that can only ever name one property.
            if (
                relative not in INLINE_TRANSFORM_SITES
                and re.search(r'"[^"]*transition-transform[^"]*"', line)
            ):
                offenders.append(f"{relative}:{number}: transition-transform")
    assert not offenders, (
        "D96: a movement utility needs its own property transitioned: "
        + "; ".join(offenders)
    )


# --- 10. D57a: the visible-defect sweep ------------------------------------


def test_hero_balances_and_shrinks() -> None:
    kit = source("components/ui/kit.ts")
    assert "title.length > 40 ? heroTitleCompact : heroTitle" in kit
    assert "text-balance" in kit
    header = source("components/ui/EntityHeader.tsx")
    assert "titleClamp = false" in header
    assert 'title={typeof title === "string" ? title : undefined}' in header


def test_d57a_the_editor_is_an_allowance_not_a_pattern() -> None:
    """Item 5's choice: the cover editor keeps its Modal, and the spec admits it."""
    body = flat(text())
    assert "`confirm`/`alert` and **edit dialogs**" in body
    assert "a dialog with no\nstate to change" in text()


def test_scoped_read_counts() -> None:
    assert "read on the shelf" in source("LibraryView.tsx")
    assert 'title: "Read all time"' in source("HistoryView.tsx")
    assert "data-page-meta" not in source("LibraryView.tsx")


def test_d57a_the_overflow_menu_holds_actions_only() -> None:
    body = flat(pattern("### 9. Overflow menu"))
    assert "**Actions only.**" in body
    assert "never a form" in body
    assert "beside the line it sets" in body


def test_d57a_a_range_label_names_its_band() -> None:
    body = flat(pattern("### 13. Issue scroller"))
    assert "**A label names the band it covers**" in body
    assert "the last ending at its **true last issue**, `701–713`" in body
    assert "`#1000000`" in body
    assert "`616a`" in body


def test_read_state_keeps_art_in_colour() -> None:
    card = source("components/ui/IssueCard.tsx")
    assert "grayscale" not in card and "opacity-45" not in card
    assert "read ? IoCheckmarkCircle : IoEllipseOutline" in card
    assert "data-read-marker" in card


def test_d57a_a_row_action_waits_for_the_row() -> None:
    body = flat(pattern("### 1. Volume group row"))
    assert "dimmed to `opacity-40` until the row is hovered" in body
    assert "`group-focus-within`" in body
    assert "full at all times below `md`" in body


def test_gallery_search_and_filter_state() -> None:
    gallery = source("IssueGallery.tsx")
    assert 'params.state === "read" || params.state === "unread" ? params.state : "all"' in gallery
    assert "const SIZE = 48" in gallery
    assert 'aria-label="Search issues"' in gallery and 'aria-label="Read status"' in gallery
    assert 'syncParams({ q: event.target.value, page: "" }, "/issues")' in gallery
    assert "matched aliases and disambiguation" in recipe("Search")


# --- 14. D98/D103: one contextual colour, and only on an entity page -------------
#
# Part B proposes a rule the app does not have yet: a page may take one colour from the
# thing it is about — the cover's dominant colour — and spend it on a wash, a glow, a
# hover border and a bar. DESIGN.md records "no second accent colour", so this is the
# one place a colour is per page, and the whole rule is therefore the scope: if a
# `--tint` appears outside the entity page that set it, the app now has a colour nobody
# declared.
#
# Until the rollout milestone the only entity page is the kitchen prototype. That is
# what this test pins, in both directions: the prototype may set it, and every real
# page must still be ignorant of the word.

#: The one file that may set `--tint`. It sets it on an `.entity-page` root.
#: The files a rollout may put `--tint` in, each for one reason.
TINT_SETTERS = (
    # The three entity pages: one assignment each, on the `.entity-page` root.
    "VolumeView.tsx",
    "IssueView.tsx",
    "CharacterPage.tsx",
    # The header reads it (wash, glow, progress fill) and names the fallback.
    "components/ui/EntityHeader.tsx",
    # The two scoped rules that give a page's cards and read chips the colour.
    "index.css",
    # The payload's type, where the field is declared and nothing is drawn.
    "api/issues.ts",
    "api/volumes.ts",
    # The prototype, unchanged: it is where the look was decided.
    "kitchen/TintReel.tsx",
)

#: The pages that must never know the word. A wall is a list of many things and none
#: of them is "the thing this page is about": Discover and the Library are catalogues,
#: History is a diary, Search is a query, and the nav is furniture.
TINT_FREE_PAGES = (
    "LibraryView.tsx",
    "HistoryView.tsx",
    "SearchView.tsx",
    "DiscoverView.tsx",
)

#: The reel's numbers, typed here because they are the milestone's and not the
#: component's: a rollout that renames a token has to change this line on purpose.
TINT_WASH = (
    "radial-gradient(60% 80% at 15% 0%, "
    "color-mix(in srgb, var(--tint) 18%, transparent), transparent)"
)
TINT_GLOW = "0 0 40px -10px color-mix(in srgb, var(--tint) 25%, transparent)"
#: D112: the wash's top edge fades in rather than starting at full alpha on the box's
#: own edge. Typed here for the same reason as the wash itself.
TINT_WASH_MASK = "linear-gradient(to bottom, transparent, black 22%)"


def test_d103_a_tint_is_set_on_an_entity_page_root_and_nowhere_else() -> None:
    """`--tint` lives on the three entity pages and nowhere else, both directions."""
    source_root = ROOT / "frontend" / "src"
    offenders: list[str] = []
    for path in sorted(source_root.rglob("*")):
        if path.suffix not in {".ts", ".tsx", ".css"} or ".test." in path.name:
            continue
        relative = path.relative_to(source_root).as_posix()
        if "--tint" in path.read_text(encoding="utf-8") and relative not in TINT_SETTERS:
            offenders.append(relative)
    assert not offenders, (
        "D103: --tint is the entity page's own colour, set on the page and read inside "
        f"it; it may appear in {', '.join(TINT_SETTERS)} only. These also carry it: "
        f"{offenders}"
    )

    for name in TINT_FREE_PAGES:
        assert "--tint" not in source(name), (
            f"{name} references --tint; a wall has no subject to take a colour from"
        )


def test_d103_each_entity_page_sets_one_tint_on_its_entity_page_root() -> None:
    """One assignment per page, on the root, with the accent as the fallback."""
    for name, panel in (
        ("VolumeView.tsx", 'data-view-panel="volume"'),
        ("IssueView.tsx", 'data-view-panel="issue"'),
        ("CharacterPage.tsx", 'data-view-panel="character"'),
    ):
        body = source(name)
        assert body.count('"--tint"') == 1, f"{name} sets the tint more than once"
        assert 'className="entity-page"' in body, f"{name} has no .entity-page root"
        opening = body.index('"--tint"')
        assert panel in body[opening - 600 : opening], (
            f"{name}'s tint is not set on the panel root"
        )
        # The fallback is the rule, not a kindness: a page with no colour of its own
        # wears the app's only accent.
        _head, _, tail = body.partition('"--tint"')
        assert "entityTint(" in tail[:240], f"{name} sets a tint with no fallback"
    assert "var(--color-accent)" in source("components/ui/EntityHeader.tsx"), (
        "the no-tint fallback moved out of the header"
    )


def test_d103_the_header_paints_the_reels_wash_glow_and_fill() -> None:
    """The look the owner approved, on the real header, with the reel's own numbers."""
    header = source("components/ui/EntityHeader.tsx")
    assert TINT_WASH in header, "the wash is not the milestone's"
    assert TINT_GLOW in header, "the cover glow is not the milestone's"
    assert "var(--tint)" in header, "the header does not read the page's colour"
    reel = source("kitchen/TintReel.tsx")
    assert TINT_WASH in reel and TINT_GLOW in reel, "the prototype drifted from the page"
    # The wash arrives over `duration-base` from transparent, not on the first paint.
    assert "opacity-0" in header and "duration-base" in header, "the wash does not arrive"
    assert "data-tint-wash" in header and "data-tint-glow" in header
    # D112: the top edge is a mask, so the wash's strongest alpha is not sitting on the
    # header's own edge. The gradient is unchanged; the reel wears the same mask.
    assert TINT_WASH_MASK in header, "the wash has no top-edge fade"
    assert "maskImage" in header and "WebkitMaskImage" in header, (
        "the mask is not applied to the wash element"
    )
    assert TINT_WASH_MASK in reel, "the prototype's wash has no top-edge fade"


def test_d103_the_progress_bar_sits_under_the_badge_row_and_is_the_title_blocks_width() -> None:
    """The bar the owner asked for, in the place and at the width he asked for."""
    header = source("components/ui/EntityHeader.tsx")
    assert header.index("{badge ?") < header.index("data-tint-progress-track"), (
        "the bar is not under the badge row"
    )
    track = header.index("data-tint-progress-track")
    assert "w-full" in header[track : track + 400], (
        "the track is not the title block's width"
    )
    # D112: `bg-raised`, not DESIGN.md's Progress `bg-base`. The page's own background
    # is what the wash fades into, so a `bg-base` track vanished at the end where it
    # runs past the wash; `raised` is the app's unfilled surface and reads over both.
    assert "bg-raised" in header[track : track + 400], (
        "the track is the page's own background again and will vanish past the wash"
    )
    assert "bg-base" not in header[track : track + 400], (
        "the track still names the background token"
    )
    fill = header.index("data-tint-progress=")
    assert "scaleX(" in header[fill : fill + 400], "the fill does not move by scaleX"
    assert "origin-left" in header[fill : fill + 400], "the fill does not grow from the left"
    assert 'background: "var(--tint)"' in header[fill : fill + 800], (
        "the fill is not the page's colour"
    )
    # The read line stays: the bar is a second reading of the same two numbers.
    volume = source("VolumeView.tsx")
    assert "data-read-line" in volume, "the read line was replaced"
    assert "readProgress=" in volume, "the volume page passes no progress"


def test_d103_the_two_scoped_rules_are_the_pages_colour() -> None:
    """Cards and read chips answer the tint, and only inside an entity page."""
    css = source("index.css")
    assert ".entity-page [data-issue-frame]:hover" in css, "card hover borders are not tinted"
    assert "color-mix(in srgb, var(--tint) 60%, transparent)" in css
    assert '.entity-page [data-pill-state="read"]' in css, "read chips are not tinted"
    assert "color-mix(in srgb, var(--tint) 15%, transparent)" in css
    # No declaration in the stylesheet paints text with the tint: the handshake is a
    # fill and a border, never a `color`.
    for rule in css.split("}"):
        if "var(--tint)" not in rule:
            continue
        for declaration in rule.split(";"):
            if ":" not in declaration:
                continue
            if declaration.split(":", 1)[0].split()[-1] == "color":
                raise AssertionError(
                    f"a text colour comes from the tint: {declaration.strip()}"
                )
    # The hero title keeps the accent: a tint is a light, never a typeface.
    assert "heroTitleFor" in source("components/ui/EntityHeader.tsx")


# --- 11. D99: one element, one transition ----------------------------------

#: What counts as a transition declaration: the colour and fade utilities the recipes
#: name, an arbitrary property list, and the hand-written shorthand D65 uses.
#:
#: A *variant* is not a second declaration: `md:transition-none` and
#: `motion-reduce:transition-none` override the same property inside a media query,
#: which is a deliberate "not here", not two lists fighting within one rule. The
#: lookbehind is what tells them apart.
TRANSITION_DECLARATION = re.compile(
    r"(?<![\w:-])(?:"
    r"transition-(?:colors|opacity|transform|all|none)\b|"
    r"transition-\[[^\]]*\]|"
    r"\[transition:[^\]]*\]|"
    r"transition(?![\w-])"
    r")"
)

#: A `className` written as a plain string or as a template literal.
CLASSNAME_VALUE = re.compile(r'className=(?:"([^"]*)"|\{`([^`]*)`\})', re.DOTALL)

#: A class string bound to a name — `const ownedToggleBase = `…`` — which an element
#: then spreads. A pin that read only `className=` would call that element clean.
CLASS_CONSTANT = re.compile(
    r"(?:export )?const (\w+)[^=]*=\s*(?:`([^`]*)`|\"([^\"]*)\")"
)


def class_constants(source_root: Path) -> dict[str, int]:
    """How many transition declarations each named class string in the app carries."""
    found: dict[str, int] = {}
    for path in sorted(source_root.rglob("*")):
        if path.suffix not in {".ts", ".tsx"} or ".test." in path.name:
            continue
        text = path.read_text(encoding="utf-8")
        for match in CLASS_CONSTANT.finditer(text):
            name = match.group(1)
            value = match.group(2) if match.group(2) is not None else match.group(3)
            found[name] = max(
                found.get(name, 0), len(TRANSITION_DECLARATION.findall(value))
            )
    return found


def declarations_in(value: str, constants: dict[str, int]) -> int:
    """How many transition declarations one element's class value carries."""
    referenced = sum(constants.get(name, 0) for name in re.findall(r"\$\{(\w+)\}", value))
    literal = TRANSITION_DECLARATION.findall(re.sub(r"\$\{[^}]*\}", "", value))
    return len(literal) + referenced


def test_d99_one_element_names_one_transition_list() -> None:
    """Two `transition-*` utilities on one element: only the later one survives."""
    source_root = ROOT / "frontend" / "src"
    constants = class_constants(source_root)
    offenders: list[str] = []
    for path in sorted(source_root.rglob("*")):
        if path.suffix not in {".ts", ".tsx"} or ".test." in path.name:
            continue
        relative = path.relative_to(source_root).as_posix()
        text = path.read_text(encoding="utf-8")
        for pattern in (CLASSNAME_VALUE, CLASS_CONSTANT):
            for match in pattern.finditer(text):
                value = next(
                    (group for group in reversed(match.groups()) if group is not None),
                    "",
                )
                count = declarations_in(value, constants)
                if count < 2:
                    continue
                line = text.count("\n", 0, match.start()) + 1
                named = match.group(1) if pattern is CLASS_CONSTANT else "className"
                offenders.append(f"{relative}:{line}: {named}, {count} declarations")
    assert not offenders, (
        "D99: one element names one transition declaration, or the later one wins the"
        " cascade and the other snaps: " + "; ".join(offenders)
    )

# --- 15. D136: the overflow panel is anchored, and its clamp is measured ----------


def test_d136_the_overflow_panel_is_anchored_and_measured() -> None:
    """D136: `right-0` is the placement, and the clamp is arithmetic on real boxes."""
    source = (ROOT / "frontend" / "src" / "components" / "ui" / "OverflowMenu.tsx").read_text(
        encoding="utf-8"
    )
    assert "absolute right-0 top-11" in source, (
        "the panel lost its anchor: without `right-0` an absolute box with `auto` insets"
        " sits at its static position and runs off the right of the window"
    )
    # Placed against the block it is really in, measured from its own box.
    assert "offsetParent" in source, (
        "the clamp must read the panel's containing block, which is a transformed"
        " ancestor once D116's slide is on the pane"
    )
    assert "node.offsetWidth > 0" in source and "node.offsetWidth;" in source, (
        "the clamp must measure the panel's layout box: the trigger's rect does not know"
        " its width, and the painted rect is shrunk by the enter's `scale`"
    )
    assert 'const host = (node?.offsetParent as HTMLElement | null) ?? wrapper.current' in source
    # The width is `13rem`, from the root font size — the 208px is the no-layout fallback.
    assert "export const PANEL_REM = 13;" in source
    assert "PANEL_WIDTH_PX" in source
    assert "parseFloat(getComputedStyle(document.documentElement).fontSize)" in source
    assert "w-52" in source, "the panel's class is the width of record"
    # A measured placement must not be trusted to be a width, so never `205`/`208` again.
    assert "Math.min(width, viewport.width - margin * 2)" in source, (
        "the fallback clamp caps the panel at the window's own width"
    )
    # Idempotent: the inline placement is cleared for the one synchronous read, or a
    # second pass reads a panel it already moved as one that needs no move.
    assert "node.style.left" in source, (
        "the clamp must read the panel's natural pose, not the one it already set"
    )

# Caption badges sit below artwork and use the normal text palette.


def test_no_shadow_on_caption_text() -> None:
    assert "--text-shadow-cover" not in theme_block()
    assert "text-shadow:" not in source("index.css")


def test_ongoing_badge_uses_caption_and_header_colours() -> None:
    badge = source("components/ui/OngoingBadge.tsx")
    assert 'onCard ? "text-muted" : "text-accent-soft"' in badge
    assert "if (current !== true) return null" in badge
    assert 'data-ongoing-label="true">Ongoing' in badge
    assert "onCard" in source("components/ui/VolumeCard.tsx")


def test_d131_no_other_surface_prints_a_text_shadow() -> None:
    """Caption text must remain legible without an artwork shadow."""
    holders = [
        path.name
        for path in (ROOT / "frontend" / "src").rglob("*")
        if path.suffix in {".tsx", ".ts", ".css"}
        # A spec names the class to assert it; only drawn surfaces count.
        and ".test." not in path.name
        and "text-shadow-" in path.read_text(encoding="utf-8")
    ]
    assert holders == [], (
        f"unexpected text shadow: {sorted(holders)}"
    )

def test_every_figure_strip_label_is_one_word_and_never_repeats_its_figure() -> None:
    """D161: a strip label is one word, carries no digit, and is never computed."""
    root = ROOT / "frontend" / "src"
    offenders: list[str] = []
    for path in sorted(root.rglob("*.tsx")):
        if "kitchen" in path.parts:
            continue
        source = path.read_text(encoding="utf-8")
        for piece in source.split("<FigureStrip")[1:]:
            block = piece.split("/>", 1)[0]
            for line in block.splitlines():
                if "label:" not in line:
                    continue
                value = line.split("label:", 1)[1]
                for stop in (",", "}"):
                    value = value.split(stop, 1)[0]
                value = value.strip()
                if not (value.startswith('"') and value.endswith('"')):
                    offenders.append(f"{path.name}: {value} is computed, not a word")
                    continue
                word = value.strip('"')
                if " " in word or any(character.isdigit() for character in word):
                    offenders.append(f"{path.name}: {word!r} is not one word")
    assert not offenders, (
        "a FigureStrip label is one word and carries no digit "
        "(DESIGN.md, Mobile density, figure strip): " + "; ".join(offenders)
    )


def test_d160_the_mobile_hero_is_two_rows_and_the_thumbnail_opens_a_lightbox() -> None:
    """D160: below `md` the entity header is the book beside the words, then the words."""
    header = source("components/ui/EntityHeader.tsx")

    # Row 1 is the thumbnail (column 1) beside the label/title/name (column 2).
    row = header.index('data-header-row=""')
    assert "grid-cols-[auto_minmax(0,1fr)]" in header[row : row + 600], (
        "the header does not draw two columns at the phone width"
    )
    assert "@min-[34rem]:grid-rows-[auto_1fr]" in header[row : row + 600]
    cover = header.index('data-header-cover=""')
    head = header.index('data-header-head=""')
    assert "row-start-1" in header[cover : cover + 500]
    assert "row-start-1" in header[head : head + 300], "the title is not in row 1"
    assert "w-24" in header[cover : cover + 500], "the phone thumbnail is not `w-24`"

    # Row 2 spans both columns, so nothing sits in the thumbnail's 80px.
    meta_row = header.index('data-header-meta-row=""')
    block = header[meta_row : meta_row + 300]
    assert "col-span-2" in block and "row-start-2" in block, (
        "the meta, prose and actions are not a full-width second row"
    )
    assert "hidden md:block" in header[meta_row : meta_row + 3000], (
        "the desktop meta line is not hidden below md"
    )

    # The compact pair: one sentence per fact, hidden from `md` up.
    for hook in ("data-compact-meta", "data-compact-read"):
        at = header.index(f'{hook}="')
        assert "md:hidden" in header[at : at + 300], f"{hook} is not phone-only"

    prose = header.split("data-entity-prose={", 1)[1]
    assert "aria-expanded={expanded}" in prose and "line-clamp-3" in prose
    assert "Show less" in prose and "Show more" in prose
    assert "node.scrollHeight > node.clientHeight" in header
    assert 'event.key === "Enter" || event.key === " "' in header
    assert "data-cover-zoom" not in header, "the overlay zoom button is back"
    assert "IoExpandOutline" not in header, "an expand glyph is back"
    img = header.index('"data-entity-cover": "true"')
    block = header[img : img + 700]
    assert 'role: "button"' in block and "tabIndex" in block, (
        "the cover image is not the button any more"
    )
    assert "View the cover of ${lightboxName}" in block, "the image lost its label"
    assert "cursor-zoom-in" in block
    assert "imageOnClick={openZoom}" in block and "imageOnKeyDown={zoomKeyDown}" in block, (
        "the image does not carry the lightbox handlers"
    )
    assert "if (wide) return;" not in header
    # The cover controls leave the image below md and sit in a row beneath it; from
    # md up they are the corner overlays again, at the same insets.
    controls = header.index('data-cover-controls=""')
    cblock = header[controls : controls + 500]
    assert "md:absolute" in cblock and "mt-2 flex" in cblock, (
        "the cover controls are not a static row below md and overlays from md up"
    )
    assert "absolute right-2 top-2" not in header, "a corner overlay survived"
    assert "absolute left-2 top-2" not in header, "a corner overlay survived"
    lightbox = source("components/ui/CoverLightbox.tsx")
    assert "data-cover-lightbox-image" in lightbox
    assert "Modal" in lightbox, "the lightbox is its own overlay rather than the app's"
    assert "addEventListener" not in lightbox, (
        "the lightbox re-implements the modal's own Escape and backdrop rules"
    )

    # Every EntityHeader page names its cover, so the dialog is labelled with the thing.
    for page in ("VolumeView.tsx", "IssueView.tsx", "CharacterPage.tsx"):
        assert "lightboxName" in source(page), f"{page} does not label its lightbox"


def test_d170_the_issue_hero_is_one_bare_date_and_the_caption_is_m_over_n() -> None:
    """D170: the Issue hero drops its counts line and prints one bare date, and the
    scroller's range caption is a single "M/N issues read in this range" pair.
    """
    issue = source("IssueView.tsx")
    lib = source("lib/issue.ts")
    scroller = source("components/ui/IssueScroller.tsx")

    assert "data-issue-counts" not in issue, "the counts span is still in the hero"
    assert "countsLine" not in issue, "the hero still calls countsLine"
    assert "max-[48rem]:truncate" not in issue, "the dates span still truncates below md"
    dates = issue.index("data-issue-dates")
    assert "datesLine(detail)" in issue[dates : dates + 200]
    assert 'return detail.store_date || detail.cover_date || "unknown";' in lib, (
        "datesLine is not one bare date, store first"
    )
    assert "Published" not in lib, "the date still carries a label"
    assert "countsLine" not in lib, "the issue lib still exports countsLine"

    assert "read in this range" in scroller, "the caption lost its M/N wording"
    assert "in this range ·" not in scroller, "the old two-part caption is still there"
    assert "data-range-caption" in scroller, "the caption has no hook for a spec"


def test_d160_the_issue_read_toggle_is_an_icon_the_width_of_a_finger() -> None:
    issue = source("IssueView.tsx")
    control = issue.split("data-read-control", 1)[1].split("</div>", 1)[0]
    assert "inline-flex max-w-full" in control and "min-w-0" in control
    assert 'aria-label="Read at"' in control and 'type="date"' in control
    assert 'data-read-toggle-label="true">' in control
    toggle = issue.index("data-read-toggle={")
    assert "h-4 w-4 md:h-3.5 md:w-3.5" in issue[toggle : toggle + 1400], (
        "the checkmark is not the phone's size at the phone width"
    )
    assert "aria-pressed" in issue[toggle : toggle + 1500]
    # The words leave the rendering below `md`, so the name has to come from somewhere:
    # `aria-label` prints the same string the hidden label prints.
    assert 'aria-label={detail.read ? "Read" : "Mark read"}' in issue[
        toggle : toggle + 1500
    ], "the read toggle has no accessible name below md"
    # 40px is the fingertip the header's other phone controls are measured in.
    assert "min-h-10" in issue[toggle : toggle + 1500], (
        "the read toggle is shorter than a fingertip"
    )
