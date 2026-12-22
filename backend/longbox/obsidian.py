"""Obsidian frontmatter, emitted from one dictionary of values.

One-directional, so this owns the block's shape: key set, order, and YAML-safe values."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

#: The owner's own note template, in the order he reads it.
#:
#: This is his schema, not the exporter's convenience: he reorders any block that arrives
#: in another order by hand, so the order is the requirement. A key Longbox cannot fill
#: is still printed, as `null`, because a missing line is a line he has to type back in —
#: and the template is the shape a note has, not the shape this data happens to fill.
#:
#: Longbox fills `title`, `cover` and `app_url`. `status`, `rating` and `tags` are his
#: own judgment, written in Obsidian after the block lands, so they ship as `null`.
KEY_ORDER = (
    "title",
    "cover",
    "status",
    "rating",
    "tags",
    "app_url",
)


def scalar(value: Any) -> str:
    """One YAML scalar. Unknown is `null`, never an empty string."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    return json.dumps(str(value), ensure_ascii=False)


def render_frontmatter(values: dict[str, Any]) -> str:
    """The whole block, fences included, ending in exactly one newline."""
    unknown = set(values) - set(KEY_ORDER)
    if unknown:
        raise ValueError(f"unknown frontmatter key(s): {sorted(unknown)}")
    lines = ["---"]
    for key in KEY_ORDER:
        lines.append(f"{key}: {scalar(values.get(key))}")
    lines.append("---")
    return "\n".join(lines) + "\n"
