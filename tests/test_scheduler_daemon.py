"""Daemon loop behaviour with injected execution (Task 3)."""
from datetime import datetime

from lm_optimizer.services.scheduler_daemon import apply_quiet_transition, run_once


def test_busy_lock_keeps_pending():
    jobs = [{
        "id": "j1", "kind": "mtp", "enabled": True, "status": "pending",
        "trigger": {"type": "delay", "seconds": 0}, "force_during_quiet": False,
        "models": ["m"], "params": {"config": "c.json"},
    }]
    result = run_once(
        {}, jobs,
        runner=lambda cmd: (False, "lock busy"),
        now=datetime(2026, 11, 28, 8, 30),
    )
    assert result[0]["status"] == "pending"
    assert "lock busy" in result[0]["last_error"]


def test_quiet_terminates_and_resumes_child():
    state = {
        "quiet": {"enabled": True, "start": "23:00", "end": "06:00"},
        "paused_run_ids": [],
    }
    jobs = [{"id": "j1", "kind": "ladder", "status": "running", "pid": 123}]
    apply_quiet_transition(
        state, jobs,
        now=datetime(2026, 11, 28, 1, 0),
        terminator=lambda pid: True,
        pauser=lambda rid: True,
    )
    assert jobs[0]["status"] == "interrupted"
    assert 123 in state["paused_run_ids"]


def test_quiet_end_resumes_interrupted_job():
    state = {
        "quiet": {"enabled": True, "start": "23:00", "end": "06:00"},
        "paused_run_ids": [123],
    }
    jobs = [{"id": "j1", "kind": "ladder", "status": "interrupted", "pid": 123}]
    apply_quiet_transition(
        state, jobs,
        now=datetime(2026, 11, 28, 7, 0),
        terminator=lambda pid: True,
        pauser=lambda rid: True,
    )
    assert jobs[0]["status"] == "pending"
    assert state["paused_run_ids"] == []
