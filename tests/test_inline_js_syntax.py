"""The workspace inline script must at least parse as JavaScript."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest


def test_workspace_inline_script_parses(tmp_path: Path) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")

    html = (
        Path(__file__).resolve().parents[1]
        / "lm_optimizer"
        / "ui"
        / "templates"
        / "workspace.html"
    ).read_text(encoding="utf-8")
    blocks = re.findall(
        r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.DOTALL | re.IGNORECASE
    )
    assert blocks, "workspace.html has no inline script"

    target = tmp_path / "workspace_inline.js"
    target.write_text("\n".join(blocks), encoding="utf-8")
    result = subprocess.run(
        [node, "--check", str(target)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr[-2000:]
