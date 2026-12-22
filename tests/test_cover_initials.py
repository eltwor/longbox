from __future__ import annotations

import os
import subprocess

import pytest

from support import FRONTEND


def test_empty_cover_renders_initials() -> None:
    binary = (
        FRONTEND / "node_modules" / ".bin" / ("tsx.cmd" if os.name == "nt" else "tsx")
    )
    if not binary.exists():
        pytest.skip("frontend dependencies are not installed; run npm install")

    command = [str(binary), "cover-render.tsx"]
    if os.name == "nt":
        command = ["cmd.exe", "/c", *command]
    result = subprocess.run(
        command,
        cwd=FRONTEND,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    no_cover, with_cover = result.stdout.splitlines()

    # A missing cover is the initials box, and it is not an image.
    assert ">DC<" in no_cover
    assert "<img" not in no_cover
    # A present cover is the image, and no initials box is drawn under it.
    assert "<img" in with_cover
    assert ">DC<" not in with_cover
