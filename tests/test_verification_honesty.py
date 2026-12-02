"""Unavailable verification checks must never become a free pass or a 0.0."""

from pathlib import Path

from lm_optimizer.services import render_check
from lm_optimizer.services.html_shot import ScreenshotError
from lm_optimizer.services.sandbox_lab import (
    SandboxCheck,
    SandboxTask,
    SandboxTaskKind,
    score_attempt,
)


def _html(tmp_path: Path) -> Path:
    path = tmp_path / "index.html"
    path.write_text("<html><body><canvas></canvas></body></html>", encoding="utf-8")
    return path


def test_no_browser_is_a_skipped_render(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        "lm_optimizer.services.html_shot.find_browser", lambda: None
    )

    ok, detail = render_check.renders_content(_html(tmp_path))

    assert ok is None
    assert detail.startswith("skipped:")


def test_vision_without_a_configured_model_is_skipped(tmp_path: Path) -> None:
    ok, detail = render_check.vision_verify(_html(tmp_path))

    assert ok is None
    assert "no vision model" in detail


def test_vision_with_a_model_fails_closed_on_capture_error(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        "lm_optimizer.services.html_shot.find_browser",
        lambda: Path("chrome.exe"),
    )

    def _raise(*_args, **_kwargs):
        raise ScreenshotError("boom")

    monkeypatch.setattr("lm_optimizer.services.html_shot.capture", _raise)

    ok, detail = render_check.vision_verify(_html(tmp_path), vision_model="vision")

    assert ok is False
    assert "failed" in detail


def test_score_excludes_a_skipped_custom_check_from_the_denominator() -> None:
    task = SandboxTask(
        id="t",
        kind=SandboxTaskKind.WEB,
        title="t",
        prompt="p",
        checks=[
            SandboxCheck("render", "custom", None, weight=3.0, critical=True),
            SandboxCheck("marker", "regex", r"hello", weight=1.0),
        ],
    )

    score, failing, critical = score_attempt(
        task,
        {"index.html": "hello"},
        custom_results={"render": (None, "skipped: no browser")},
    )

    assert score == 1.0
    assert failing == []
    assert critical == []
