"""Tests for the per-user OS launcher/search integration."""

from __future__ import annotations

import os
import plistlib
import stat
from typing import TYPE_CHECKING

import pytest

from lm_optimizer.services import app_launcher

if TYPE_CHECKING:
    from pathlib import Path


def _fake_repo(tmp_path: Path, *, desktop_name: str | None = None) -> Path:
    repo = tmp_path / "repo"
    (repo / "assets").mkdir(parents=True)
    (repo / "lm_optimizer").mkdir()
    (repo / "pyproject.toml").write_text("[project]\nname='llmoptimiser'\n", encoding="utf-8")
    (repo / "assets" / "llmoptimiser.svg").write_text("<svg/>", encoding="utf-8")
    (repo / "assets" / "llmoptimiser.ico").write_bytes(b"ico")
    if desktop_name:
        binary = repo / desktop_name
        binary.write_text("#!/bin/sh\n", encoding="utf-8")
        binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
    return repo


def test_normalize_platform_aliases() -> None:
    assert app_launcher.normalize_platform("win32") == "windows"
    assert app_launcher.normalize_platform("windows") == "windows"
    assert app_launcher.normalize_platform("darwin") == "macos"
    assert app_launcher.normalize_platform("linux") == "linux"
    with pytest.raises(app_launcher.AppIntegrationError):
        app_launcher.normalize_platform("plan9")


def test_linux_install_creates_desktop_entry_and_launcher(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(app_launcher, "_run_optional", lambda _command: True)
    repo = _fake_repo(tmp_path, desktop_name="llm-optimiser-desktop")
    home = tmp_path / "home"
    result = app_launcher.install_app("linux", home=home, repo_root=repo)

    desktop_file = home / ".local/share/applications/llmoptimiser.desktop"
    launcher = home / ".local/share/llmoptimiser/llmoptimiser-launch"
    icon = home / ".local/share/icons/hicolor/scalable/apps/llmoptimiser.svg"
    assert desktop_file.is_file()
    assert launcher.is_file()
    assert icon.is_file()
    text = desktop_file.read_text(encoding="utf-8")
    assert "Name=LLMOptimiser" in text
    assert "Icon=llmoptimiser" in text
    assert f'Exec="{launcher.as_posix()}"' in text
    if os.name != "nt":
        assert launcher.stat().st_mode & stat.S_IXUSR
    script = launcher.read_text(encoding="utf-8")
    assert (repo / "llm-optimiser-desktop").as_posix() in script
    assert "zenity" in script
    assert "web_main" not in script
    assert result.target == str(repo / "llm-optimiser-desktop")
    assert desktop_file in result.installed_paths

    removed = app_launcher.uninstall_app("linux", home=home)
    assert desktop_file in removed.removed_paths
    assert not desktop_file.exists()
    assert not launcher.exists()
    assert not icon.exists()


def test_macos_install_creates_app_bundle(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(app_launcher, "_run_optional", lambda _command: True)
    repo = _fake_repo(tmp_path, desktop_name="llm-optimiser-desktop")
    home = tmp_path / "home"
    result = app_launcher.install_app("macos", home=home, repo_root=repo)

    app = home / "Applications/LLMOptimiser.app"
    info = app / "Contents/Info.plist"
    wrapper = app / "Contents/MacOS/LLMOptimiser"
    binary = app / "Contents/MacOS/llm-optimiser-desktop"
    assert info.is_file()
    assert wrapper.is_file()
    assert binary.is_file()
    parsed = plistlib.loads(info.read_bytes())
    assert parsed["CFBundleName"] == "LLMOptimiser"
    assert parsed["CFBundleExecutable"] == "LLMOptimiser"
    assert parsed["CFBundleIdentifier"] == app_launcher.APP_BUNDLE_ID
    if os.name != "nt":
        assert wrapper.stat().st_mode & stat.S_IXUSR
    assert "osascript" in wrapper.read_text(encoding="utf-8")
    assert "web_main" not in wrapper.read_text(encoding="utf-8")
    assert app in result.installed_paths

    removed = app_launcher.uninstall_app("macos", home=home)
    assert app in removed.removed_paths
    assert not app.exists()


def test_windows_install_creates_hidden_launcher_and_shortcuts(tmp_path: Path, monkeypatch) -> None:
    calls: list[dict[str, object]] = []

    def fake_shortcut(shortcut_path: Path, target_path: object, **kwargs: object) -> None:
        shortcut_path.parent.mkdir(parents=True, exist_ok=True)
        shortcut_path.write_text("lnk", encoding="utf-8")
        calls.append({"shortcut": shortcut_path, "target": target_path, **kwargs})

    monkeypatch.setattr(app_launcher, "_create_windows_shortcut", fake_shortcut)
    repo = _fake_repo(tmp_path, desktop_name="llm-optimiser-desktop.exe")
    home = tmp_path / "home"
    result = app_launcher.install_app(
        "windows", home=home, repo_root=repo, desktop_shortcut=True
    )

    start_link = (
        home / "AppData/Roaming/Microsoft/Windows/Start Menu/Programs/LLMOptimiser.lnk"
    )
    desktop_link = home / "Desktop/LLMOptimiser.lnk"
    vbs = home / "AppData/Local/LLMOptimiser/LLMOptimiser.vbs"
    assert vbs.is_file()
    vbs_text = vbs.read_text(encoding="utf-8")
    assert str(repo / "llm-optimiser-desktop.exe") in vbs_text
    assert "MsgBox" in vbs_text
    assert "web_main" not in vbs_text
    assert {c["shortcut"] for c in calls} == {start_link, desktop_link}
    assert all(str(vbs) in str(c["arguments"]) for c in calls)
    assert start_link in result.installed_paths
    assert desktop_link in result.installed_paths

    removed = app_launcher.uninstall_app("windows", home=home, desktop_shortcut=True)
    assert start_link in removed.removed_paths
    assert desktop_link in removed.removed_paths
    assert not vbs.exists()
    assert not start_link.exists()


def test_windows_fallback_without_desktop_binary(tmp_path: Path, monkeypatch) -> None:
    calls: list[dict[str, object]] = []
    def fake_shortcut(shortcut_path: Path, target_path: object, **kwargs: object) -> None:
        shortcut_path.parent.mkdir(parents=True, exist_ok=True)
        shortcut_path.write_text("lnk", encoding="utf-8")
        calls.append({"shortcut": shortcut_path, "target": target_path, **kwargs})

    monkeypatch.setattr(app_launcher, "_create_windows_shortcut", fake_shortcut)
    repo = _fake_repo(tmp_path)
    home = tmp_path / "home"
    app_launcher.install_app("windows", home=home, repo_root=repo)
    vbs = home / "AppData/Local/LLMOptimiser/LLMOptimiser.vbs"
    text = vbs.read_text(encoding="utf-8")
    assert "llm-optimiser-desktop.exe" not in text
    assert "MsgBox" in text
    assert "web_main" not in text
    assert len(calls) == 1


def test_program_in_current_directory_is_not_trusted(tmp_path: Path, monkeypatch) -> None:
    repo = _fake_repo(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "llm-optimiser-desktop.exe").write_bytes(b"planted")
    monkeypatch.chdir(elsewhere)
    for hit in ("llm-optimiser-desktop.exe", str(elsewhere / "llm-optimiser-desktop.exe")):
        monkeypatch.setattr(app_launcher.shutil, "which", lambda _name, hit=hit: hit)
        assert app_launcher.find_desktop_binary("windows", repo) is None


def test_dry_run_does_not_write_or_run_shortcuts(tmp_path: Path, monkeypatch) -> None:
    calls: list[object] = []
    monkeypatch.setattr(
        app_launcher,
        "_create_windows_shortcut",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )
    repo = _fake_repo(tmp_path, desktop_name="llm-optimiser-desktop.exe")
    home = tmp_path / "home"
    result = app_launcher.install_app(
        "windows", home=home, repo_root=repo, desktop_shortcut=True, dry_run=True
    )
    assert result.dry_run is True
    assert not home.exists()
    assert calls == []
    assert any(path.name == "LLMOptimiser.lnk" for path in result.installed_paths)
