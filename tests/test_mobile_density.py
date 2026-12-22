"""D149's guard: the phone's three shared rules cannot be deleted quietly."""

from __future__ import annotations

import re
from pathlib import Path

from support import ROOT
CSS = ROOT / "frontend" / "src" / "index.css"
KIT = ROOT / "frontend" / "src" / "components" / "ui" / "kit.ts"
HEADER = ROOT / "frontend" / "src" / "components" / "ui" / "EntityHeader.tsx"
DESIGN = ROOT / "spec" / "DESIGN.md"


def text(path: Path) -> str:
    assert path.exists(), f"{path} is missing"
    return path.read_text(encoding="utf-8")


def flat(value: str) -> str:
    """The text with its line breaks collapsed, so a wrap cannot fail a clause."""
    return " ".join(value.split())


def css_rule(selector: str) -> str:
    """The declaration block of the first `selector { … }` in the stylesheet."""
    body = text(CSS)
    match = re.search(rf"{re.escape(selector)}\s*\{{([^}}]*)\}}", body)
    assert match, f"index.css has no `{selector} {{ … }}` rule"
    return match.group(1)


def test_the_root_is_17px_on_a_phone_and_nothing_else_is_set_on_it() -> None:
    """Mobile density: `html { font-size: 17px }` below `md`, and only `font-size`."""
    body = text(CSS)
    media = re.search(
        r"@media\s*\(max-width:\s*47\.99rem\)\s*\{(.*?)\n\}", body, re.DOTALL
    )
    assert media, "index.css has no `@media (max-width: 47.99rem)` block"
    inside = flat(media.group(1))
    assert "html" in inside, "the phone media block does not address `html`"
    assert "font-size: 17px" in inside.replace("font-size:17px", "font-size: 17px"), (
        "the phone root size is not 17px — DESIGN.md's Mobile density section names "
        "the number, and every `rem` step on every page follows it"
    )
    # The rule allows one property here and no others: never a second colour scheme,
    # never a spacing reset.
    declarations = [
        line.split(":", 1)[0].strip()
        for line in media.group(1).splitlines()
        if ":" in line and not line.strip().startswith(("/*", "*"))
    ]
    assert set(declarations) == {"font-size"}, (
        f"the phone media block sets {sorted(set(declarations))}; Mobile density allows "
        "only `font-size` on `html`"
    )


def test_a_chip_row_does_not_wrap_below_md() -> None:
    """Mobile density: a chip, tab or range row is one line that scrolls sideways."""
    kit = flat(text(KIT))
    start = kit.find("export const chipRow =")
    assert start >= 0, "kit.ts no longer exports `chipRow`"
    value = kit[start : kit.find(";", start)]
    for clause in (
        "overflow-x-auto",
        "snap-x",
        "[scrollbar-width:none]",
        "md:flex-wrap",
    ):
        assert clause in value, (
            f"`chipRow` lost `{clause}`; a wrapped row of chips reads as a paragraph "
            "and pushes the content it labels off the screen"
        )


def _header_block(hook: str) -> str:
    """The flattened source from one `data-header-*` hook to the next one's start."""
    header = flat(text(HEADER))
    start = header.find(f'{hook}=""')
    assert start >= 0, f"EntityHeader no longer marks `{hook}`"
    ends = [
        header.find(f'{other}="', start + 1)
        for other in (
            "data-header-tint",
            "data-header-row",
            "data-header-cover",
            "data-header-head",
            "data-header-meta-row",
        )
    ]
    stop = min([index for index in ends if index > start] or [len(header)])
    return header[start:stop]


def test_the_entity_header_puts_a_small_cover_beside_the_title() -> None:
    """Pattern 6: cover at w-24 beside the name, growing at 34rem and 55rem."""
    classes = _header_block("data-header-row")
    assert "grid" in classes.split(), (
        "the header row is no longer a grid, so the phone is back to one flex row"
    )
    assert "grid-cols-[auto_minmax(0,1fr)]" in classes, (
        "the thumbnail and the head are no longer the two columns of row 1"
    )
    assert "@min-[34rem]:grid-rows-[auto_1fr]" in classes, (
        "the header row does not grow its two-row grid at the header's own 34rem "
        "(D29: the header answers its own width, never the window's)"
    )
    assert "@min-[34rem]:gap-x-7" in classes and "@min-[34rem]:gap-y-1" in classes, (
        "the 34rem header spacing no longer matches pattern 6's wider cover"
    )
    assert "@min-[48rem]" not in classes, (
        "the header row still carries the retired 48rem breakpoint"
    )
    for window_breakpoint in ("sm:", "md:"):
        assert f"{window_breakpoint}flex-row" not in classes, (
            f"the header row answers the window at `{window_breakpoint}`; D29 says a "
            "media query answers the window, not the header"
        )
    assert "flex-row" not in classes, (
        "the header row is one flex row again — the phone's 209px title column is the "
        "shape the owner reported"
    )

    cover = _header_block("data-header-cover")
    assert "col-start-1" in cover and "row-start-1" in cover, (
        "the thumbnail is not the first column of row 1"
    )
    assert "w-24" in cover, (
        "the cover does not start at the approved `w-24` beside the name"
    )
    assert "@min-[34rem]:row-span-2" in cover, (
        "the art does not span both rows at the 34rem container width"
    )
    assert "@min-[34rem]:w-44" in cover, (
        "the cover does not grow to `w-44` at the header's own 34rem"
    )
    assert "@min-[55rem]:w-56" in cover, (
        "the cover does not grow to `w-56` at the header's own 55rem"
    )
    assert "@min-[48rem]" not in cover, (
        "the cover still carries the retired 48rem breakpoint"
    )

    head = _header_block("data-header-head")
    assert "col-start-2" in head and "row-start-1" in head, (
        "the title block is not beside the thumbnail in row 1"
    )
    assert "min-w-0" in head, (
        "the title block lost its shrink room, so a long name can push the grid wide"
    )

    meta = _header_block("data-header-meta-row")
    assert "col-span-2" in meta and "row-start-2" in meta, (
        "the meta line, prose and actions are not a full-width second row, so something "
        "still sits in the thumbnail's column"
    )
    assert "@min-[34rem]:col-span-1" in meta and "@min-[34rem]:col-start-2" in meta, (
        "at 34rem the meta row does not move under the title in column 2 while the art "
        "spans both rows"
    )


def test_design_still_holds_the_section_these_rules_come_from() -> None:
    """The guard is worth nothing if the section it guards was edited away."""
    design = flat(text(DESIGN))
    assert "## Mobile density" in design, "DESIGN.md has no Mobile density section"
    for clause in (
        "Root size: `html { font-size: 17px }` below `md`",
        "Volume group headings wrap, with the count and chevron on the second row",
        "Long chip and range rows scroll sideways",
        "Follow pattern 6 for cover sizing",
    ):
        assert clause in design, f"Mobile density lost its clause `{clause}`"
    for clause in (
        "Start at `w-24` beside the name with metadata, prose and controls spanning both columns below",
        "At a container width of 34rem the art spans both rows at `w-44`, growing to `w-56` at 55rem",
    ):
        assert clause in design, f"Pattern 6 lost its clause `{clause}`"


#: D185: the volume group row (pattern 1) and the phone's two-line head.
VOLUME_ROW = ROOT / "frontend" / "src" / "components" / "ui" / "VolumeGroupRow.tsx"

VOLUME_HOOKS = (
    "data-volume-row",
    "data-volume-head",
    "data-volume-meta",
    "data-volume-actions",
)


def _volume_block(hook: str) -> str:
    """The flattened source from one `data-volume-*` hook to the next hook's start."""
    row = flat(text(VOLUME_ROW))
    start = row.find(f'{hook}=""')
    assert start >= 0, f"VolumeGroupRow no longer marks `{hook}`"
    ends = [row.find(f'{other}="', start + 1) for other in VOLUME_HOOKS]
    stop = min([index for index in ends if index > start] or [len(row)])
    return row[start:stop]


def _volume_classes(hook: str) -> list[str]:
    """The first `className` inside that hook's block, as tokens."""
    match = re.search(r'className=(?:"([^"]*)"|[{]`([^`]*)`[}])', _volume_block(hook))
    assert match, f"the `{hook}` element has no readable className"
    return (match.group(1) or match.group(2)).split()


def test_the_volume_group_row_puts_the_count_on_its_own_line_on_a_phone() -> None:
    """D185: below 48rem the group head is two rows, and the desktop line is untouched."""
    row = _volume_classes("data-volume-row")
    # The desktop line, exactly what DESIGN.md's pattern 1 writes — nothing moved.
    desktop = [token for token in row if not token.startswith("max-[48rem]:")]
    assert desktop == [
        "flex",
        "flex-wrap",
        "items-baseline",
        "gap-x-2.5",
        "gap-y-0.5",
    ], f"the desktop head line changed: {desktop}"
    assert "max-[48rem]:grid" in row, (
        "the phone head is one line again — the count keeps its width and the title is "
        "the part that gives way, which is the owner's report"
    )
    assert "max-[48rem]:grid-cols-[minmax(0,1fr)_auto]" in row, (
        "the phone head is not the two-column grid row 1 and row 2 need"
    )
    assert "max-[48rem]:flex-nowrap" not in row, (
        "D149's nowrap is back alongside the grid, and the count is sharing the title's line"
    )

    head = _volume_classes("data-volume-head")
    assert "max-[48rem]:col-start-1" in head and "max-[48rem]:row-start-1" in head, (
        "the volume name is not row 1's first column, so it cannot take the full width"
    )
    assert "min-w-0" in head, (
        "the volume name lost its shrink room, so a long title pushes the grid wide"
    )
    assert "[overflow-wrap:anywhere]" in head, (
        "the volume name does not wrap long words onto new lines, so a long title is "
        "clipped or pushes the count"
    )
    assert "truncate" not in head and "whitespace-nowrap" not in head, (
        "the volume name truncates or refuses to wrap again; Mobile density says "
        "volume names get enough lines to stay distinct"
    )
    meta = _volume_classes("data-volume-meta")
    assert "max-[48rem]:col-start-1" in meta and "max-[48rem]:row-start-2" in meta, (
        "the mono count is not on its own line under the name — row 2, column 1"
    )
    actions = _volume_classes("data-volume-actions")
    assert "ml-auto" in actions, (
        "the chevron is not pushed to the far edge from 48rem up"
    )
    assert "max-[48rem]:col-start-2" in actions and "max-[48rem]:row-start-2" in actions, (
        "the chevron does not join the count on row 2"
    )
