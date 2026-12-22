from __future__ import annotations

import re

from support import ROOT
CSS = ROOT / "frontend" / "src" / "index.css"

TOKENS = {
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
    "--font-display": '"Newsreader Variable", Georgia, "Times New Roman", serif',
    "--font-sans": (
        'ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif'
    ),
    "--font-mono": "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace",
}


def test_theme_tokens_are_declared_exactly() -> None:
    css = CSS.read_text(encoding="utf-8")
    theme = re.search(r"@theme\s*\{(.*?)\}", css, re.DOTALL)
    assert theme is not None, "the @theme block is missing"
    block = theme.group(1)
    for name, value in TOKENS.items():
        assert f"{name}: {value};" in block, f"{name} is missing or changed"


def test_html_sets_19px_and_dark() -> None:
    css = CSS.read_text(encoding="utf-8")
    html_rule = re.search(r"html\s*\{(.*?)\}", css, re.DOTALL)
    assert html_rule is not None
    body = html_rule.group(1)
    assert re.search(r"font-size:\s*19px", body)
    assert re.search(r"color-scheme:\s*dark", body)


def test_no_raw_colour_outside_the_theme() -> None:
    css = CSS.read_text(encoding="utf-8")
    theme = re.search(r"@theme\s*\{(.*?)\}", css, re.DOTALL)
    assert theme is not None
    outside = css[: theme.start()] + css[theme.end() :]
    assert re.search(r"#[0-9a-fA-F]{3,8}\b", outside) is None
