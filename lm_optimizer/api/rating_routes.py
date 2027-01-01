"""Ratings, comparison of models, and opening result files on this computer."""

from __future__ import annotations

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from lm_optimizer.api.component_routes import _local_only
from lm_optimizer.services import model_ratings, open_result, result_cleanup

router = APIRouter()


class OpenRequest(BaseModel):
    file_path: str = Field(min_length=1, max_length=1024)
    what: Literal["file", "folder"] = "file"


@router.get("/ratings")
def get_ratings(
    model: list[str] = Query(default=[]), task: list[str] = Query(default=[]), area: str = ""
) -> dict[str, Any]:
    return model_ratings.ratings(models=model, tasks=task, area=area)


@router.get("/ratings/compare")
def compare_models(
    model: list[str] = Query(default=[]), task: list[str] = Query(default=[])
) -> dict[str, Any]:
    return model_ratings.compare(model, tasks=task)


@router.post("/sandbox/open")
def open_sandbox_result(body: OpenRequest, request: Request) -> dict[str, bool]:
    """Starts a program on this computer, so it answers loopback clients only."""
    _local_only(request)
    try:
        if body.what == "folder":
            open_result.open_folder(body.file_path)
        else:
            open_result.open_file(body.file_path)
    except PermissionError:
        raise HTTPException(status_code=403, detail="Forbidden path") from None
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Sandbox file not found") from None
    except open_result.OpenError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {"opened": True}


class DeleteRequest(BaseModel):
    """Ids of results: ``tests`` are sandbox runs, ``searches`` are Best settings runs."""

    tests: list[Annotated[str, Field(min_length=1, max_length=512)]] = Field(
        default=[], max_length=5000
    )
    searches: list[UUID] = Field(default=[], max_length=5000)


@router.get("/results/models")
async def models_with_results() -> dict[str, Any]:
    """Models that have results, and whether each is still on this computer."""
    from lm_optimizer.api.routes import run_repo
    from lm_optimizer.services.sandbox_history import list_runs

    names = [str(row.get("model") or "") for row in list_runs(100_000)]
    names += [run.model.id for run in run_repo.list_all(limit=5000) if run.model]
    return await result_cleanup.models_with_results([name for name in names if name])


@router.post("/results/delete")
def delete_results(body: DeleteRequest, request: Request) -> dict[str, int]:
    """Delete exactly the named results and their files. This cannot be undone.

    Like all routes of this page it has no sign-in, so it answers loopback clients only.
    """
    _local_only(request)
    if not body.tests and not body.searches:
        raise HTTPException(status_code=400, detail="Choose at least one result")
    from lm_optimizer.api.routes import delete_run
    from lm_optimizer.services.sandbox_history import clear_sandbox_runs

    deleted = clear_sandbox_runs(identifiers=body.tests)["records_deleted"] if body.tests else 0
    for run in dict.fromkeys(body.searches):
        try:
            delete_run(run)
            deleted += 1
        except HTTPException as exc:
            # A search that runs now, or one that is already gone, stays out of the count.
            if exc.status_code not in (404, 409):
                raise
    return {"deleted": deleted, "kept": len(set(body.tests)) + len(set(body.searches)) - deleted}
