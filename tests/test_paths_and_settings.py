"""Folders of an installed copy, saved settings and stored secrets."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lm_optimizer import paths
from lm_optimizer.api.main import app
from lm_optimizer.config import Config, config
from lm_optimizer.services import saved_settings, secret_store

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def database(tmp_path, monkeypatch):
    from lm_optimizer.database import manager, repositories

    db = manager.DatabaseManager(db_path=tmp_path / "settings.db")
    monkeypatch.setattr(manager, "db_manager", db)
    monkeypatch.setattr(repositories, "db_manager", db)
    monkeypatch.setattr(saved_settings, "_startup", {})
    for section, attribute, variable, _parse in saved_settings.BINDINGS.values():
        monkeypatch.delenv(variable, raising=False)
        # Saving also changes the running settings; they go back after the test.
        part = getattr(config, section)
        monkeypatch.setattr(part, attribute, getattr(part, attribute))
    return repositories.settings_repo


def test_engine_starts_from_any_folder_and_keeps_data_in_its_home(tmp_path):
    """The installed app runs with a current folder that is not the project."""
    home = tmp_path / "home"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("STORAGE_")}
    env.update(LM_OPTIMIZER_HOME=str(home), PYTHONPATH=str(ROOT))
    code = (
        "import json, os\n"
        "from fastapi.testclient import TestClient\n"
        "from lm_optimizer.paths import enter_state_root\n"
        "enter_state_root()\n"
        "from lm_optimizer.api.main import app\n"
        "from lm_optimizer.config import config\n"
        "with TestClient(app) as c:\n"
        "    print(json.dumps([c.get('/').status_code, os.getcwd(),"
        " str(config.storage.database_path)]))\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], cwd=elsewhere, env=env, capture_output=True, text=True,
        timeout=120, check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    status, folder, database_path = json.loads(next(line for line in done.stdout.splitlines() if line.startswith("[200")))
    assert status == 200
    assert Path(folder) == home.resolve()
    assert Path(database_path) == home.resolve() / "data" / "optimizer.db"
    assert list(elsewhere.iterdir()) == []


def test_shipped_files_exist():
    root = paths.resource_root()
    for name in ("benchmarks", "skills", "prompts"):
        assert (root / name).is_dir()


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows searches the current folder")
def test_a_program_in_the_current_folder_is_never_picked(tmp_path, monkeypatch):
    (tmp_path / "git.exe").write_bytes(b"MZ")
    (tmp_path / "planted-tool.exe").write_bytes(b"MZ")
    monkeypatch.chdir(tmp_path)
    assert paths.which("planted-tool") is None
    assert paths.which("git") != str(tmp_path / "git.exe")
    assert paths.which(r".\planted-tool.exe") is None


def test_every_saved_value_reaches_the_engine(database):
    values = {
        "gpu_vram_gb": ("16", 16.0), "system_ram_gb": ("64", 64.0), "gpu_name": ("Test GPU",) * 2,
        "default_profile": ("speed",) * 2, "default_quality_threshold": ("0.95", 0.95),
        "default_benchmark_repetitions": ("4", 4), "default_validation_repetitions": ("6", 6),
        "auto_unload_after_tests": ("False", False), "timeout_seconds": ("600", 600.0),
        "web_port": ("8099", 8099),
    }
    assert set(values) == set(saved_settings.BINDINGS)
    for key, (raw, _expected) in values.items():
        database.set(key, raw)
    target = Config()
    saved_settings.apply_saved_settings(target)
    for key, (_raw, expected) in values.items():
        section, attribute, _variable, _parse = saved_settings.BINDINGS[key]
        assert getattr(getattr(target, section), attribute) == expected, key


def test_environment_wins_and_bad_values_are_ignored(database, monkeypatch):
    monkeypatch.setenv("WEB_UI_PORT", "8085")
    database.set("web_port", "9000")
    database.set("default_validation_repetitions", "lots")
    target = Config()
    saved_settings.apply_saved_settings(target)
    assert target.web_ui.port == 8085
    assert target.optimization.validation_runs == 5


def test_settings_reject_values_the_engine_cannot_use(database):
    with TestClient(app) as client:
        for bad in (
            {"web_port": 80}, {"web_host": "0.0.0.0"}, {"default_profile": "fastest"},
            {"lm_studio_url": "file:///etc/passwd"}, {"ollama_url": "http://user:pw@localhost"},
            {"timeout_seconds": 0},
        ):
            assert client.put("/api/settings", json=bad).status_code == 422, bad


def test_saving_one_field_keeps_the_others(database):
    with TestClient(app) as client:
        client.put("/api/settings", json={"default_profile": "context"})
        client.put("/api/settings", json={"timeout_seconds": 450})
        saved = client.get("/api/settings").json()
    assert saved["default_profile"] == "context"
    assert saved["timeout_seconds"] == 450


def test_api_key_is_never_returned_and_can_be_removed(database):
    with TestClient(app) as client:
        client.put("/api/settings", json={"unsloth_api_key": "test-key-1"})
        saved = client.get("/api/settings").json()
        assert saved["unsloth_api_key"] == "" and saved["unsloth_api_key_set"] is True
        client.put("/api/settings", json={"clear_unsloth_api_key": True})
        assert client.get("/api/settings").json()["unsloth_api_key_set"] is False


def test_a_plain_key_from_an_older_version_is_protected(database):
    database.set("unsloth_api_key", "test-key-2")
    secret_store.protect_stored_secrets()
    stored = database.get("unsloth_api_key")
    assert secret_store.reveal(stored) == "test-key-2"
    if sys.platform == "win32":
        assert "test-key-2" not in stored


def test_packaged_entry_accepts_what_the_program_starts(tmp_path):
    entry = str(ROOT / "packaging" / "engine_main.py")
    script = tmp_path / "helper.py"
    script.write_text("import sys; print('script', sys.argv[1])", encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    for arguments, expected in (
        (["-I", str(script), "ok"], "script ok"),
        (["-c", "import sys; print('code', sys.argv[1])", "ok"], "code ok"),
        (["-m", "lm_optimizer", "--help"], "LLMOptimiser"),
    ):
        done = subprocess.run(
            [sys.executable, entry, *arguments], capture_output=True, text=True, env=env,
            timeout=120, check=False, encoding="utf-8", errors="replace",
        )
        assert done.returncode == 0, done.stderr[-1500:]
        assert expected in done.stdout
