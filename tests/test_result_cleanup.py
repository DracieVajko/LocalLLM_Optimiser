"""Deleting results: exactly the chosen ones; a model counts as gone only when it is."""

import json

import pytest
from fastapi.testclient import TestClient

from lm_optimizer.api.main import app
from lm_optimizer.services import result_cleanup
from lm_optimizer.services import sandbox_history as sh
from lm_optimizer.services.result_cleanup import files_on_disk, is_installed

LOCAL = ("127.0.0.1", 50000)


@pytest.fixture
def disk(tmp_path):
    for name in (
        "hub/models--unsloth--Qwen4-35B-A3B-GGUF/snapshots/3260a77d/UD-IQ3/Qwen4-35B-A3B-UD-00002-of-00002.gguf",
        "models/glimmer/Muse-Glimmer-1.5-30B-GSQ-RCO-IQ3_S.gguf",
        "hub/models--a--Only-Vision-GGUF/snapshots/1/mmproj-F16.gguf",
        "hub/models--a--Only-Config/snapshots/1/config.json",
    ):
        file = tmp_path / name
        file.parent.mkdir(parents=True)
        file.write_bytes(b"x")
    return files_on_disk([tmp_path, tmp_path / "hub"])


@pytest.mark.parametrize(
    ("model", "here"),
    [
        ("unsloth/Qwen4-35B-A3B-GGUF", True),  # in a folder below the snapshot
        ("glimmer-gsq-rco-iq3_s", True),  # a program gave it a shorter name
        ("3260a77d", True),  # LM Studio names a model by its snapshot
        ("offered/by-program", True),
        ("offered/by-program@q4", True),
        ("", True),  # no name says nothing, so nothing is offered for deletion
        ("a/Only-Vision-GGUF", False),
        ("a/Only-Config", False),
        ("qwen4-8b", False),
    ],
)
def test_a_model_is_gone_only_when_nothing_fits_its_name(disk, model, here):
    assert is_installed(model, {"offered/by-program"}, disk) is here


def test_exactly_the_named_results_are_deleted(tmp_path, monkeypatch):
    path = tmp_path / "runs.jsonl"
    rows = [
        {"ts": str(n), "model": "m", "task": "t", "status": "measured", "final_success": n == 1}
        for n in range(3)
    ]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    monkeypatch.setattr(sh, "_history_path", lambda given=None: path)
    client = TestClient(app, client=LOCAL)
    body = {"tests": [sh.run_id(rows[1]), "unknown"]}
    answer = client.post("/api/results/delete", json=body)
    assert answer.json() == {"deleted": 1, "kept": 1}
    left = [json.loads(line)["ts"] for line in path.read_text(encoding="utf-8").splitlines()]
    assert left == ["0", "2"]
    assert client.post("/api/results/delete", json={}).status_code == 400
    assert client.post("/api/results/delete", json={"searches": ["../x"]}).status_code == 422


def test_other_computers_cannot_delete(monkeypatch):
    monkeypatch.setattr(sh, "clear_sandbox_runs", lambda **_: pytest.fail("deleted"))
    client = TestClient(app, client=("192.168.1.20", 50000))
    assert client.post("/api/results/delete", json={"tests": ["a"]}).status_code == 403


def test_programs_that_do_not_answer_are_named(monkeypatch):
    async def offered(program):
        return {"a/here"} if program == "unsloth" else None

    monkeypatch.setattr(result_cleanup, "_offered_by", offered)
    monkeypatch.setattr(result_cleanup, "files_on_disk", list)
    import asyncio

    answer = asyncio.run(result_cleanup.models_with_results(["a/here", "a/gone", "a/gone"]))
    assert answer["models"] == [
        {"model": "a/gone", "installed": False},
        {"model": "a/here", "installed": True},
    ]
    assert "Unsloth" not in answer["silent"] and "LM Studio" in answer["silent"]
