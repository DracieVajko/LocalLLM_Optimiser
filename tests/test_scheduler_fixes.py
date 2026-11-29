"""Regression tests for final-review findings."""
from datetime import datetime
from types import SimpleNamespace

from lm_optimizer.api import schedule_routes
from lm_optimizer.api.main import app
from lm_optimizer.services import scheduler_daemon
from lm_optimizer.services.orchestration.optimizer import AdaptiveOptimizer
from lm_optimizer.services.scheduler_daemon import apply_post_action, poll_running, run_once
from fastapi.testclient import TestClient


def _job(**kw):
    base = {
        "id": "j1", "kind": "mtp", "enabled": True, "status": "pending",
        "trigger": {"type": "daily", "value": "08:30"},
        "force_during_quiet": False, "post_action": "continue",
        "models": ["m"], "params": {"config": "c.json"},
    }
    base.update(kw)
    return base


def test_recurring_job_resets_to_pending():
    jobs = run_once({}, [_job()], runner=lambda cmd: (True, "ok"),
                    now=datetime(2026, 11, 28, 8, 30))
    assert jobs[0]["status"] == "pending"
    assert jobs[0]["last_run_at"] is not None


def test_malformed_job_isolated():
    good = _job(id="good")
    bad = _job(id="bad", kind="unknown")
    jobs = run_once({}, [bad, good], runner=lambda cmd: (True, "ok"),
                    now=datetime(2026, 11, 28, 8, 30))
    by_id = {j["id"]: j for j in jobs}
    assert by_id["bad"]["status"] == "failed"
    assert by_id["good"]["status"] == "pending"


def test_running_job_records_pid_and_poll_completes():
    proc = SimpleNamespace(pid=4242, poll=lambda: None, returncode=None)
    jobs = run_once({}, [_job(trigger={"type": "at", "value": "2026-11-28T08:30"})],
                    now=datetime(2026, 11, 28, 8, 30), starter=lambda cmd: proc)
    assert jobs[0]["status"] == "running"
    assert jobs[0]["pid"] == 4242
    proc.poll = lambda: 0
    proc.returncode = 0
    poll_running(jobs)
    assert jobs[0]["status"] == "done"


def test_post_action_dispatch():
    assert apply_post_action("continue") == "continue"
    assert apply_post_action("stop_lms") == "stop_lms"


def test_forced_run_now_marker(monkeypatch, tmp_path):
    monkeypatch.setattr(schedule_routes, "JOBS_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(schedule_routes, "STATE_PATH", tmp_path / "state.json")
    client = TestClient(app)
    job_id = client.post("/api/schedule/jobs", json={
        "kind": "mtp", "models": ["m"], "params": {"config": "c.json"},
        "trigger": {"type": "daily", "value": "08:30"}, "post_action": "continue",
    }).json()["id"]
    r = client.post(f"/api/schedule/run-now/{job_id}")
    assert r.json()["forced"] is True
    state = schedule_routes.load_state(schedule_routes.STATE_PATH)
    assert job_id in state["forced_job_ids"]


def test_host_busy_keeps_pending():
    jobs = run_once({}, [_job()], runner=lambda cmd: (True, "ok"),
                    now=datetime(2026, 11, 28, 8, 30),
                    clean=lambda: False)
    assert jobs[0]["status"] == "pending"
    assert "host busy" in jobs[0]["last_error"]


def test_scheduler_pause_flag(monkeypatch, tmp_path):
    from lm_optimizer.storage import run_checkpoint

    monkeypatch.setattr(run_checkpoint, "checkpoint_dir", lambda: tmp_path)
    (tmp_path / "scheduler_pause.flag").write_text("quiet", encoding="utf-8")
    opt = AdaptiveOptimizer.__new__(AdaptiveOptimizer)
    opt.state = None
    assert opt._should_pause() is True
