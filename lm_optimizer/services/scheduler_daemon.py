"""Scheduler daemon loop, driven by injected callbacks."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

from lm_optimizer.services.scheduler import (
    is_due,
    job_command,
    parse_trigger,
    post_action,
    quiet_active,
)

RUNNABLE = ("pending", "resumed")


def run_once(
    state: dict[str, Any],
    jobs: list[dict[str, Any]],
    *,
    runner: Callable[[list[str]], tuple[bool, str]] | None = None,
    starter: Callable[[list[str]], Any] | None = None,
    now: datetime,
    clean: Callable[[], bool] | None = None,
) -> list[dict[str, Any]]:
    """Evaluate due jobs once.

    ``runner`` is blocking (used by tests/simple callers); ``starter`` returns a
    Popen-like object so quiet transitions can see a running job with a PID.
    """
    quiet = (state or {}).get("quiet") or {}
    forced = set((state or {}).get("forced_job_ids") or [])
    is_clean = clean if clean is not None else (lambda: True)
    for job in jobs:
        if not job.get("enabled", True) or job.get("status") not in RUNNABLE:
            continue
        if quiet_active(now, quiet) and not job.get("force_during_quiet") and job["id"] not in forced:
            job["last_error"] = "quiet window"
            continue
        if not is_clean():
            job["status"] = "pending"
            job["last_error"] = "host busy"
            continue
        if job["id"] not in forced and not is_due(job, now):
            job.pop("last_error", None)
            continue
        try:
            command = job_command(job)
            if starter is not None:
                proc = starter(command)
                job["pid"] = int(getattr(proc, "pid", 0))
                job["status"] = "running"
                job["started_at"] = now.isoformat()
                job["_proc"] = proc
                job.pop("last_error", None)
                continue
            ok, message = runner(command) if runner else (False, "no runner")
        except Exception as exc:  # noqa: BLE001 - one bad job must not kill the loop
            job["status"] = "failed"
            job["last_error"] = str(exc)
            continue
        if ok:
            _mark_success(job, now)
        else:
            job["status"] = "pending"
            job["last_error"] = str(message)
    return jobs


def _mark_success(job: dict[str, Any], now: datetime) -> None:
    job["last_run_at"] = now.isoformat()
    job.pop("last_error", None)
    trigger_kind = parse_trigger(job.get("trigger") or {})["kind"]
    # One-shot jobs are done; recurring triggers remain runnable.
    job["status"] = "done" if trigger_kind in ("at", "delay") else "pending"


def poll_running(jobs: list[dict[str, Any]]) -> None:
    """Advance jobs launched with ``starter`` by polling their process."""
    for job in jobs:
        if job.get("status") != "running":
            continue
        proc = job.get("_proc")
        if proc is None:
            job["status"] = "pending"
            job["last_error"] = "process handle lost"
            continue
        rc = proc.poll()
        if rc is None:
            continue
        job.pop("_proc", None)
        if rc == 0:
            _mark_success(job, datetime.now())
        else:
            job["status"] = "failed"
            job["last_error"] = f"rc={rc}"


def apply_post_action(action: str | None) -> str:
    """Validate and normalise the post-job action."""
    return post_action(action)


def apply_quiet_transition(
    state: dict[str, Any],
    jobs: list[dict[str, Any]],
    *,
    now: datetime,
    terminator: Callable[[int], bool],
    pauser: Callable[[str], bool],
) -> None:
    """Pause/terminate when quiet begins; resume/queue when it ends."""
    quiet = (state or {}).get("quiet") or {}
    paused = state.setdefault("paused_run_ids", [])
    if quiet_active(now, quiet):
        for job in jobs:
            if job.get("status") != "running":
                continue
            if job.get("kind") == "optimize":
                pauser(str(job["id"]))
                job["status"] = "paused"
                key: Any = str(job["id"])
            else:
                terminator(int(job.get("pid") or 0))
                job["status"] = "interrupted"
                key = int(job.get("pid") or 0)
            if key not in paused:
                paused.append(key)
        return

    for job in jobs:
        if job.get("status") not in ("paused", "interrupted"):
            continue
        if job.get("kind") == "optimize":
            key = str(job["id"])
            job["status"] = "resumed"
        else:
            key = int(job.get("pid") or 0)
            job["status"] = "pending"
        if key in paused:
            paused.remove(key)
