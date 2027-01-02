"""Temporary files: own ones are removed, everything else stays."""

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lm_optimizer.api import routes
from lm_optimizer.api.main import app
from lm_optimizer.services import joblock, temp_files

DAY = 24 * 3600


@pytest.fixture
def temp(tmp_path, monkeypatch) -> Path:
    root = tmp_path / "temp"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    monkeypatch.setattr(temp_files, "data_default", lambda *parts: tmp_path.joinpath("data", *parts))
    # The real browsers of this computer are none of a test's business.
    monkeypatch.setattr(temp_files, "_end_orphans", lambda: 0)
    return root


def _dead_pid() -> int:
    process = subprocess.Popen([sys.executable, "-c", ""])
    process.wait()
    return process.pid


def _folder(root: Path, name: str, age_s: float = 0) -> Path:
    folder = root / name
    folder.mkdir()
    (folder / "file").write_bytes(b"x" * 1000)
    then = time.time() - age_s
    os.utime(folder, (then, then))
    return folder


def test_a_folder_is_named_and_removed_also_after_an_error(temp: Path) -> None:
    with pytest.raises(RuntimeError), temp_files.temp_folder("check") as folder:
        assert Path(folder).name.startswith(f"llmoptimiser-check-{os.getpid()}-")
        (Path(folder) / "a").write_text("a")
        os.chmod(Path(folder) / "a", 0o400)
        raise RuntimeError
    assert list(temp.iterdir()) == []


def test_only_unused_files_of_this_program_are_removed(temp: Path, tmp_path: Path) -> None:
    dead = _dead_pid()
    gone = [
        _folder(temp, f"llmoptimiser-browser-{dead}-a"),
        _folder(temp, "lmopt-code-old", 2 * DAY),
    ]
    stays = [
        _folder(temp, "tmpabcd", 9 * DAY),
        _folder(temp, "other-llmoptimiser-x", 9 * DAY),
        _folder(temp, "lmopt-code-new"),
        _folder(temp, f"llmoptimiser-browser-{os.getppid()}-b"),
    ]
    previews = tmp_path / "data" / "previews"
    previews.mkdir(parents=True)
    (previews / "a.png").write_bytes(b"x" * 500)
    (tmp_path / "data" / "optimizer.db").write_text("mine")

    with temp_files.temp_folder("check") as open_folder:
        assert temp_files.usage() == {"bytes": 2500, "items": 3}
        assert temp_files.clear() == {"freed_bytes": 2500, "removed": 3, "left": 0}
        assert Path(open_folder).is_dir()
    assert not any(folder.exists() for folder in gone)
    assert all((folder / "file").is_file() for folder in stays)
    assert (tmp_path / "data" / "optimizer.db").read_text() == "mine"


def test_a_link_is_not_followed(temp: Path, tmp_path: Path) -> None:
    target = _folder(tmp_path, "mine")
    leftover = _folder(temp, f"llmoptimiser-check-{_dead_pid()}-a")
    try:
        (temp / f"llmoptimiser-check-{_dead_pid()}-link").symlink_to(target, target_is_directory=True)
        (leftover / "inside").symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("this account cannot create links")
    temp_files.clear()
    assert not leftover.exists()
    assert (target / "file").is_file()


def test_the_start_removes_only_what_is_older_than_a_day(temp: Path) -> None:
    dead = _dead_pid()
    old = _folder(temp, f"llmoptimiser-browser-{dead}-old", 2 * DAY)
    new = _folder(temp, f"llmoptimiser-browser-{dead}-new", DAY / 2)
    assert _remove_old() == 1
    assert new.exists() and not old.exists()


# conftest replaces ``remove_old`` in every test; this is the real one.
_remove_old = temp_files.remove_old


def test_the_routes_wait_for_a_running_task(temp: Path, monkeypatch) -> None:
    # Other tests start tasks with a fake worker, which stay "pending" for ever.
    for jobs in ("_sandbox_jobs", "_compare_jobs", "_ai_compare_jobs", "_judge_jobs"):
        monkeypatch.setattr(routes, jobs, {})
    monkeypatch.setattr(joblock, "_lock_path", lambda: temp / "no.lock")
    leftover = _folder(temp, f"llmoptimiser-check-{_dead_pid()}-a")
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 1))
    monkeypatch.setitem(routes._sandbox_jobs, "job", {"status": "running"})
    assert client.get("/api/temp-files").json() == {"bytes": 1000, "items": 1, "busy": True}
    assert client.post("/api/temp-files/clear").status_code == 409
    assert leftover.exists()

    routes._sandbox_jobs["job"]["status"] = "completed"
    answer = client.post("/api/temp-files/clear").json()
    assert answer["done"] == {"freed_bytes": 1000, "removed": 1, "left": 0}
    assert (answer["bytes"], answer["items"]) == (0, 0)
    assert not leftover.exists()


def test_removing_is_for_this_computer_only() -> None:
    client = TestClient(app, base_url="http://127.0.0.1", client=("192.0.2.1", 1))
    assert client.post("/api/temp-files/clear").status_code in (401, 403)
