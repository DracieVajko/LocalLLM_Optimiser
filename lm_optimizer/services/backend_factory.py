"""Resolve and create the configured inference backend client.

The WebUI and API historically assumed LM Studio.  This module keeps that
default byte-for-byte while allowing an explicit provider override (LM Studio,
Ollama, llama.cpp or Unsloth Desktop) from settings.  The CLI already has its own
factory in ``lm_optimizer.cli.main``; this is the async API-side counterpart.
"""

from __future__ import annotations

from typing import Any

from lm_optimizer.backends.llamacpp.client import LlamaCppClient
from lm_optimizer.backends.ollama.client import OllamaClient
from lm_optimizer.services.host.lm_studio import LMStudioClient

#: Hard cap on provider probes that feed the UI (inventory, loaded models).
#: An offline backend retries for ~24 s inside its client; the page must not
#: wait that long for a best-effort status card.
PROVIDER_PROBE_TIMEOUT_S = 2.0
from lm_optimizer.services.host.unsloth import UnslothClient

_PROVIDER_ALIASES = {
    "": "lm-studio",
    "auto": "lm-studio",
    "lmstudio": "lm-studio",
    "lm-studio": "lm-studio",
    "lm_studio": "lm-studio",
    "ollama": "ollama",
    "llamacpp": "llama-cpp",
    "llama-cpp": "llama-cpp",
    "llama_cpp": "llama-cpp",
    "llama.cpp": "llama-cpp",
    "unsloth": "unsloth",
    "unsloth-desktop": "unsloth",
    "unsloth desktop": "unsloth",
    "unsloth_studio": "unsloth",
    "unsloth-managed": "unsloth-managed",
    "unsloth_managed": "unsloth-managed",
    "unslothmanaged": "unsloth-managed",
}


def normalize_provider(provider: str | None) -> str:
    """Return a canonical backend name, defaulting to LM Studio."""

    raw = (provider or "").strip().lower()
    resolved = _PROVIDER_ALIASES.get(raw, raw)
    if resolved not in (
        "lm-studio",
        "ollama",
        "llama-cpp",
        "unsloth",
        "unsloth-managed",
    ):
        raise ValueError(f"Unsupported inference provider: {provider!r}")
    return resolved


async def create_backend_client(
    provider: str | None = None,
    base_url: str | None = None,
    *,
    echo_probe: bool = True,
) -> Any:
    """Create and connect the requested backend client."""

    resolved = normalize_provider(provider)

    if resolved == "lm-studio":
        try:
            from lm_optimizer.database.repositories import settings_repo
            s = settings_repo.get_all()
            wd_enabled = str(s.get("ram_watchdog_enabled", {}).get("value", "1")).lower() in ("1", "true", "yes")
            wd_threshold = float(s.get("ram_watchdog_threshold_pct", {}).get("value", "0.95") or 0.95)
        except Exception:
            wd_enabled = True
            wd_threshold = 0.95
        client = LMStudioClient(
            base_url=base_url,
            ram_watchdog_enabled=wd_enabled,
            ram_watchdog_threshold_pct=wd_threshold,
        )
        await client.connect(echo_probe=echo_probe)
        return client

    if resolved == "ollama":
        client = OllamaClient(base_url=base_url)
        await client.connect(echo_probe=echo_probe)
        return client

    if resolved == "unsloth":
        client = UnslothClient(base_url=base_url)
        await client.connect(echo_probe=echo_probe)
        return client

    if resolved == "unsloth-managed":
        from lm_optimizer.services.host.unsloth_managed import UnslothManagedClient

        client = UnslothManagedClient(base_url=base_url)
        await client.connect(echo_probe=echo_probe)
        return client

    client = LlamaCppClient(base_url=base_url or "http://127.0.0.1:8080")
    await client.connect()
    return client


async def loaded_model_ids(client: Any) -> set[str]:
    """Best-effort loaded-model ids across backends.

    Ask the backend for live state first: a client-side cache can be stale
    after another process loads a model.
    """

    live = getattr(client, "get_loaded_instances", None)
    if callable(live):
        try:
            instances = await live()
            ids = {str(i.get("model") or "") for i in instances if isinstance(i, dict)}
            if ids:
                return ids
        except Exception:
            pass
    loaded = getattr(client, "_loaded_models", None)
    if loaded:
        return {str(x) for x in loaded}
    refresh = getattr(client, "refresh_running_models", None)
    if callable(refresh):
        try:
            return {str(x) for x in await refresh()}
        except Exception:
            pass
    return set()


async def unload_backend_model(client: Any, model_id: str) -> Any:
    """Unload a model through the backend-specific method name."""

    unload_model = getattr(client, "unload_model", None)
    if callable(unload_model):
        return await unload_model(model_id=model_id)
    return await client.unload(model_id)
