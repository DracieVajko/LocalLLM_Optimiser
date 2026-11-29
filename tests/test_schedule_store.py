"""Schedule state persistence (Task 2)."""
import json

from lm_optimizer.storage.schedule_store import (
    load_jobs,
    load_state,
    save_jobs,
    save_state,
)


def test_jobs_round_trip(tmp_path):
    path = tmp_path / "schedule.json"
    jobs = [{"id": "j1", "kind": "mtp", "enabled": True}]
    save_jobs(path, jobs)
    assert load_jobs(path) == jobs


def test_state_round_trip(tmp_path):
    path = tmp_path / "state.json"
    state = {"daemon": {"pid": 1}, "paused_run_ids": ["r1"]}
    save_state(path, state)
    assert load_state(path)["paused_run_ids"] == ["r1"]


def test_malformed_json_returns_defaults(tmp_path):
    path = tmp_path / "schedule.json"
    path.write_text("{bad", encoding="utf-8")
    assert load_jobs(path) == []
    state_path = tmp_path / "state.json"
    state_path.write_text("{bad", encoding="utf-8")
    assert load_state(state_path)["quiet"]["enabled"] is False


def test_save_is_atomic(tmp_path):
    path = tmp_path / "schedule.json"
    save_jobs(path, [{"id": "j1"}])
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == 1
    assert list(tmp_path.glob("*.tmp")) == []
