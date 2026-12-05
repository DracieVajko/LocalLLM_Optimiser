"""API tests for the AI compare job lifecycle (no real LLM)."""

import pytest
from fastapi.testclient import TestClient

from lm_optimizer.api.main import app
import lm_optimizer.api.routes as routes
import lm_optimizer.services.sandbox_ai_compare as compare
import lm_optimizer.services.sandbox_ai_judge as judge_module
import lm_optimizer.services.sandbox_history as history


class _FakeJudge:
    def __init__(self, *, fail=False):
        self.fail = fail
        self.prompts = []

    async def complete(self, prompt):
        self.prompts.append(prompt)
        if self.fail:
            raise RuntimeError("judge unavailable")
        if "Return JSON for this task" in prompt:
            return (
                '{"winner":"A","confidence":0.8,"evidence_a":"Subject: ok",'
                '"evidence_b":"","reason":"ok","score_conflict":false}'
            )
        return (
            '{"winner":"A","confidence":0.8,"rationale":"ok",'
            '"strengths":[],"risks":[],"task_disagreements":[]}'
        )


def _rows(tmp_path):
    (tmp_path / "email.txt").write_text("Subject: ok", encoding="utf-8")
    rows = []
    for model, score in (("m1", 1.0), ("m2", 0.5)):
        rows.append(
            {
                "model": model,
                "task": "email_write",
                "ts": "2026-01-02",
                "status": "measured",
                "final_success": True,
                "final_score": score,
                "first_pass_score": score,
                "penalized_score": score,
                "repair_count": 0,
                "critical_failures": [],
                "artifacts": ["email.txt"],
                "workdir": str(tmp_path),
            }
        )
    return rows


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def _clean_jobs():
    routes._ai_compare_jobs.clear()
    yield
    routes._ai_compare_jobs.clear()


def _stub(monkeypatch, tmp_path, *, fail=False):
    monkeypatch.setattr(history, "list_runs", lambda *a, **k: _rows(tmp_path))
    monkeypatch.setattr(routes, "_ai_compare_installed_models", lambda: {"m1", "m2", "j"})
    monkeypatch.setattr(judge_module, "LocalAiJudge", lambda model: _FakeJudge(fail=fail))
    monkeypatch.setattr(compare, "RESULTS_PATH", tmp_path / "compare.jsonl")


def _payload(**overrides):
    payload = {
        "model_a": "m1",
        "model_b": "m2",
        "judge_model": "j",
        "scope": "tests",
    }
    payload.update(overrides)
    return payload


def test_ai_compare_job_lifecycle(monkeypatch, tmp_path, client):
    _stub(monkeypatch, tmp_path)
    response = client.post("/api/sandbox/ai-compare", json=_payload())
    assert response.status_code == 200, response.text
    job = client.get(f"/api/sandbox/ai-compare/{response.json()['job_id']}").json()
    assert job["status"] == "completed", job
    assert job["verdict"]["overall"]["winner"] in ("m1", "m2")
    assert job["progress"]["done"] == job["progress"]["total"]
    assert job["verdict"]["tasks"]


def test_ai_compare_rejects_judge_as_candidate(monkeypatch, tmp_path, client):
    _stub(monkeypatch, tmp_path)
    response = client.post("/api/sandbox/ai-compare", json=_payload(judge_model="m1"))
    assert response.status_code == 400


def test_ai_compare_rejects_unknown_model(monkeypatch, tmp_path, client):
    _stub(monkeypatch, tmp_path)
    response = client.post("/api/sandbox/ai-compare", json=_payload(model_a="missing"))
    assert response.status_code == 400


def test_ai_compare_rejects_bad_scope(monkeypatch, tmp_path, client):
    _stub(monkeypatch, tmp_path)
    response = client.post("/api/sandbox/ai-compare", json=_payload(scope="all"))
    assert response.status_code == 400


def test_ai_compare_conflict_when_job_running(monkeypatch, tmp_path, client):
    _stub(monkeypatch, tmp_path)
    routes._ai_compare_jobs["running"] = {
        "status": "running", "progress": {}, "verdict": None, "error": None
    }
    response = client.post("/api/sandbox/ai-compare", json=_payload())
    assert response.status_code == 409
    assert response.json()["job_id"] == "running"


def test_ai_compare_judge_unavailable_fails_job(monkeypatch, tmp_path, client):
    _stub(monkeypatch, tmp_path, fail=True)
    response = client.post("/api/sandbox/ai-compare", json=_payload())
    job = client.get(f"/api/sandbox/ai-compare/{response.json()['job_id']}").json()
    assert job["status"] == "failed", job
    assert "judge unavailable" in job["error"]


def test_ai_compare_history(monkeypatch, tmp_path, client):
    _stub(monkeypatch, tmp_path)
    response = client.get("/api/sandbox/ai-compare/history")
    assert response.status_code == 200
    assert isinstance(response.json()["history"], list)


def test_ai_compare_installed_models_timeout_degrades(monkeypatch, tmp_path, client):
    async def bad_client(*args, **kwargs):
        raise ConnectionError("LM Studio unreachable")

    monkeypatch.setattr(routes, "get_lm_client", bad_client)
    monkeypatch.setattr(history, "list_runs", lambda *a, **k: _rows(tmp_path))
    response = client.post("/api/sandbox/ai-compare", json=_payload())
    assert response.status_code == 400


def test_ai_compare_rejects_same_model(monkeypatch, tmp_path, client):
    _stub(monkeypatch, tmp_path)
    response = client.post("/api/sandbox/ai-compare", json=_payload(model_b="m1"))
    assert response.status_code == 400


def test_ai_compare_worker_sets_running_status(monkeypatch, tmp_path, client):
    _stub(monkeypatch, tmp_path)
    seen = []

    async def fake_run(*args, **kwargs):
        seen.append([job["status"] for job in routes._ai_compare_jobs.values()])
        return {"overall": {"winner": "m1"}, "tasks": [], "flags": []}

    monkeypatch.setattr(compare, "run_ai_compare", fake_run)
    response = client.post("/api/sandbox/ai-compare", json=_payload())
    assert response.status_code == 200
    assert any("running" in statuses for statuses in seen), seen
