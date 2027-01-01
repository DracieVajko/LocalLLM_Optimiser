"""Settings > Remove temporary files.

The request carries no path: only the program decides what is temporary. Like
the other routes that change this computer, removing is for local clients only.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from lm_optimizer.api.component_routes import _local_only
from lm_optimizer.services import temp_files

router = APIRouter()
_ACTIVE = {"running", "pending", "queued"}


def _task_runs() -> bool:
    """A test, comparison, evaluation or optimisation, here or in a terminal."""
    from lm_optimizer.api import routes
    from lm_optimizer.services import joblock

    groups = (routes._sandbox_jobs, routes._compare_jobs, routes._ai_compare_jobs, routes._judge_jobs)
    if any(job.get("status") in _ACTIVE for jobs in groups for job in list(jobs.values())):
        return True
    holder = joblock._read_holder(joblock._lock_path())
    return bool(holder) and joblock._holder_alive(holder)


@router.get("/temp-files")
def temporary_files() -> dict[str, Any]:
    return {**temp_files.usage(), "busy": _task_runs()}


@router.post("/temp-files/clear")
def remove_temporary_files(request: Request) -> dict[str, Any]:
    _local_only(request)
    if _task_runs():
        raise HTTPException(status_code=409, detail="Wait until the running task ends.")
    done = temp_files.clear()
    return {**temp_files.usage(), "busy": False, "done": done}
