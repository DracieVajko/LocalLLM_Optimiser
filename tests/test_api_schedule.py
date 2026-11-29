"""Scheduler API router (Task 5)."""
import pytest
from fastapi.testclient import TestClient

from lm_optimizer.api import schedule_routes
from lm_optimizer.api.main import app


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(schedule_routes, "JOBS_PATH", tmp_path / "schedule.json")
    monkeypatch.setattr(schedule_routes, "STATE_PATH", tmp_path / "state.json")
    return TestClient(app)


def _job():
    return {
        "kind": "mtp",
        "models": ["qwen3.8-9b-distill"],
        "params": {"config": "c.json"},
        "trigger": {"type": "daily", "value": "08:30"},
        "force_during_quiet": False,
        "post_action": "continue",
    }


def test_jobs_crud(client):
    created = client.post("/api/schedule/jobs", json=_job())
    assert created.status_code == 200
    job_id = created.json()["id"]
    assert client.get("/api/schedule/jobs").json()["jobs"][0]["id"] == job_id
    assert client.delete(f"/api/schedule/jobs/{job_id}").status_code == 200
    assert client.get("/api/schedule/jobs").json()["jobs"] == []


def test_quiet(client):
    r = client.post("/api/schedule/quiet", json={"enabled": True, "start": "23:00", "end": "06:00"})
    assert r.status_code == 200
    assert client.get("/api/schedule/quiet").json()["enabled"] is True


def test_run_now_override(client):
    job_id = client.post("/api/schedule/jobs", json=_job()).json()["id"]
    before = client.get("/api/schedule/jobs").json()["jobs"][0].get("next_run_at")
    r = client.post(f"/api/schedule/run-now/{job_id}")
    assert r.status_code == 200
    assert r.json()["forced"] is True
    after = client.get("/api/schedule/jobs").json()["jobs"][0].get("next_run_at")
    assert after == before
