"""Documented console entry points must be installable."""

import tomllib
from pathlib import Path


def test_documented_console_scripts_are_defined():
    data = tomllib.loads(
        (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(
            encoding="utf-8"
        )
    )
    scripts = data["project"]["scripts"]
    assert scripts["lm-optimizer"] == "lm_optimizer.cli.main:app"
    assert scripts["lm-optimizer-web"] == "lm_optimizer.web_main:main"


def test_web_main_exposes_main():
    from lm_optimizer.web_main import main

    assert callable(main)
