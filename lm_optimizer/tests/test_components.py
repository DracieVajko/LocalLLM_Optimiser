"""Components: detection, custom paths and fixed install commands."""

from __future__ import annotations

import subprocess
import sys
import time

import pytest
from fastapi.testclient import TestClient

from lm_optimizer.api import component_routes
from lm_optimizer.api.main import app
from lm_optimizer.services import components
from lm_optimizer.services.component_paths import configured_path, stored_path

EXT = ".exe" if sys.platform == "win32" else ""


@pytest.fixture(autouse=True)
def _fresh_state(monkeypatch):
    monkeypatch.setattr(components, "_state", components._State())


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(component_routes, "_LOCAL", {"testclient"})
    return TestClient(app)


def _program(folder, name):
    path = folder / f"{name}{EXT}"
    path.write_text("")
    path.chmod(0o755)
    return path


def _wait():
    for _ in range(200):
        job = components.current_job()
        if job["status"] != "running":
            return job
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def test_custom_path_is_used_by_the_blender_finder_and_can_be_cleared(tmp_path):
    from lm_optimizer.services.blender_locate import find_blender

    exe = _program(tmp_path, "blender")
    components.set_custom_path("blender", f'"{exe}"')
    assert find_blender() == str(exe)
    components.set_custom_path("blender", "")
    assert stored_path("blender") == ""


def test_a_folder_is_accepted_and_a_deleted_file_is_ignored(tmp_path):
    exe = _program(tmp_path, "blender")
    components.set_custom_path("blender", str(tmp_path))
    assert configured_path("blender") == str(exe)
    exe.unlink()
    assert configured_path("blender") == ""
    assert stored_path("blender") == str(exe)


@pytest.mark.parametrize("bad", ["\\\\server\\share\\blender.exe", "//server/blender", "blender"])
def test_network_and_relative_paths_are_refused(bad):
    with pytest.raises(components.ComponentError):
        components.set_custom_path("blender", bad)


def test_a_different_program_is_refused(tmp_path):
    with pytest.raises(components.ComponentError, match="not Blender"):
        components.set_custom_path("blender", str(_program(tmp_path, "cmd")))


def test_commands_are_fixed_argument_lists(monkeypatch):
    monkeypatch.setattr(components, "find_uv", lambda: "/tools/uv")
    monkeypatch.setattr(components, "_which", lambda *names: f"/tools/{names[0]}")
    get = components.get_component
    assert components.build_command(get("blender-mcp"), "install") == [
        "/tools/uv", "tool", "install", "mcp-for-blender",
    ]
    # Installing again repairs a damaged copy, which an upgrade does not.
    assert components.build_command(get("blender-mcp"), "update") == [
        "/tools/uv", "tool", "install", "--reinstall", "--upgrade", "mcp-for-blender",
    ]
    assert components.build_command(get("sculta"), "update") == [
        "/tools/npm", "install", "-g", "--ignore-scripts", "sculta-3d@latest",
    ]
    monkeypatch.setattr(components.sys, "platform", "win32")
    assert "BlenderFoundation.Blender" in components.build_command(get("blender"), "install")
    monkeypatch.setattr(components.sys, "platform", "darwin")
    assert components.build_command(get("blender"), "install") == [
        "/tools/brew", "install", "--cask", "blender",
    ]
    monkeypatch.setattr(components.sys, "platform", "linux")
    assert components.build_command(get("blender"), "install") is None


def test_version_comparison():
    assert components.is_newer("2.10.0", "2.9.3")
    assert not components.is_newer("5.3.1", "5.3.1")
    assert not components.is_newer("", "1.0")
    assert components._version_in("Blender 5.3.1 LTS") == "5.3.1"
    assert components._version_in("version: b13709 (abc)") == "13709"


@pytest.mark.parametrize(("code", "status"), [(0, "completed"), (1, "failed")])
def test_job_reports_the_installer_result(monkeypatch, code, status):
    monkeypatch.setattr(components, "build_command", lambda *_: ["tool"])
    monkeypatch.setattr(
        components, "_run", lambda command, _t: subprocess.CompletedProcess(command, code, "out", "")
    )
    components.start_job("blender-mcp", "install")
    job = _wait()
    assert job["status"] == status
    assert job["log"] == "out"


def test_only_one_job_runs_at_a_time():
    components._state.job = {"status": "running", "name": "Blender"}
    with pytest.raises(components.ComponentError, match="Blender"):
        components.start_job("blender-mcp", "install") if components.find_uv() else components.start_job(
            components.SELF_ID, "update"
        )


def test_api_needs_confirmation_and_a_known_component(client):
    assert client.post("/api/components/cad/install", json={}).status_code == 400
    assert client.post("/api/components/nope/install", json={"confirm": True}).status_code == 400
    assert client.post("/api/components/cad/remove", json={"confirm": True}).status_code == 400


def test_api_changes_are_refused_from_other_computers():
    remote = TestClient(app)
    assert remote.put("/api/components/blender/path", json={"path": ""}).status_code == 403
    assert remote.post("/api/components/cad/install", json={"confirm": True}).status_code == 403
    assert remote.post("/api/components/check").status_code == 403


def test_self_update_never_overwrites_a_git_checkout(tmp_path, monkeypatch):
    from lm_optimizer.services import updater

    (tmp_path / "lm_optimizer").mkdir()
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(
        updater, "check_update",
        lambda: updater.UpdateInfo("1.0", latest="2.0", update_available=True, download_url="https://x"),
    )
    result = updater.apply_update(target_dir=str(tmp_path))
    assert not result["success"]
    assert "git pull" in result["reason"]
