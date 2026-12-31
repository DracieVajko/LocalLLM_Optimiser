"""Generic OpenAI-compatible backend client.

One client for every engine in :mod:`lm_optimizer.engines` (Strata family,
mote, ik_llama.cpp, LiteRT-LM, Colibri, openset-llm, vLLM, SGLang). The engine
server is started by the user or by another app, so - exactly like the Unsloth
client - loading is a verified no-op and unloading is refused: the optimiser
never kills a server it did not start.
"""

from __future__ import annotations

import asyncio
import subprocess
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

import httpx

from lm_optimizer.backends.base import server_root
from lm_optimizer.domain.models import ModelIdentity
from lm_optimizer.engines import EnginePreset, get_engine_preset
from lm_optimizer.logging_config import get_logger
from lm_optimizer.services.host.lm_studio import LoadModelResult

logger = get_logger(__name__)

_UNAUTHORIZED = 401


@dataclass
class OpenAICompatCapabilities:
    """What an OpenAI-compatible engine exposes.

    External servers cannot change their load settings, so every
    ``supports_*`` flag is False unless this client starts the engine itself
    (``server_command``), in which case the llama.cpp family can map the
    optimizer's LoadConfiguration onto llama-server flags.
    """

    engine: EnginePreset
    manages_process: bool = False
    version: str = "openai-compatible"
    supports_context_length: bool = False
    supports_gpu_ratio: bool = False
    supports_flash_attention: bool = False
    supports_kv_cache_offload: bool = False
    supports_kv_cache_placement: bool = False
    supports_kv_cache_quantization: bool = False
    supports_eval_batch_size: bool = False
    supports_physical_batch_size: bool = False
    supports_parallel: bool = False
    supports_context_checkpoints: bool = False
    supports_num_experts: bool = False
    supports_n_cpu_moe: bool = False
    supports_speculative_draft: bool = False
    supports_speculative_mtp: bool = False
    supports_rope_scaling: bool = False
    gpu_via_cli: bool = False
    flash_required: bool = False
    is_moe: bool = False
    has_draft_model: bool = False
    rest_keys: list[str] = field(default_factory=list)
    load_parameters: list[str] = field(default_factory=list)

    def get_supported_load_params(self) -> list[str]:
        """Load parameters this engine can actually be restarted with."""
        if not self.manages_process:
            return []
        params = ["context_length", "flash_attention"]
        for name, enabled in (
            ("eval_batch_size", self.supports_eval_batch_size),
            ("physical_batch_size", self.supports_physical_batch_size),
            ("parallel", self.supports_parallel),
            ("kv_cache_quantization", self.supports_kv_cache_quantization),
            ("n_cpu_moe", self.supports_n_cpu_moe),
        ):
            if enabled:
                params.append(name)
        return params


class OpenAICompatClient:
    """Async client for any engine exposing the OpenAI-compatible API."""

    #: The engine server owns model loading; host guards skip their
    #: eviction/empty-host requirement for this client.
    owns_model_loading: bool = True

    def __init__(
        self,
        engine: str = "strata",
        base_url: str | None = None,
        api_key: str | None = None,
        timeout: float = 120.0,
        transport: httpx.AsyncBaseTransport | None = None,
        server_command: list[str] | None = None,
        extra_args: list[str] | None = None,
        extra_body: dict[str, Any] | None = None,
        startup_timeout: float = 300.0,
    ) -> None:
        self._preset = get_engine_preset(engine)
        self.backend_name: str = self._preset.key
        url = (base_url or self._preset.default_url or "").strip().rstrip("/")
        if not url:
            raise ValueError(
                f"{self._preset.label} has no default endpoint; pass --base-url "
                "(for example http://127.0.0.1:8000)"
            )
        self.base_url = server_root(url)
        self.timeout = timeout
        self._api_key = (api_key or "").strip() or None
        self._transport = transport
        #: Template of the engine command line; ``{model}`` is replaced by the
        #: model id. When set, this client starts and stops the engine itself;
        #: otherwise the server is external and loading is a verified no-op.
        self._server_command = list(server_command) if server_command else None
        #: Flags appended verbatim when the client starts the engine.
        self.extra_args = list(extra_args or [])
        #: Fields merged into every chat-completions request body (sampling
        #: knobs, chat_template_kwargs, ... - anything the engine accepts).
        self.extra_body = dict(extra_body or {})
        self.startup_timeout = startup_timeout
        self._process: subprocess.Popen[str] | None = None
        self._client: httpx.AsyncClient | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._connected = False
        self._capabilities: OpenAICompatCapabilities | None = None
        self._models_cache: list[ModelIdentity] = []
        self._loaded_models: set[str] = set()

    def __repr__(self) -> str:
        return (
            f"OpenAICompatClient(engine={self.backend_name!r}, "
            f"base_url={self.base_url!r}, api_key={'set' if self._api_key else 'unset'})"
        )

    async def __aenter__(self) -> OpenAICompatClient:
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.close()

    # --- HTTP plumbing ---------------------------------------------------

    def _ensure_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if self._client is not None and self._loop is not loop:
            # Tests run several asyncio.run calls on one instance.
            self._client = None
        if self._client is None:
            headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=httpx.Timeout(self.timeout),
                limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
                headers=headers,
                transport=self._transport,
            )
            self._loop = loop
        return self._client

    @property
    def client(self) -> httpx.AsyncClient:
        """The HTTP client (created lazily)."""
        return self._ensure_client()

    async def connect(self, *args: Any, **kwargs: Any) -> None:
        """Probe ``GET /v1/models`` and raise a clear error when it fails."""
        self._ensure_client()
        try:
            await self._request_with_retry("GET", "/v1/models")
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == _UNAUTHORIZED:
                raise ConnectionError(
                    f"{self._preset.label} at {self.base_url} rejected the API key "
                    "(HTTP 401); pass --api-key or unset the keyless restriction"
                ) from exc
            raise ConnectionError(
                f"{self._preset.label} at {self.base_url} returned "
                f"HTTP {exc.response.status_code}"
            ) from exc
        except Exception as exc:
            raise ConnectionError(
                f"{self._preset.label} unreachable at {self.base_url}: {exc}"
            ) from exc
        self._connected = True
        process = self._server_command is not None
        llama_cpp = self._preset.family == "llama.cpp"
        self._capabilities = OpenAICompatCapabilities(
            engine=self._preset,
            manages_process=process,
            supports_context_length=process,
            supports_flash_attention=process,
            supports_eval_batch_size=process,
            supports_physical_batch_size=process,
            supports_parallel=process,
            supports_kv_cache_quantization=process,
            supports_n_cpu_moe=process and llama_cpp,
            gpu_via_cli=process and llama_cpp,
        )

    async def _request_with_retry(
        self,
        method: str,
        path: str,
        *,
        json_data: dict | None = None,
        timeout_s: float | None = None,
        retry: bool = True,
    ) -> httpx.Response:
        """Retry transient transport failures only (same policy as Unsloth)."""
        attempts = 3 if retry else 1
        delay = 1.0
        last_exc: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                resp = await self.client.request(
                    method,
                    path,
                    json=json_data,
                    timeout=httpx.Timeout(timeout_s or self.timeout),
                )
                resp.raise_for_status()
                return resp
            except (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError) as exc:
                last_exc = exc
                if attempt == attempts:
                    break
                await asyncio.sleep(delay)
                delay = min(delay * 2, 10.0)
        assert last_exc is not None
        raise last_exc

    # --- models ----------------------------------------------------------

    async def list_models(self, force_refresh: bool = False) -> list[ModelIdentity]:
        """List the models the server currently serves."""
        if self._models_cache and not force_refresh:
            return list(self._models_cache)
        resp = await self._request_with_retry("GET", "/v1/models")
        data = resp.json()
        items = data.get("data", []) if isinstance(data, dict) else []
        models: list[ModelIdentity] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            model_id = str(item.get("id") or item.get("model") or "").strip()
            if not model_id:
                continue
            meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
            context = (
                item.get("context_length")
                or item.get("n_ctx")
                or item.get("max_model_len")
                or meta.get("n_ctx")
            )
            models.append(
                ModelIdentity(
                    id=model_id,
                    name=str(item.get("name") or model_id),
                    context_limit=context,
                    size_bytes=item.get("size") or meta.get("size"),
                )
            )
        self._models_cache = models
        self._loaded_models = {m.id for m in models}
        return list(models)

    async def refresh_running_models(self) -> set[str]:
        await self.list_models(force_refresh=True)
        return set(self._loaded_models)

    @property
    def _loaded_model_ids(self) -> set[str]:
        return set(self._loaded_models)

    def get_loaded_model(self, model_id: str) -> str | None:
        """The served id for ``model_id``, or None when the server does not list it."""
        return model_id if model_id in self._loaded_models else None

    async def get_model(self, model_id: str) -> ModelIdentity | None:
        for model in await self.list_models(force_refresh=True):
            if model.id == model_id:
                return model
        return None

    async def get_loaded_instances(self) -> list[dict]:
        """Report served models as instance-shaped dicts (no config known)."""
        models = await self.list_models(force_refresh=True)
        return [
            {"instance_id": model.id, "model": model.id, "config": {}}
            for model in models
            if model.id in self._loaded_models
        ]

    async def health_check(self) -> bool:
        try:
            resp = await self.client.get("/health", timeout=4.0)
            return resp.status_code == 200
        except Exception:
            return False

    # --- backend seam ----------------------------------------------------

    async def load_model(
        self,
        model_id: str,
        config: Any,
        *args: Any,
        **kwargs: Any,
    ) -> LoadModelResult:
        """Start the engine (when a command is configured) or verify it serves the model."""
        if self._server_command is not None:
            return await self._start_engine(model_id, config)
        try:
            await self.list_models(force_refresh=True)
        except Exception as exc:
            return LoadModelResult(
                success=False, error=f"{self._preset.label} /v1/models failed: {exc}"
            )
        if model_id not in self._loaded_models:
            return LoadModelResult(
                success=False,
                error=(
                    f"{self._preset.label} does not serve {model_id!r}. Start its "
                    "server with this model first; the requested load config was not applied."
                ),
            )
        logger.warning(
            "Engine manages loading; the applied load config is unknown",
            engine=self.backend_name,
            model=model_id,
        )
        return LoadModelResult(success=True, identifier=model_id, loaded_config=None)

    async def _start_engine(self, model_id: str, config: Any = None) -> LoadModelResult:
        """Spawn the engine command and wait until it answers."""
        if self._process is not None and self._process.poll() is None:
            if await self.health_check():
                return LoadModelResult(success=True, identifier=model_id, loaded_config=None)
            return LoadModelResult(
                success=False, error=f"{self._preset.label} process is running but not healthy"
            )
        assert self._server_command is not None
        cmd = [part.replace("{model}", model_id) for part in self._server_command]
        if config is not None and hasattr(config, "to_dict") and self._preset.family == "llama.cpp":
            # Map the optimizer's LoadConfiguration onto llama-server flags so the
            # search space is really applied, not just recorded.
            from lm_optimizer.backends.llamacpp.config import from_load_config

            cmd.extend(from_load_config(config, model_path=model_id).to_cli_args())
        cmd.extend(self.extra_args)
        parsed = urllib.parse.urlsplit(self.base_url)
        if "--port" not in cmd:
            cmd.extend(["--host", parsed.hostname or "127.0.0.1", "--port", str(parsed.port or 80)])
        logger.info("Starting engine", engine=self.backend_name, cmd=" ".join(cmd))
        try:
            self._process = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
            )
        except OSError as exc:
            return LoadModelResult(success=False, error=f"cannot start {cmd[0]}: {exc}")
        deadline = asyncio.get_running_loop().time() + self.startup_timeout
        while asyncio.get_running_loop().time() < deadline:
            if self._process.poll() is not None:
                code = self._process.returncode
                self._process = None
                return LoadModelResult(
                    success=False, error=f"{self._preset.label} exited with code {code}"
                )
            if await self.health_check():
                await self.list_models(force_refresh=True)
                return LoadModelResult(success=True, identifier=model_id, loaded_config=None)
            await asyncio.sleep(1)
        return LoadModelResult(
            success=False,
            error=f"{self._preset.label} did not answer within {self.startup_timeout:.0f} s",
        )

    async def unload_model(
        self, model_id: str | None = None, identifier: str | None = None
    ) -> bool:
        """Stop the engine this client started; refuse when it is external."""
        if self._process is not None:
            return self._stop_process()
        logger.warning(
            "Refusing to unload a model managed by the engine server",
            engine=self.backend_name,
            model=model_id,
            identifier=identifier,
        )
        return False

    def _stop_process(self) -> bool:
        """Terminate the engine process this client started."""
        proc, self._process = self._process, None
        if proc is None or proc.poll() is not None:
            return True
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        return True

    async def ensure_unloaded(self, model_id: str) -> bool:
        """True only when nothing is loaded; stops only a process this client started."""
        if self._process is not None:
            self._stop_process()
            return True
        try:
            await self.list_models(force_refresh=True)
        except Exception as exc:
            logger.warning("Engine model state check failed", model=model_id, error=str(exc))
            return False
        return model_id not in self._loaded_models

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
        timeout_cap_s: float | None = None,
        retry: bool = True,
    ) -> dict[str, Any]:
        """OpenAI-compatible chat completion."""
        effective_timeout = timeout_s
        if timeout_cap_s is not None:
            cap = max(1.0, float(timeout_cap_s))
            # A cap alone is the caller's budget for this request (e.g. a slow
            # CPU engine); it only limits an explicitly requested timeout.
            effective_timeout = cap if effective_timeout is None else min(effective_timeout, cap)
        if effective_timeout is None:
            # Slow CPU engines: scale the per-request timeout with the
            # generation budget (1.5 s per allowed token, capped at 1 hour)
            # instead of the 120 s default, which aborts valid long generations.
            effective_timeout = max(self.timeout, min(7200.0, float(max_output_tokens) * 1.5))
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
        for name, value in (
            ("top_p", top_p),
            ("top_k", top_k),
            ("min_p", min_p),
            ("presence_penalty", presence_penalty),
        ):
            if value is not None:
                payload[name] = value
        if stop_sequences:
            payload["stop"] = stop_sequences
        if reasoning is not None:
            template_kwargs = dict(payload.get("chat_template_kwargs") or {})
            template_kwargs.setdefault("enable_thinking", reasoning not in ("off", "none", "false"))
            payload["chat_template_kwargs"] = template_kwargs
        # Everything the engine accepts beyond the modelled fields: merged last
        # so an explicit extra body entry wins.
        payload.update(self.extra_body)
        resp = await self._request_with_retry(
            "POST",
            "/v1/chat/completions",
            json_data=payload,
            timeout_s=effective_timeout,
            retry=retry,
        )
        data = resp.json()
        usage = data.get("usage", {}) if isinstance(data, dict) else {}
        # llama.cpp-family servers report their own generation timings. Prefer
        # them over wall-clock so network latency between this client and a
        # remote server (e.g. a Raspberry Pi over Tailscale) does not distort
        # tokens/s.
        timings = data.get("timings") if isinstance(data, dict) else None
        if isinstance(timings, dict) and timings:
            stats = dict(usage)
            if timings.get("predicted_per_second"):
                stats.setdefault("tokens_per_second", timings["predicted_per_second"])
            if timings.get("prompt_ms"):
                stats.setdefault("time_to_first_token_seconds", float(timings["prompt_ms"]) / 1000.0)
            data["_stats"] = stats
        else:
            data.setdefault("_stats", usage)
        # Normalise the reasoning split llama.cpp-family servers report: the
        # benchmark reads thinking_text separately from the answer content.
        choices = data.get("choices") or []
        message = (choices[0] or {}).get("message") if choices else None
        if isinstance(message, dict):
            reasoning_text = message.get("reasoning_content") or message.get("reasoning")
            if reasoning_text and not data.get("thinking_text"):
                data["thinking_text"] = reasoning_text
        return data

    async def generate(
        self,
        model_id: str,
        prompt: str,
        options: dict | None = None,
        *args: Any,
        **kwargs: Any,
    ) -> dict:
        """Generate a completion (delegates to chat_completion)."""
        opts = options or {}
        return await self.chat_completion(
            model=model_id,
            input_text=prompt,
            temperature=opts.get("temperature", 0.7),
            max_output_tokens=opts.get("max_output_tokens", opts.get("max_tokens", 512)),
            top_p=opts.get("top_p"),
            top_k=opts.get("top_k"),
            min_p=opts.get("min_p"),
            presence_penalty=opts.get("presence_penalty"),
            reasoning=opts.get("reasoning"),
            stop_sequences=opts.get("stop_sequences") or opts.get("stop"),
        )

    async def unload(self, model_id: str, *args: Any, **kwargs: Any) -> bool:
        """Refuse: the engine server owns the model."""
        return await self.unload_model(model_id)

    @property
    def capabilities(self) -> OpenAICompatCapabilities:
        """Detected server capabilities (connect() first)."""
        if self._capabilities is None:
            raise RuntimeError("Capabilities not detected. Call connect() first.")
        return self._capabilities

    async def close(self) -> None:
        if self._process is not None:
            self._stop_process()
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        self._loop = None
        self._connected = False
        self._capabilities = None
