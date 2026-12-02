"""Render verification failure branches must never be reported as passes."""

from pathlib import Path

import pytest

from lm_optimizer.services import html_shot, render_check


def test_missing_html_is_a_failed_check(tmp_path):
    verdict = render_check.measure_html(tmp_path / "missing.html")
    assert verdict.ok is False
    assert verdict.skipped is False
    assert "missing" in verdict.detail


def test_screenshot_failure_is_not_a_pass(monkeypatch, tmp_path):
    html = tmp_path / "index.html"
    html.write_text("<html><body>x</body></html>", encoding="utf-8")
    monkeypatch.setattr(html_shot, "find_browser", lambda: Path("chrome"))

    def fail(*args, **kwargs):
        raise html_shot.ScreenshotError("chrome crashed")

    monkeypatch.setattr(html_shot, "capture", fail)
    verdict = render_check.measure_html(html)
    assert verdict.ok is False
    assert "screenshot failed" in verdict.detail


def test_unmeasurable_png_is_not_a_pass(monkeypatch, tmp_path):
    html = tmp_path / "index.html"
    html.write_text("<html><body>x</body></html>", encoding="utf-8")
    monkeypatch.setattr(html_shot, "find_browser", lambda: Path("chrome"))
    monkeypatch.setattr(html_shot, "capture", lambda *a, **k: Path("unused.png"))

    def bad_png(path):
        raise ValueError("not a PNG")

    monkeypatch.setattr(render_check, "measure_png", bad_png)
    verdict = render_check.measure_html(html)
    assert verdict.ok is False
    assert "could not measure" in verdict.detail
