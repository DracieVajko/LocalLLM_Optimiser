"""Model security endpoints: static GGUF scan, indicators and canary probes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException
from pydantic import BaseModel

from lm_optimizer.services.model_security import (
    probe_model,
    scan_machine_indicators,
    static_security_scan,
)

router = APIRouter()


class ProbeRequest(BaseModel):
    model_id: str
    max_output_tokens: int = 64
    temperature: float = 0.0


@router.get("/security/scan")
def security_scan(model_id: str) -> dict[str, Any]:
    """Static pre-load check for one model (never loads the model)."""
    return static_security_scan(model_id)


@router.get("/security/indicators")
def security_indicators() -> dict[str, Any]:
    """Known campaign artefacts on this machine."""
    findings = scan_machine_indicators()
    return {"findings": findings, "clean": not findings}


@router.post("/security/probe")
async def security_probe(request: ProbeRequest = Body(...)) -> dict[str, Any]:
    """Behavioral canary probe on one model.

    Loads the model only when needed and unloads it afterwards (unless the
    backend owns loading, e.g. Unsloth).
    """
    from lm_optimizer.api.routes import get_lm_client

    model_id = str(request.model_id or "").strip()
    if not model_id:
        raise HTTPException(status_code=422, detail="model_id is required")

    client = await get_lm_client(echo_probe=False)
    try:
        try:
            await client.connect(echo_probe=False)
        except TypeError:
            await client.connect()
        try:
            return await probe_model(
                client,
                model_id,
                max_output_tokens=max(8, min(int(request.max_output_tokens), 512)),
                temperature=float(request.temperature),
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)[:300]) from None
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - surface as a clear API error
        raise HTTPException(
            status_code=502, detail=f"security probe failed: {type(exc).__name__}: {exc}"[:300]
        ) from None
    finally:
        try:
            await client.close()
        except Exception:
            pass
