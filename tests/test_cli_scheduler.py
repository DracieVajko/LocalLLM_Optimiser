"""CLI `schedule` sub-app (Task 4)."""
import json
import os

import pytest
from typer.testing import CliRunner

from lm_optimizer.cli import scheduler as sched


def _patch_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(sched, "JOBS_PATH", tmp_path / "schedule.json")
    monkeypatch.setattr(sched, "STATE_PATH", tmp_path / "state.json")


def test_add_and_list(monkeypatch, tmp_path):
    _patch_paths(monkeypatch, tmp_path)
    r = CliRunner().invoke(sched.scheduler_app, [
        "add", "--kind", "mtp", "--models", "qwen3.8-9b-distill",
        "--delay", "2h30m", "--post-action", "continue",
    ])
    assert r.exit_code == 0, r.output
    jobs = json.loads((tmp_path / "schedule.json").read_text(encoding="utf-8"))["jobs"]
    assert jobs[0]["kind"] == "mtp"
    assert jobs[0]["models"] == ["qwen3.8-9b-distill"]
    out = CliRunner().invoke(sched.scheduler_app, ["list", "--all"])
    assert out.exit_code == 0 and "Scheduled jobs" in out.output


def test_cancel(monkeypatch, tmp_path):
    _patch_paths(monkeypatch, tmp_path)
    CliRunner().invoke(sched.scheduler_app, [
        "add", "--kind", "ladder", "--models", "m", "--delay", "1h",
    ])
    jobs = json.loads((tmp_path / "schedule.json").read_text(encoding="utf-8"))["jobs"]
    r = CliRunner().invoke(sched.scheduler_app, ["cancel", jobs[0]["id"]])
    assert r.exit_code == 0
    assert json.loads((tmp_path / "schedule.json").read_text(encoding="utf-8"))["jobs"] == []


def test_quiet(monkeypatch, tmp_path):
    _patch_paths(monkeypatch, tmp_path)
    r = CliRunner().invoke(sched.scheduler_app, [
        "quiet", "--enable", "--start", "23:00", "--end", "06:00",
    ])
    assert r.exit_code == 0
    state = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert state["quiet"]["enabled"] is True
    assert state["quiet"]["start"] == "23:00"

@pytest.mark.skipif(os.name != "nt", reason="Windows Startup folder is Windows-only")
def test_startup_install_and_uninstall(monkeypatch, tmp_path):
    """Autostart is a Startup-folder entry; install writes it, uninstall removes it."""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    cli = CliRunner()

    out = cli.invoke(sched.scheduler_app, ["startup", "--install"])
    assert out.exit_code == 0, out.output
    entry = (
        tmp_path / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
        / sched.STARTUP_FILE_NAME
    )
    assert entry.exists()
    text = entry.read_text(encoding="utf-8")
    assert "schedule daemon" in text

    shown = cli.invoke(sched.scheduler_app, ["startup"])
    assert "installed" in shown.output

    removed = cli.invoke(sched.scheduler_app, ["startup", "--uninstall"])
    assert removed.exit_code == 0
    assert not entry.exists()


@pytest.mark.skipif(os.name == "nt", reason="Only tests non-Windows platforms")
def test_startup_install_rejected_on_non_windows():
    """Autostart is a Windows feature; elsewhere the CLI says so instead of writing files."""
    result = CliRunner().invoke(sched.scheduler_app, ["startup", "--install"])
    assert result.exit_code == 1
    assert "Autostart is automated on Windows only" in result.output
