"""Scheduler CRUD and control endpoints."""
from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, HTTPException

from lm_optimizer.paths import state_root
from lm_optimizer.services.scheduler import post_action
from lm_optimizer.storage.schedule_store import (
    load_jobs,
    load_state,
    save_jobs,
    save_state,
)

ROOT = state_root()
JOBS_PATH = ROOT / "data" / "schedule.json"
STATE_PATH = ROOT / "data" / "schedule_state.json"

router = APIRouter()


def _find(jobs: list[dict[str, Any]], job_id: str) -> dict[str, Any]:
    job = next((j for j in jobs if str(j.get("id")) == job_id), None)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return job


@router.get("/schedule/jobs")
def get_jobs() -> dict[str, Any]:
    return {"jobs": load_jobs(JOBS_PATH)}


@router.post("/schedule/jobs")
def create_job(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    if not payload.get("models") or not payload.get("trigger"):
        raise HTTPException(status_code=422, detail="models and trigger are required")
    job = dict(payload)
    job.setdefault("id", f"job-{uuid.uuid4().hex[:8]}")
    job["post_action"] = post_action(job.get("post_action"))
    job["enabled"] = bool(job.get("enabled", True))
    job["status"] = "pending"
    job["created_at"] = datetime.now().isoformat()
    job["last_run_at"] = None
    jobs = load_jobs(JOBS_PATH)
    jobs.append(job)
    save_jobs(JOBS_PATH, jobs)
    return job


@router.delete("/schedule/jobs/{job_id}")
def delete_job(job_id: str) -> dict[str, bool]:
    jobs = load_jobs(JOBS_PATH)
    _find(jobs, job_id)
    save_jobs(JOBS_PATH, [j for j in jobs if str(j.get("id")) != job_id])
    return {"ok": True}


@router.get("/schedule/quiet")
def get_quiet() -> dict[str, Any]:
    return load_state(STATE_PATH)["quiet"]


@router.post("/schedule/quiet")
def set_quiet(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    state = load_state(STATE_PATH)
    state["quiet"] = {
        "enabled": bool(payload.get("enabled")),
        "start": str(payload.get("start", "23:00")),
        "end": str(payload.get("end", "06:00")),
    }
    save_state(STATE_PATH, state)
    return state["quiet"]


@router.get("/schedule/status")
def get_status() -> dict[str, Any]:
    return load_state(STATE_PATH)


@router.post("/schedule/run-now/{job_id}")
def run_now(job_id: str) -> dict[str, Any]:
    jobs = load_jobs(JOBS_PATH)
    job = _find(jobs, job_id)
    state = load_state(STATE_PATH)
    forced = state.setdefault("forced_job_ids", [])
    if job_id not in forced:
        forced.append(job_id)
    save_state(STATE_PATH, state)
    # The next daemon poll launches it with the quiet override and then clears
    # the marker; next_run_at of a recurring job is untouched.
    return {"id": job_id, "forced": True, "status": job.get("status", "pending")}
