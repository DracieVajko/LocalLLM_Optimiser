"""Live lab status endpoints for the workspace UI."""

from __future__ import annotations

import asyncio
import urllib.request

from fastapi import APIRouter

from lm_optimizer.config import config
from lm_optimizer.database.repositories import settings_repo
from lm_optimizer.services.backend_factory import (
    PROVIDER_PROBE_TIMEOUT_S,
    create_backend_client,
    loaded_model_ids,
    normalize_provider,
)
from lm_optimizer.services.secret_store import reveal

router = APIRouter()


def _provider() -> str:
    raw = settings_repo.get("provider_override", "") or config.backend or "lm-studio"
    try:
        return normalize_provider(raw)
    except ValueError:
        return "lm-studio"


def _backend_url(provider: str) -> str:
    if provider == "ollama":
        return settings_repo.get("ollama_url", config.ollama_base_url)
    if provider == "llama-cpp":
        return settings_repo.get("llamacpp_url", config.llamacpp_base_url)
    if provider == "unsloth":
        return settings_repo.get("unsloth_url", config.unsloth_base_url)
    return settings_repo.get("lm_studio_url", "http://127.0.0.1:1234")


def _prism_url() -> str:
    return settings_repo.get("prism_url", "http://127.0.0.1:8101")


@router.get("/lab/loaded-models")
async def loaded_models() -> dict:
    """Return the models currently loaded in the active backend."""

    provider = _provider()
    url = _backend_url(provider)
    try:
        # The status card is best-effort: an offline backend retries for
        # ~24 s inside the client, which makes the whole page feel broken.
        client = await asyncio.wait_for(
            create_backend_client(provider, url, echo_probe=False),
            timeout=PROVIDER_PROBE_TIMEOUT_S,
        )
    except TimeoutError:
        return {
            "provider": provider,
            "url": url,
            "models": [],
            "error": f"provider probe timed out after {PROVIDER_PROBE_TIMEOUT_S:g}s",
        }
    except Exception as exc:
        return {"provider": provider, "url": url, "models": [], "error": str(exc)[:200]}

    try:
        models = await client.list_models()
        loaded_ids = await loaded_model_ids(client)
        out = []
        for model in models:
            model_id = str(getattr(model, "id", "") or "")
            if model_id not in loaded_ids:
                continue
            out.append(
                {
                    "id": model_id,
                    "name": str(getattr(model, "name", "") or model_id),
                    "status": "loaded",
                    "context_length": getattr(model, "context_limit", None),
                }
            )
        return {"provider": provider, "url": url, "models": out}
    except Exception as exc:
        return {"provider": provider, "url": url, "models": [], "error": str(exc)[:200]}
    finally:
        try:
            await client.close()
        except Exception:
            pass


def _check(url: str, path: str = "", headers: dict | None = None) -> str:
    try:
        request = urllib.request.Request(
            url.rstrip("/") + path, headers=headers or {}
        )
        with urllib.request.urlopen(request, timeout=4) as r:
            r.read(512)
        return "online"
    except Exception:
        return "offline"


@router.post("/lab/endpoints/reprobe")
def reprobe_endpoints() -> dict:
    active = _provider()
    unsloth_url = settings_repo.get("unsloth_url", config.unsloth_base_url)
    unsloth_key = reveal(settings_repo.get("unsloth_api_key", "") or "")
    unsloth_headers = (
        {"Authorization": f"Bearer {unsloth_key}"} if unsloth_key else None
    )
    endpoints = [
        {
            "name": "LM Studio",
            "url": settings_repo.get("lm_studio_url", "http://127.0.0.1:1234"),
            "status": _check(settings_repo.get("lm_studio_url", "http://127.0.0.1:1234"), "/v1/models"),
            "active": active == "lm-studio",
        },
        {
            "name": "Ollama",
            "url": settings_repo.get("ollama_url", config.ollama_base_url),
            "status": _check(settings_repo.get("ollama_url", config.ollama_base_url), "/api/tags"),
            "active": active == "ollama",
        },
        {
            "name": "llama.cpp",
            "url": settings_repo.get("llamacpp_url", config.llamacpp_base_url),
            "status": _check(settings_repo.get("llamacpp_url", config.llamacpp_base_url), "/health"),
            "active": active == "llama-cpp",
        },
        {
            "name": "Unsloth",
            "url": unsloth_url,
            "status": _check(unsloth_url, "/v1/models", headers=unsloth_headers),
            "active": active == "unsloth",
        },
        {
            "name": "Image endpoint",
            "url": _prism_url(),
            "status": _check(_prism_url(), "/health"),
            "active": False,
        },
    ]
    return {"provider": active, "endpoints": endpoints}
