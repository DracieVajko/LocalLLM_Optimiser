"""Tests for the cross-provider comparison helper."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest


def _load() -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "tools" / "compare_models.py"
    spec = importlib.util.spec_from_file_location("compare_models_tool", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


compare = _load()


@pytest.mark.parametrize(
    "raw",
    [
        "```html\n<!DOCTYPE html>\n<html></html>\n```",
        "Here you go:\n\n```html\n<!DOCTYPE html>\n<html></html>\n```\nEnjoy!",
        "```\n<!DOCTYPE html>\n<html></html>\n```",
    ],
)
def test_clean_output_strips_fences(raw: str) -> None:
    assert compare.clean_output(raw).strip() == "<!DOCTYPE html>\n<html></html>"


def test_clean_output_keeps_plain_text() -> None:
    assert compare.clean_output("Subject: hi\n\nBody.\n") == "Subject: hi\n\nBody.\n"


def test_import_output_writes_expected_artifact(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(compare, "PROVIDERS_DIR", tmp_path)
    answer = tmp_path / "answer.md"
    answer.write_text("Subject: hi\n\nBody.\n", encoding="utf-8")

    written = compare.import_output("ChatGPT", "email_write", answer, False)

    assert written == tmp_path / "ChatGPT" / "email_write" / "email.txt"
    assert written.read_text(encoding="utf-8") == "Subject: hi\n\nBody.\n"


def test_import_output_requires_input(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(compare, "PROVIDERS_DIR", tmp_path)
    with pytest.raises(SystemExit):
        compare.import_output("x", "email_write", None, False)


def test_discover_bakeoff_picks_newest_artifact(tmp_path: Path) -> None:
    task_dir = tmp_path / "model-a" / "minecraft_world"
    (task_dir / "20260101_000000").mkdir(parents=True)
    (task_dir / "20260102_000000").mkdir(parents=True)
    (task_dir / "20260101_000000" / "index.html").write_text("old", encoding="utf-8")
    (task_dir / "20260102_000000" / "index.html").write_text("new", encoding="utf-8")

    found = list(compare.discover_bakeoff(tmp_path))

    assert len(found) == 1
    provider, task, artifact = found[0]
    assert (provider, task) == ("model-a", "minecraft_world")
    assert artifact.read_text(encoding="utf-8") == "new"


def test_discover_bakeoff_skips_runs_without_artifact(tmp_path: Path) -> None:
    task_dir = tmp_path / "model-a" / "blender_city"
    (task_dir / "20260101_000000").mkdir(parents=True)
    (task_dir / "20260101_000000" / "scene.blend").write_text("x", encoding="utf-8")

    assert list(compare.discover_bakeoff(tmp_path)) == []


def test_discover_ignores_unknown_directories(tmp_path: Path) -> None:
    (tmp_path / "chatgpt" / "minecraft_world").mkdir(parents=True)
    (tmp_path / "chatgpt" / "minecraft_world" / "index.html").write_text("x", encoding="utf-8")
    (tmp_path / "chatgpt" / "notes").mkdir()
    (tmp_path / "chatgpt" / "notes" / "index.html").write_text("x", encoding="utf-8")

    found = list(compare.discover(tmp_path))

    expected = tmp_path / "chatgpt" / "minecraft_world" / "index.html"
    assert found == [("chatgpt", "minecraft_world", expected)]


def test_screenshot_fallback_uses_an_argv_list_without_a_shell(
    monkeypatch, tmp_path: Path
) -> None:
    """A crafted artifact name must not reach a shell in the fallback path."""
    import subprocess

    page = tmp_path / "index.html"
    page.write_text("<html></html>", encoding="utf-8")
    out = tmp_path / "shot.png"

    class FakeHtmlShot:
        @staticmethod
        def capture(*args, **kwargs):
            raise RuntimeError("browser unavailable")

    monkeypatch.setattr(compare, "_html_shot", lambda: FakeHtmlShot)
    seen = {}

    def fake_run(argv, **kwargs):
        seen["argv"] = argv
        seen["shell"] = kwargs.get("shell")
        return subprocess.CompletedProcess(argv, 1, "", "failed")

    monkeypatch.setattr(compare.subprocess, "run", fake_run)

    assert compare.screenshot(page, out) is None
    assert isinstance(seen["argv"], list)
    assert seen["shell"] is None
    assert str(out) in seen["argv"]
