"""Sandbox history management: delete by verdict or stable run id."""

import json

from fastapi.testclient import TestClient

from lm_optimizer.api.main import app
from lm_optimizer.services import sandbox_history as sh


def _row(model, task, status, success, score, ts, workdir=""):
    return {
        "ts": ts,
        "model": model,
        "task": task,
        "status": status,
        "final_success": success,
        "final_score": score,
        "artifacts": [],
        "workdir": workdir,
    }


def _write(path, rows):
    path.write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
    )


def test_clear_by_status_keeps_others(tmp_path):
    path = tmp_path / "runs.jsonl"
    _write(
        path,
        [
            _row("m", "a", "measured", True, 1.0, "1"),
            _row("m", "b", "measured", False, 0.2, "2"),
            _row("m", "c", "not_measured", False, None, "3"),
        ],
    )
    out = sh.clear_sandbox_runs(statuses=["failed"], path=path)
    assert out["records_deleted"] == 1
    kept = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [r["task"] for r in kept] == ["a", "c"]


def test_clear_by_run_id(tmp_path):
    path = tmp_path / "runs.jsonl"
    rows = [
        _row("m", "a", "measured", True, 1.0, "1"),
        _row("m", "b", "measured", True, 0.9, "2"),
    ]
    _write(path, rows)
    out = sh.clear_sandbox_runs(identifiers=[sh.run_id(rows[1])], path=path)
    assert out["records_deleted"] == 1
    kept = [json.loads(line)["task"] for line in path.read_text(encoding="utf-8").splitlines()]
    assert kept == ["a"]


def test_clear_without_filter_deletes_nothing(tmp_path):
    path = tmp_path / "runs.jsonl"
    _write(path, [_row("m", "a", "measured", True, 1.0, "1")])
    assert sh.clear_sandbox_runs(path=path) == {
        "records_deleted": 0,
        "directories_deleted": 0,
    }
    assert len(path.read_text(encoding="utf-8").splitlines()) == 1


def test_clear_removes_the_artifact_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(sh, "RESULTS_ROOT", tmp_path)
    workdir = tmp_path / "sandbox" / "a" / "run1"
    workdir.mkdir(parents=True)
    (workdir / "out.txt").write_text("x", encoding="utf-8")
    path = tmp_path / "runs.jsonl"
    _write(
        path,
        [dict(_row("m", "a", "measured", False, 0.1, "1"), workdir=str(workdir))],
    )
    out = sh.clear_sandbox_runs(statuses=["failed"], path=path)
    assert out["directories_deleted"] == 1
    assert not workdir.exists()


def test_verdict_of_matches_the_ui():
    assert sh.verdict_of({"status": "measured", "final_success": True}) == "success"
    assert sh.verdict_of({"status": "measured", "final_success": False}) == "failed"
    assert sh.verdict_of({"status": "not_measured"}) == "not_measured"


def test_clear_endpoint_requires_a_filter():
    client = TestClient(app)
    assert client.post("/api/sandbox/runs/clear", json={}).status_code == 400


def test_clear_endpoint_calls_the_service(monkeypatch):
    client = TestClient(app)
    called = {}

    def fake_clear(**kwargs):
        called.update(kwargs)
        return {"records_deleted": 0, "directories_deleted": 0}

    monkeypatch.setattr(sh, "clear_sandbox_runs", fake_clear)
    response = client.post("/api/sandbox/runs/clear", json={"statuses": ["failed"]})
    assert response.status_code == 200
    assert called["statuses"] == ["failed"]
