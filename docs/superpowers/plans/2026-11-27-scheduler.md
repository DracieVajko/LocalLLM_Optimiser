# Scheduler Backend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an app-owned scheduler that runs optimize/ladder/sandbox/MTP jobs at delays or specific times, with quiet hours, pause/terminate handling, post-job actions and CLI/API control.

**Architecture:** Pure scheduling logic lives in `services/scheduler.py`; state is stored atomically in `data/schedule.json` and `data/schedule_state.json`; a single daemon loop executes due jobs sequentially and owns process/lock handling. CLI sub-app and API router are thin adapters over the same service.

**Tech Stack:** Python 3.14, Typer, FastAPI, subprocess, pytest.

**Spec:** `docs/superpowers/specs/2026-11-27-scheduler-design.md`

## Global Constraints

- Local time; one-shot (`delay` / `at`), `daily`, `weekly` recurrence only.
- Quiet hours block automatic starts; `force_during_quiet` overrides.
- Optimize pauses via existing pause flag; ladder/sandbox/mtp child processes are terminated when quiet begins and restarted after it ends.
- Sequential jobs, one model load at a time; never remove another orchestrator's lock.
- Busy host / existing lock: retry on a later poll, keep job `pending`.
- Skip models not in `lms ls --json`; honour blocklist (Inkling, 74b).
- Post actions: `continue` (default), `stop_scheduler`, `stop_lms`, `exit_app`.
- `run-now` implies quiet override and does not advance recurrence.
- Commits require user consent.

## Review Focus

- **Job scheduled inside quiet window** — must not start unless `force_during_quiet`; test `test_quiet_blocks_automatic_start` (Task 1).
- **Missed trigger while daemon down** — one-shot <30 min late runs once, otherwise cancelled; test `test_missed_one_shot_policy` (Task 1).
- **Busy host / existing lock** — stays pending, retries, never marks failed; test `test_busy_lock_keeps_pending` (Task 3).
- **Non-optimize child at quiet start** — terminated, marked interrupted, restarted after window; test `test_quiet_terminates_and_resumes_child` (Task 3).
- **`run-now` during quiet** — executes and does not advance `next_run_at`; test `test_run_now_override` (Task 5).

---

### Task 1: Pure scheduler logic

**Files:**
- Create: `lm_optimizer/services/scheduler.py`
- Test: `tests/test_scheduler.py`

**Interfaces:**
- Produces: `parse_trigger(spec: dict) -> dict`, `next_run_at(trigger: dict, now, last_run_at=None)`, `is_due(job: dict, now) -> bool`, `quiet_active(now, quiet: dict) -> bool`, `job_command(job: dict) -> list[str]`, `post_action(action: str) -> str`.

- [ ] **Step 1: Write failing tests**

```python
def test_parse_delay():
    assert parse_trigger({"type": "delay", "value": "2h30m"})["seconds"] == 9000


def test_parse_at_daily_weekly():
    assert parse_trigger({"type": "at", "value": "2026-11-28T08:30"})["kind"] == "at"
    assert parse_trigger({"type": "daily", "value": "08:30"})["time"] == "08:30"
    assert parse_trigger({"type": "weekly", "days": ["mon", "wed"], "value": "08:30"})["days"] == ["mon", "wed"]


def test_quiet_blocks_automatic_start():
    quiet = {"enabled": True, "start": "23:00", "end": "06:00"}
    assert quiet_active(datetime(2026, 11, 28, 1, 0), quiet) is True
    assert quiet_active(datetime(2026, 11, 28, 8, 30), quiet) is False


def test_missed_one_shot_policy():
    job = {"trigger": {"type": "at", "value": "2026-11-28T08:30"}}
    assert is_due(job, datetime(2026, 11, 28, 8, 45)) is True
    assert is_due(job, datetime(2026, 11, 28, 10, 0)) is False
```

- [ ] **Step 2: Run and confirm FAIL** — `pytest tests/test_scheduler.py -q`.

- [ ] **Step 3: Implement the functions**

`parse_trigger` supports `delay` (`NhMmSs`), `at` (ISO local), `daily` (`HH:MM`), `weekly` (`days` + `HH:MM`). `next_run_at` advances recurrence; one-shot returns None after use. `job_command` maps kind to exact CLI list: optimize -> `python -m lm_optimizer optimize ...`; ladder -> `lab context-explorer ...`; sandbox -> `lab sandbox-all ...`; mtp -> `lab mtp --model ... --config ...`. `post_action` validates the four literals, default `continue`.

- [ ] **Step 4: Run and confirm PASS** — `pytest tests/test_scheduler.py -q`.

- [ ] **Step 5: Commit with consent.**

---

### Task 2: State store

**Files:**
- Create: `lm_optimizer/storage/schedule_store.py`
- Test: `tests/test_schedule_store.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `load_jobs(path: Path) -> list[dict]`, `save_jobs(path: Path, jobs: list[dict]) -> None`, `load_state(path: Path) -> dict`, `save_state(path: Path, state: dict) -> None`.

- [ ] **Step 1: Write failing tests** — round-trip jobs/state, malformed JSON returns defaults, atomic save leaves no temp file.

- [ ] **Step 2: Run and confirm FAIL.**

- [ ] **Step 3: Implement atomic temp+replace writes with UTF-8 and default shapes** `{"version":1,"jobs":[]}` / `{"daemon":{},"quiet":{...},"paused_run_ids":[]}`.

- [ ] **Step 4: Run and confirm PASS.**

- [ ] **Step 5: Commit with consent.**

---

### Task 3: Daemon loop

**Files:**
- Create: `lm_optimizer/services/scheduler_daemon.py`
- Test: `tests/test_scheduler_daemon.py`

**Interfaces:**
- Consumes: Task 1's `is_due`, `quiet_active`, `job_command`; Task 2's store functions.
- Produces: `run_once(state: dict, jobs: list[dict], *, runner, now) -> list[dict]` returning mutated jobs, and `apply_quiet_transition(state, jobs, *, now, terminator, pauser)`.

- [ ] **Step 1: Write failing tests**

```python
def test_busy_lock_keeps_pending():
    jobs = [{"id": "j1", "kind": "mtp", "enabled": True, "status": "pending", "trigger": {"type": "delay", "seconds": 0}, "force_during_quiet": False}]
    result = run_once({}, jobs, runner=lambda cmd: (False, "lock busy"), now=datetime(2026, 11, 28, 8, 30))
    assert result[0]["status"] == "pending"


def test_quiet_terminates_and_resumes_child():
    state = {"quiet": {"enabled": True, "start": "23:00", "end": "06:00"}, "paused_run_ids": []}
    jobs = [{"id": "j1", "kind": "ladder", "status": "running", "pid": 123}]
    apply_quiet_transition(state, jobs, now=datetime(2026, 11, 28, 1, 0), terminator=lambda pid: True, pauser=lambda rid: True)
    assert jobs[0]["status"] == "interrupted"
    assert 123 in state["paused_run_ids"]
```

- [ ] **Step 2: Run and confirm FAIL.**

- [ ] **Step 3: Implement `run_once` / `apply_quiet_transition`** with injected `runner`, `terminator`, `pauser`; no real subprocess in tests.

- [ ] **Step 4: Run and confirm PASS.**

- [ ] **Step 5: Commit with consent.**

---

### Task 4: CLI sub-app

**Files:**
- Create: `lm_optimizer/cli/scheduler.py`
- Modify: `lm_optimizer/cli/main.py` (add_typer)
- Test: `tests/test_cli_scheduler.py`

**Interfaces:**
- Consumes: Task 2 store, Task 3 daemon.
- Produces: `scheduler_app` Typer app with `add`, `list`, `cancel`, `enable`, `disable`, `quiet`, `status`, `daemon`, `run-now`.

- [ ] **Step 1: Write failing tests** — `CliRunner().invoke(scheduler_app, ["add", "--kind", "mtp", "--models", "qwen3.8-9b-distill", "--delay", "2h30m"])` writes a job; `list --all` shows it; `cancel` removes it; `quiet` stores window.

- [ ] **Step 2: Run and confirm FAIL.**

- [ ] **Step 3: Implement commands with default post-action `continue` and blocklist validation** (no model loads).

- [ ] **Step 4: Run and confirm PASS.**

- [ ] **Step 5: Commit with consent.**

---

### Task 5: API router

**Files:**
- Create: `lm_optimizer/api/schedule_routes.py`
- Modify: `lm_optimizer/api/main.py` (include_router)
- Test: `tests/test_api_schedule.py`

**Interfaces:**
- Consumes: Task 2 store, Task 3 daemon.
- Produces: `GET/POST/DELETE /api/schedule/jobs`, `GET/POST /api/schedule/quiet`, `GET /api/schedule/status`, `POST /api/schedule/run-now/{id}`.

- [ ] **Step 1: Write failing tests**

```python
def test_run_now_override(client):
    r = client.post("/api/schedule/run-now/j1")
    assert r.status_code == 200
    assert r.json()["forced"] is True
```

- [ ] **Step 2: Run and confirm FAIL.**

- [ ] **Step 3: Implement router; `run-now` forces quiet override and does not advance recurrence.**

- [ ] **Step 4: Run and confirm PASS.**

- [ ] **Step 5: Commit with consent.**

---

### Task 6: Docs and final verification

**Files:**
- Create: `docs/cli/scheduler.md`; modify `CHANGELOG.md`.

- [ ] **Step 1: Document commands, quiet rules, post actions, safety.**
- [ ] **Step 2: Full suite** `pytest tests lm_optimizer/tests -q` — all pass.
- [ ] **Step 3: Report files, tests, remaining gaps (WebUI page comes in its own plan).**
