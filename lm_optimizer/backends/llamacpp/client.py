"""llama-server process manager and API client.

Manages the llama-server subprocess lifecycle and provides an async
interface compatible with the BackendClient protocol.
"""

from __future__ import annotations

import asyncio
import subprocess
from dataclasses import dataclass
from typing import Any

import httpx

from lm_optimizer.domain.models import ModelIdentity
from lm_optimizer.logging_config import get_logger

logger = get_logger(__name__)


@dataclass
class LlamaCppCapabilities:
    """What a llama-server endpoint exposes (it owns its loaded model)."""

    version: str = "llama-server"
    supports_load: bool = False
    supports_unload: bool = False
    supports_flash_attention: bool = True
    supports_kv_cache_offload: bool = True

    def get_supported_load_params(self) -> list[str]:
        """Load parameters llama-server accepts on its command line."""
        return [
            "context_length",
            "flash_attention",
            "offload_kv_cache_to_gpu",
            "eval_batch_size",
            "physical_batch_size",
            "parallel",
            "context_checkpoints",
        ]


class LlamaCppClient:
    """Async client for llama-server."""

    backend_name = "llamacpp"

    def __init__(self, base_url: str = "http://127.0.0.1:8080"):
        self.base_url = base_url.rstrip("/")
        self._process: subprocess.Popen[str] | None = None
        self._connected = False
        self._model_ids: set[str] = set()
        self._capabilities = LlamaCppCapabilities()

    async def connect(self, *args: Any, **kwargs: Any) -> None:
        """Check if llama-server is reachable."""
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(f"{self.base_url}/health", timeout=5.0)
                if resp.status_code == 200:
                    self._connected = True
                    logger.info("Connected to llama-server", base_url=self.base_url)
                else:
                    raise ConnectionError(f"llama-server health check failed: {resp.status_code}")
        except Exception as e:
            raise ConnectionError(f"Cannot connect to llama-server at {self.base_url}: {e}")

    async def list_models(self, *args: Any, **kwargs: Any) -> list[ModelIdentity]:
        """List loaded models (llama-server serves one model at a time)."""
        async with httpx.AsyncClient() as client:
            resp = await client.get(f"{self.base_url}/v1/models", timeout=10.0)
            if resp.status_code != 200:
                return []
            data = resp.json()
        items = data.get("data", []) if isinstance(data, dict) else []
        models: list[ModelIdentity] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            model_id = str(item.get("id") or item.get("model") or "").strip()
            if not model_id:
                continue
            models.append(
                ModelIdentity(
                    id=model_id,
                    name=str(item.get("name") or model_id),
                    context_limit=item.get("context_length") or item.get("n_ctx"),
                    size_bytes=item.get("size"),
                )
            )
        self._model_ids = {m.id for m in models}
        return models

    async def refresh_running_models(self) -> set[str]:
        """Return the ids llama-server currently exposes."""
        await self.list_models()
        return set(self._model_ids)

    @property
    def _loaded_models(self) -> set[str]:
        """Cached ids from the last list_models() call (protocol parity)."""
        return set(self._model_ids)

    def get_loaded_model(self, model_id: str) -> str | None:
        """The loaded instance id for a model, or None when not listed.

        llama-server serves one model at a time, so any model the last
        list_models() returned is the loaded one. Never claims a model is
        loaded that the server did not list.
        """
        return model_id if model_id in self._model_ids else None

    async def get_model(self, model_id: str) -> ModelIdentity | None:
        """Get one model's metadata by id."""
        for model in await self.list_models():
            if model.id == model_id:
                return model
        return None

    async def health_check(self) -> bool:
        """Check whether llama-server is responsive."""
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(f"{self.base_url}/health", timeout=4.0)
                return resp.status_code == 200
        except Exception:
            return False

    async def load_model(
        self,
        model_id: str,
        config: Any,
        *args: Any,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Load a model by starting llama-server with the given config.

        For llama.cpp, loading means starting the server process with
        the appropriate CLI arguments. The config must include model_path.
        """
        from .config import LlamaCppArgs, from_load_config

        if isinstance(config, LlamaCppArgs):
            args_obj = config
        elif hasattr(config, "to_api_params"):
            # Convert from LoadConfiguration
            args_obj = from_load_config(
                config,
                model_path=getattr(config, "model_path", ""),
            )
        else:
            args_obj = from_load_config(config)

        cmd = ["llama-server"] + args_obj.to_cli_args()
        logger.info("Starting llama-server", cmd=" ".join(cmd))

        self._process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        # Wait for server to be ready
        for _ in range(30):
            await asyncio.sleep(1)
            try:
                await self.connect()
                return {"success": True, "loaded_config": config}
            except ConnectionError:
                continue

        raise RuntimeError("llama-server failed to start")

    async def generate(
        self,
        model_id: str,
        prompt: str,
        options: dict | None = None,
        *args: Any,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Generate a completion via the OpenAI-compatible endpoint."""
        opts = options or {}
        payload = {
            "model": model_id,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": opts.get("temperature", 0.7),
            "max_tokens": opts.get("max_tokens", 256),
        }

        async with httpx.AsyncClient() as client:
            resp = await client.post(
                f"{self.base_url}/v1/chat/completions",
                json=payload,
                timeout=120.0,
            )
            if resp.status_code == 200:
                data = resp.json()
                choices = data.get("choices", [])
                content = choices[0].get("message", {}).get("content", "") if choices else ""
                usage = data.get("usage", {})
                return {
                    "choices": [{"message": {"content": content}}],
                    "usage": usage,
                    "_stats": {
                        "prompt_tokens": usage.get("prompt_tokens", 0),
                        "completion_tokens": usage.get("completion_tokens", 0),
                        "tokens_per_second": 0.0,
                    },
                }
            raise RuntimeError(f"Generation failed: {resp.status_code}")

    async def chat_completion(
        self,
        model: str,
        input_text: str,
        images: list[str] | None = None,
        temperature: float = 0.7,
        max_output_tokens: int = 512,
        top_p: float | None = None,
        top_k: int | None = None,
        min_p: float | None = None,
        presence_penalty: float | None = None,
        reasoning: str | None = None,
        stop_sequences: list[str] | None = None,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        """OpenAI-compatible completion adapter used by the API routes.

        llama-server exposes an OpenAI-compatible ``/v1/chat/completions``
        endpoint.  Images are passed as data URLs when supplied; other
        sampling options are forwarded only when set.
        """
        content: Any = input_text
        if images:
            content = [{"type": "text", "text": input_text}]
            content.extend({"type": "image_url", "image_url": {"url": url}} for url in images)
        payload: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "user", "content": content}],
            "temperature": temperature,
            "max_tokens": max_output_tokens,
        }
        for key, value in (
            ("top_p", top_p),
            ("top_k", top_k),
            ("min_p", min_p),
            ("presence_penalty", presence_penalty),
        ):
            if value is not None:
                payload[key] = value
        if stop_sequences:
            payload["stop"] = stop_sequences

        async with httpx.AsyncClient() as client:
            resp = await client.post(
                f"{self.base_url}/v1/chat/completions",
                json=payload,
                timeout=float(timeout_s or 120.0),
            )
            resp.raise_for_status()
            data = resp.json()

        usage = data.get("usage", {}) if isinstance(data, dict) else {}
        data.setdefault("_stats", usage)
        return data

    async def unload_model(self, model_id: str, *args: Any, **kwargs: Any) -> bool:
        """Alias for unload() so the API seam works across backends."""
        return await self.unload(model_id)

    async def unload(self, model_id: str, *args: Any, **kwargs: Any) -> bool:
        """Unload by terminating the llama-server process."""
        if self._process:
            self._process.terminate()
            try:
                self._process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._process.kill()
            self._process = None
        self._connected = False
        return True

    @property
    def capabilities(self) -> LlamaCppCapabilities:
        """Backend capabilities (property, matching every other client)."""
        return self._capabilities

    async def close(self) -> None:
        """Close the client."""
        await self.unload("")
