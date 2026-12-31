"""Settings > Components: find, install and update external programs.

Assumption: the person at this computer owns it. Every route that changes
something therefore accepts loopback clients only, even when remote access with
an API token is enabled, because it can install software or choose a program to
run. Cross-origin browser requests are already refused in ``api.main``.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from lm_optimizer.services import blender_connect, cad_apps, components

router = APIRouter()
_LOCAL = {"127.0.0.1", "::1", "localhost"}


class PathRequest(BaseModel):
    path: str = Field(default="", max_length=1024)


class ConfirmRequest(BaseModel):
    confirm: bool = False


def _local_only(request: Request) -> None:
    if (request.client.host if request.client else "") not in _LOCAL:
        raise HTTPException(status_code=403, detail="Only available on this computer")


@router.get("/components")
def list_components() -> dict[str, Any]:
    return components.list_components()


@router.get("/connections")
def list_connections() -> dict[str, Any]:
    """Blender and the CAD programs: whether a model can work in them now."""
    apps = [cad_apps.status(app) for app in cad_apps.CAD_APPS.values()]
    return {"connections": [blender_connect.status(), *apps]}


@router.post("/connections/{program}")
def open_connection(program: str, body: ConfirmRequest, request: Request) -> dict[str, Any]:
    """Open the program. Its bridge has no password, so only on request."""
    _local_only(request)
    if not body.confirm:
        raise HTTPException(status_code=400, detail="Confirmation is required")
    try:
        if program == "blender":
            blender_connect.connect()
        else:
            cad_apps.open_app(cad_apps.get_app(program))
    except (cad_apps.CadAppError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return list_connections()


@router.get("/components/job")
def component_job() -> dict[str, Any]:
    return {"job": components.current_job()}


@router.post("/components/check")
def check_components(request: Request) -> dict[str, Any]:
    _local_only(request)
    return components.check_updates()


@router.put("/components/{component_id}/path")
def set_component_path(component_id: str, body: PathRequest, request: Request) -> dict[str, Any]:
    _local_only(request)
    try:
        components.set_custom_path(component_id, body.path)
    except components.ComponentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return components.list_components()


@router.post("/components/{component_id}/{action}")
def run_component_action(
    component_id: str, action: str, body: ConfirmRequest, request: Request
) -> dict[str, Any]:
    _local_only(request)
    if not body.confirm:
        raise HTTPException(status_code=400, detail="Confirmation is required")
    try:
        return {"job": components.start_job(component_id, action)}
    except components.ComponentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
