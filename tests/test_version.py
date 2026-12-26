"""One version number for the engine and the window."""

import re
from pathlib import Path

from lm_optimizer import __version__

ROOT = Path(__file__).resolve().parents[1]


def test_window_and_engine_have_the_same_version():
    for name in ("Cargo.toml", "Cargo.lock"):
        text = (ROOT / "desktop" / name).read_text(encoding="utf-8")
        found = re.search(r'name = "llm-optimiser-desktop"\n(?:#.*\n)?version = "(.+?)"', text)
        assert found, name
        assert found[1] == __version__, name


def test_the_changelog_describes_this_version():
    assert f"## [{__version__}]" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
