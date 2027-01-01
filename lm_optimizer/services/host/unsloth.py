"""Unsloth Desktop host client (inference-only, phase A).

Unsloth Desktop serves an authenticated, OpenAI-compatible ``llama-server``:
``/v1/models``, ``/v1/props`` and ``/v1/chat/completions``. The app owns model
loading, so this client never applies a load config and never unloads:

- ``load_model`` is a verified no-op: it succeeds only when ``/v1/models``
  already reports the model loaded, and always returns ``loaded_config=None``
  so echo verification stays UNKNOWN instead of claiming a MATCH.
- ``unload_model`` always refuses (returns False) and calls no endpoint;
  ``ensure_unloaded`` is True only when nothing is loaded.
- ``get_context_length`` reports the context actually served (from
  ``/v1/props``); the requested load config is never reported as applied.

Every request carries ``Authorization: Bearer <key>``. The key is resolved from
the constructor, the ``unsloth_api_key`` setting, then ``UNSLOTH_API_KEY``, and
is never rendered (``__repr__`` only says whether one is set).
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass

import httpx
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from lm_optimizer.backends.base import server_root
from lm_optimizer.database.repositories import settings_repo
from lm_optimizer.domain.models import ModelIdentity
from lm_optimizer.logging_config import get_logger
from lm_optimizer.services import live_output
from lm_optimizer.services.host.lm_studio import LoadModelResult
from lm_optimizer.services.secret_store import reveal

logger = get_logger(__name__)

UNSLOTH_DEFAULT_URL = "http://127.0.0.1:8888"

# Transient-error retry policy (same shape as the other host clients).
UNSLOTH_MAX_RETRIES = 3
UNSLOTH_RETRY_DELAY = 1.0

_UNAUTHORIZED = 401
_AUTH_ERROR_MESSAGE = (
    "Unsloth rejected the API key (401). Create one in Unsloth: Settings -> API."
)

#: Why optimize must refuse Unsloth in phase A (it owns loading; there is no
#: load config to optimize).
OPTIMIZE_UNSUPPORTED_REASON = (
    "Unsloth support is inference-only in phase A; optimizing load configs "
    "there is phase B. Use benchmark or sandbox instead."
)

#: What every benchmark/sandbox report must admit about a requested load.
UNSLOTH_LOAD_NOTE = (
    "Unsloth manages loading; the requested load config was not applied"
)


def refuse_optimize_on_unsloth(client: object) -> str | None:
    """Reason optimize must refuse *client*, or None when it may proceed.

    Unsloth Desktop owns model loading in phase A, so an optimizer run would
    tune load configs the app never applies. This is a backend check, not a
    server call: the refusal happens before anything is loaded.
    """
    if getattr(client, "backend_name", "") == "unsloth":
        return OPTIMIZE_UNSUPPORTED_REASON
    return None


@dataclass
class UnslothCapabilities:
    """What the inference-only Unsloth endpoint exposes.

    Unsloth owns model loading, so there are no applicable load parameters and
    no unload support; the flags say so instead of implying LM Studio features.
    """

    version: str = "unknown"
    supports_load: bool = False
    supports_unload: bool = False

    def get_supported_load_params(self) -> list[str]:
        """No load parameters can be applied through this endpoint."""
        return []


def _resolve_api_key(api_key: str | None) -> str:
    """Resolve the key: constructor, stored setting, then environment."""
    if api_key:
        return api_key
    stored = reveal(settings_repo.get("unsloth_api_key", "") or "")
    if stored:
        return stored
    return os.environ.get("UNSLOTH_API_KEY", "")


def _error_message(exc: httpx.HTTPStatusError) -> str:
    """Extract the server error message from an HTTP error response."""
    try:
        data = exc.response.json()
        err = data.get("error", data)
        if isinstance(err, dict):
            return str(err.get("message", err))
        return str(err)
    except Exception:
        return f"HTTP {exc.response.status_code}"


def _context_limit(item: dict) -> int | None:
    """The most tokens the model itself can take.

    ``context_length`` is only what the loaded model was opened with and is
    missing for the others, so the model's own limit comes first.
    """
    for key in ("native_context_length", "max_context_length", "context_length", "max_model_len"):
        value = item.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
    return None


def _timings_to_stats(timings: dict | None) -> dict:
    """Map llama-server ``timings`` onto the internal stats keys.

    Missing fields stay absent (never invented), so a response without timings
    yields an empty stats dict.
    """
    if not isinstance(timings, dict) or not timings:
        return {}
    stats: dict = {}
    if timings.get("predicted_per_second") is not None:
        stats["tokens_per_second"] = float(timings["predicted_per_second"])
    if timings.get("prompt_ms") is not None:
        stats["time_to_first_token_seconds"] = float(timings["prompt_ms"]) / 1000.0
    if timings.get("prompt_n") is not None:
        stats["input_tokens"] = int(timings["prompt_n"])
    if timings.get("predicted_n") is not None:
        stats["total_output_tokens"] = int(timings["predicted_n"])
    return stats


class _StreamUnsupported(Exception):
    """The server rejected streaming; fall back to the plain request."""


_THINK_LOOP_MIN_CHARS = 400
#: Minimum budget for the answer after the thinking budget was spent. The
#: answer needs room even when the caller's cap was tiny.
_HANDOFF_MIN_TOKENS = 256

_THINKING_OFF = {"off", "none", "disabled", "false", "no"}
_THINKING_ON = {"on", "true", "yes", "enabled", "low", "medium", "high", "xhigh"}


def _thinking_template_kwargs(reasoning: str | None) -> dict | None:
    """Map an explicit reasoning mode to the template's ``enable_thinking``.

    Returns None for an unset or open-ended value (``default``, ``any``, an
    unknown string), so the server keeps its own default instead of this
    client guessing.
    """
    value = (reasoning or "").strip().lower()
    if value in _THINKING_OFF:
        return {"enable_thinking": False}
    if value in _THINKING_ON:
        return {"enable_thinking": True}
    return None


def is_looping_thinking(text: str) -> bool:
    """True when the thinking tail repeats one block at least four times.

    Same heuristic as ``is_looping`` in Claude's sandbox_thinkguard module: a
    reasoning loop is cut before it burns the whole output budget, and the
    answer is then forced with a second request.
    """
    tail = text[-3000:]
    if len(tail) < _THINK_LOOP_MIN_CHARS:
        return False
    for size in (60, 120, 240, 480):
        unit = tail[-size:]
        if unit.strip() and tail.count(unit) >= 4:
            return True
    return False


class UnslothClient:
    """Inference-only client for Unsloth Desktop's authenticated API."""

    backend_name: str = "unsloth"
    #: Unsloth owns model loading: the model is always resident and is never
    #: unloaded by this optimizer. Guards that demand an empty host must skip
    #: their eviction/empty-host requirement for this client.
    owns_model_loading: bool = True

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout: float = 120.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = server_root(base_url or UNSLOTH_DEFAULT_URL)
        self.timeout = timeout
        self._transport = transport
        self._api_key = _resolve_api_key(api_key)
        self._client: httpx.AsyncClient | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._connected = False
        self._capabilities: UnslothCapabilities | None = None
        self._models_cache: list[ModelIdentity] = []
        self._loaded_models: set[str] = set()
        #: Set after the server rejects a streaming request, so later calls go
        #: straight to the plain path instead of paying a doomed round trip.
        self._stream_unsupported = False

    def __repr__(self) -> str:
        return (
            f"UnslothClient(base_url={self.base_url!r}, "
            f"api_key={'set' if self._api_key else 'unset'})"
        )

    async def __aenter__(self) -> UnslothClient:
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.close()

    def _ensure_client(self) -> httpx.AsyncClient:
        """Create (or reuse) the HTTP client for the running event loop."""
        loop = asyncio.get_running_loop()
        if self._client is not None and self._loop is not loop:
            # A previous loop owned the old client (tests run several
            # asyncio.run calls on one instance); drop it and start fresh.
            self._client = None
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=httpx.Timeout(self.timeout),
                limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
                headers={"Authorization": f"Bearer {self._api_key}"},
                transport=self._transport,
            )
            self._loop = loop
        return self._client

    @property
    def client(self) -> httpx.AsyncClient:
        """Get the HTTP client (created lazily)."""
        return self._ensure_client()

    async def connect(self, echo_probe: bool = True) -> None:
        """Probe ``GET /v1/models`` and raise a clear error when it fails.

        ``echo_probe`` is accepted for host-client signature parity; Unsloth
        owns loading, so there is nothing to probe.
        """
        self._ensure_client()
        try:
            await self._request_with_retry("GET", "/v1/models")
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == _UNAUTHORIZED:
                raise ConnectionError(_AUTH_ERROR_MESSAGE) from exc
            raise ConnectionError(
                f"Unsloth server at {self.base_url} returned "
                f"HTTP {exc.response.status_code}: {_error_message(exc)}"
            ) from exc
        except Exception as exc:
            raise ConnectionError(
                f"Unsloth server unreachable at {self.base_url}: {exc}"
            ) from exc
        self._connected = True
        self._capabilities = UnslothCapabilities()

    @property
    def capabilities(self) -> UnslothCapabilities:
        """Get detected server capabilities."""
        if self._capabilities is None:
            raise RuntimeError("Capabilities not detected. Call connect() first.")
        return self._capabilities

    async def close(self) -> None:
        """Close the client connection."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        self._loop = None
        self._connected = False
        self._capabilities = None

    async def _request_with_retry(
        self,
        method: str,
        path: str,
        *,
        json_data: dict | None = None,
        timeout_s: float | None = None,
        attempts: int | None = None,
    ) -> httpx.Response:
        """Make an HTTP request, retrying transient transport failures only."""
        retry_config = AsyncRetrying(
            stop=stop_after_attempt(attempts or UNSLOTH_MAX_RETRIES),
            wait=wait_exponential(multiplier=UNSLOTH_RETRY_DELAY, min=1, max=10),
            retry=retry_if_exception_type(
                (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError)
            ),
            reraise=True,
        )

        request_timeout = httpx.Timeout(timeout_s) if timeout_s else None
        async for attempt in retry_config:
            with attempt:
                kwargs: dict = {}
                if request_timeout is not None:
                    kwargs["timeout"] = request_timeout
                response = await self.client.request(method, path, json=json_data, **kwargs)
                response.raise_for_status()
                return response

        raise RuntimeError("Retry logic failed unexpectedly")

    async def list_models(self, force_refresh: bool = False) -> list[ModelIdentity]:
        """List models from ``GET /v1/models`` and remember which are loaded."""
        if force_refresh:
            self._models_cache = []
        if self._models_cache and not force_refresh:
            return self._models_cache

        response = await self._request_with_retry("GET", "/v1/models")
        data = response.json()
        items = data.get("data", []) if isinstance(data, dict) else []

        models: list[ModelIdentity] = []
        loaded: set[str] = set()
        for item in items:
            model_id = str(item.get("id") or "")
            if not model_id:
                continue
            # A listed model is loaded unless the server says otherwise:
            # llama-server may omit ``loaded`` entirely. Only an explicit
            # ``false`` means not loaded (never fail every load on a missing key).
            if item.get("loaded") is not False:
                loaded.add(model_id)
            models.append(
                ModelIdentity(
                    id=model_id,
                    name=item.get("name") or model_id,
                    context_limit=_context_limit(item),
                    size_bytes=item.get("size"),
                )
            )

        self._models_cache = models
        self._loaded_models = loaded
        return models

    async def get_model(self, model_id: str) -> ModelIdentity | None:
        """Get a specific model's identity."""
        for model in await self.list_models():
            if model.id == model_id:
                return model
        return None

    async def get_loaded_instances(self) -> list[dict]:
        """Report loaded models as instance-shaped dicts (no config known)."""
        models = await self.list_models(force_refresh=True)
        return [
            {"instance_id": model.id, "model": model.id, "config": {}}
            for model in models
            if model.id in self._loaded_models
        ]

    async def health_check(self) -> bool:
        """True when ``/v1/models`` answers."""
        try:
            await self._request_with_retry("GET", "/v1/models")
        except Exception:
            return False
        return True

    async def get_context_length(self) -> int | None:
        """Context the running llama-server actually serves (``GET /v1/props``).

        Unsloth owns loading, so this is the only honest source of the context
        in effect: ``default_generation_settings.n_ctx`` first, then a
        top-level ``n_ctx``. Returns None when the server reports none - a
        value is never invented.
        """
        try:
            response = await self._request_with_retry(
                "GET", "/v1/props", attempts=1
            )
            data = response.json()
        except Exception as exc:
            logger.warning("Unsloth /v1/props failed", error=str(exc)[:160])
            return None
        if not isinstance(data, dict):
            return None
        settings = data.get("default_generation_settings")
        candidates: list = []
        if isinstance(settings, dict):
            candidates.append(settings.get("n_ctx"))
        candidates.append(data.get("n_ctx"))
        for value in candidates:
            try:
                context = int(value)
            except (TypeError, ValueError):
                continue
            if context > 0:
                return context
        return None

    async def load_model(
        self,
        model_id: str,
        load_config: object,
    ) -> LoadModelResult:
        """Verified no-op: succeed only if Unsloth already loaded the model.

        The applied configuration is unknown (the app owns loading), so the
        result carries ``loaded_config=None`` - never a fabricated echo.
        """
        try:
            await self.list_models(force_refresh=True)
        except httpx.HTTPStatusError as exc:
            return LoadModelResult(
                success=False, error=f"Unsloth /v1/models failed: {_error_message(exc)}"
            )
        except Exception as exc:
            return LoadModelResult(
                success=False, error=f"Unsloth server unreachable: {exc}"
            )

        if model_id not in self._loaded_models:
            return LoadModelResult(
                success=False,
                error=(
                    f"Unsloth has not loaded {model_id!r}. Load it in the Unsloth "
                    "app first; the requested load config was not applied."
                ),
            )

        logger.warning(
            "Unsloth manages loading; the applied load config is unknown",
            model=model_id,
            requested_config=(
                load_config.to_dict() if hasattr(load_config, "to_dict") else None
            ),
        )
        return LoadModelResult(success=True, identifier=model_id, loaded_config=None)

    async def unload_model(
        self, model_id: str | None = None, identifier: str | None = None
    ) -> bool:
        """Always refuse: the Unsloth app owns the model. No endpoint is called."""
        logger.warning(
            "Refusing to unload a model managed by Unsloth",
            model=model_id,
            identifier=identifier,
        )
        return False

    async def ensure_unloaded(self, model_id: str) -> bool:
        """True only when nothing is loaded; never unloads anything."""
        try:
            await self.list_models(force_refresh=True)
        except Exception as exc:
            logger.warning(
                "Unsloth model state check failed", model=model_id, error=str(exc)
            )
            return False
        if model_id in self._loaded_models:
            logger.warning(
                "Unsloth still has the model loaded; refusing to unload",
                model=model_id,
            )
            return False
        return True

    async def chat_completion(
        self,
        model: str,
        input_text: str,
        images: list[str] | None = None,
        temperature: float | None = 0.7,
        max_output_tokens: int = 512,
        top_p: float | None = None,
        top_k: int | None = None,
        min_p: float | None = None,
        presence_penalty: float | None = None,
        reasoning: str | None = None,
        stop_sequences: list[str] | None = None,
        timeout_cap_s: float | None = None,
        retry: bool = True,
    ) -> dict:
        """POST ``/v1/chat/completions`` and normalize llama-server metrics.

        ``reasoning`` is forwarded as the template's ``enable_thinking``
        variable when it names an explicit mode; Unsloth owns the rest of its
        reasoning settings. Images become OpenAI ``image_url`` content parts. The server's ``timings`` map onto
        ``_stats`` and ``reasoning_content``/``reasoning`` onto
        ``thinking_text``; anything the server did not report stays absent.
        """
        if images:
            content: object = [{"type": "text", "text": input_text}]
            for image in images:
                content.append({"type": "image_url", "image_url": {"url": image}})
        else:
            content = input_text

        body: dict = {
            "model": model,
            "messages": [{"role": "user", "content": content}],
            "max_tokens": max_output_tokens,
            # Unsloth Studio enables tools by default when the key is omitted
            # (``set_tool_policy_default(True)`` in ``studio run``). Every
            # request states the policy explicitly so a server default cannot
            # inject tool/skill behaviour into an ordinary benchmark prompt.
            "enable_tools": False,
        }
        thinking = _thinking_template_kwargs(reasoning)
        if thinking is not None:
            # The GGUF chat template switches reasoning with a boolean
            # ``enable_thinking`` variable (verified against the served
            # template in scripts/verify_prompt_tokens.py). Without this, an
            # explicit ``reasoning="off"`` would be silently ignored while
            # LM Studio honours it.
            body["chat_template_kwargs"] = thinking
        body.update(
            {
                key: value
                for key, value in (
                    # Left out, Unsloth uses what its own chat would use.
                    ("temperature", temperature),
                    ("top_p", top_p),
                    ("top_k", top_k),
                    ("min_p", min_p),
                    ("presence_penalty", presence_penalty),
                )
                if value is not None
            }
        )
        if stop_sequences:
            body["stop"] = stop_sequences

        timeout_s: float | None = None
        if timeout_cap_s is not None:
            timeout_s = min(self.timeout, max(1.0, float(timeout_cap_s)))

        # Unsloth's server does not return ``timings``, so a plain request
        # leaves TTFT and prompt speed unmeasured. Streaming lets us time the
        # first delta and the decode window ourselves. If the server rejects
        # streaming, fall back to the plain request (metrics stay absent, and
        # the UI labels them as estimated).
        if not self._stream_unsupported:
            try:
                return await self._stream_completion(model, body, timeout_s)
            except _StreamUnsupported:
                self._stream_unsupported = True
                logger.info("Unsloth server rejected streaming; using plain request")

        response = await self._request_with_retry(
            "POST",
            "/v1/chat/completions",
            json_data=body,
            timeout_s=timeout_s,
            attempts=1 if not retry else None,
        )
        data = response.json()
        if not isinstance(data, dict):
            data = {"choices": [], "raw": data}

        return self._normalise_chat(data)

    @staticmethod
    def _normalise_chat(data: dict) -> dict:
        """Attach ``_stats`` and ``thinking_text`` to a non-streaming reply."""
        if not isinstance(data, dict):
            data = {"choices": [], "raw": data}
        choices = data.get("choices") or []
        message = choices[0].get("message") if choices else None
        if not isinstance(message, dict):
            message = {}
        data["_stats"] = _timings_to_stats(data.get("timings"))
        data["thinking_text"] = (
            message.get("reasoning_content") or message.get("reasoning") or ""
        )
        return data

    async def _stream_completion(
        self, model: str, body: dict, timeout_s: float | None
    ) -> dict:
        """Stream one completion and derive TTFT and decode speed.

        Tries ``stream_options.include_usage`` first (exact token counts),
        then plain streaming. Raises ``_StreamUnsupported`` when the server
        rejects both so the caller can use the plain request.
        """
        payload = dict(body, stream=True, stream_options={"include_usage": True})
        try:
            result = await self._stream_once(model, payload, timeout_s)
        except _StreamUnsupported:
            payload.pop("stream_options", None)
            result = await self._stream_once(model, payload, timeout_s)
        return await self._answer_after_thinking(model, payload, result, timeout_s) or result

    async def _answer_after_thinking(
        self, model: str, payload: dict, result: dict, timeout_s: float | None
    ) -> dict | None:
        """Ask for the answer when the budget was spent entirely on thinking.

        A reasoning model can hit ``max_tokens`` before writing any content.
        That is a useless zero-output failure when the analysis is already
        done: keep the model resident, feed its own reasoning back as an
        assistant turn, and request the final answer with a fresh budget.
        Returns None when no handoff is needed or it failed safely.
        """
        choices = result.get("choices") or [{}]
        content = str((choices[0].get("message") or {}).get("content") or "")
        thinking = str(result.get("thinking_text") or "")
        stats = result.get("_stats") or {}
        max_tokens = int(payload.get("max_tokens") or 0)
        finish = choices[0].get("finish_reason")
        spent = int(stats.get("total_output_tokens") or 0)
        hit_cap = (
            finish == "length"
            or (max_tokens > 0 and spent >= max_tokens)
            or result.get("_cut_reason") == "loop"
        )
        if content.strip() or not thinking.strip() or not hit_cap:
            return None
        messages = list(payload.get("messages") or [])
        budget = max(_HANDOFF_MIN_TOKENS, max_tokens)
        # A new user turn makes a reasoning model start a second reasoning
        # block (measured: 264 tokens, 4.8 s and still no answer). Ending the
        # conversation with a prefilled assistant turn is a continuation: the
        # model writes the answer directly (10 tokens, 0.3 s on the same
        # question). If a server rejects or ignores the prefill, fall back to
        # the explicit user instruction.
        attempts = [
            messages
            + [
                {
                    "role": "assistant",
                    "content": thinking.strip() + "\n\nFinal answer: ",
                }
            ],
            messages
            + [
                {"role": "assistant", "content": thinking.strip()},
                {
                    "role": "user",
                    "content": (
                        "Stop reasoning now. Using the analysis above, output "
                        "the final answer directly and concisely, with no "
                        "further analysis."
                    ),
                },
            ],
        ]
        second: dict | None = None
        for attempt in attempts:
            try:
                candidate = await self._stream_once(
                    model,
                    dict(payload, messages=attempt, max_tokens=budget),
                    timeout_s,
                )
            except Exception as exc:
                logger.warning(
                    "Thinking-cap handoff attempt failed", error=str(exc)[:160]
                )
                continue
            candidate_content = str(
                ((candidate.get("choices") or [{}])[0].get("message") or {}).get(
                    "content"
                )
                or ""
            )
            if candidate_content.strip():
                second = candidate
                break
            second = second or candidate
        if second is None:
            return None
        second_stats = dict(second.get("_stats") or {})
        # TTFT belongs to the whole exchange (first phase); decode speed is the
        # second phase, the one that actually produced the answer.
        if stats.get("time_to_first_token_seconds") is not None:
            second_stats["time_to_first_token_seconds"] = stats[
                "time_to_first_token_seconds"
            ]
        second_stats["total_output_tokens"] = spent + int(
            second_stats.get("total_output_tokens") or 0
        )
        # Everything written before the handoff was thinking.
        later = second_stats.pop("reasoning_output_tokens", None)
        if later is None:
            later = (second_stats.pop("thinking_share", 0.0) or 0.0) * (
                second_stats["total_output_tokens"] - spent
            )
        second_stats["reasoning_output_tokens"] = spent + round(later)
        second_stats["thinking_seconds"] = float(stats.get("thinking_seconds") or 0.0) + float(
            second_stats.get("thinking_seconds") or 0.0
        )
        second_stats["answer_after_thinking"] = True
        second_stats["thinking_cut"] = result.get("_cut_reason") or "budget"
        second["_stats"] = second_stats
        second["thinking_text"] = thinking + str(second.get("thinking_text") or "")
        return second

    async def _stream_once(
        self, model: str, payload: dict, timeout_s: float | None
    ) -> dict:
        started = time.perf_counter()
        first_at: float | None = None
        content_parts: list[str] = []
        thinking_parts: list[str] = []
        usage: dict = {}
        chunk_tokens = thinking_chunks = 0
        answer_at: float | None = None
        finish_reason: str | None = None
        cut_reason: str | None = None
        raw_lines: list[str] = []
        saw_data = False
        try:
            async with self.client.stream(
                "POST",
                "/v1/chat/completions",
                json=payload,
                timeout=timeout_s if timeout_s is not None else self.timeout,
            ) as response:
                if response.status_code == 400:
                    raise _StreamUnsupported("streaming rejected")
                response.raise_for_status()
                async for line in response.aiter_lines():
                    raw_lines.append(line)
                    if not line.startswith("data:"):
                        continue
                    saw_data = True
                    raw = line[5:].strip()
                    if not raw or raw == "[DONE]":
                        continue
                    try:
                        chunk = json.loads(raw)
                    except ValueError:
                        continue
                    if not isinstance(chunk, dict):
                        continue
                    if chunk.get("usage"):
                        usage = chunk["usage"] or {}
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    if choices[0].get("finish_reason"):
                        finish_reason = str(choices[0]["finish_reason"])
                    delta = choices[0].get("delta") or {}
                    text = delta.get("content") or ""
                    think = (
                        delta.get("reasoning_content")
                        or delta.get("reasoning")
                        or ""
                    )
                    if (text or think) and first_at is None:
                        first_at = time.perf_counter()
                    live_output.emit(str(text), str(think))
                    if text:
                        if answer_at is None and str(text).strip():
                            answer_at = time.perf_counter()
                        content_parts.append(str(text))
                        chunk_tokens += 1
                    if think:
                        thinking_parts.append(str(think))
                        thinking_chunks += 1
                        # A repeated reasoning block will never end on its
                        # own: stop reading now and answer from what we have.
                        if not content_parts and is_looping_thinking(
                            "".join(thinking_parts)
                        ):
                            cut_reason = "loop"
                            # Close the response before the handoff request.
                            # This sends the client disconnect immediately;
                            # whether the server aborts its generation is a
                            # server property and must be verified live (see
                            # docs/DEVELOPMENT.md).
                            await response.aclose()
                            break
                if not saw_data:
                    # The server ignored ``stream`` and sent one plain JSON
                    # reply: normalise it exactly like the non-streaming path.
                    try:
                        plain = json.loads("\n".join(raw_lines))
                    except ValueError:
                        plain = None
                    if isinstance(plain, dict):
                        return self._normalise_chat(plain)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 400:
                raise _StreamUnsupported("streaming rejected") from exc
            raise
        ended = time.perf_counter()
        output_tokens = usage.get("completion_tokens")
        if output_tokens is None:
            output_tokens = chunk_tokens
        input_tokens = usage.get("prompt_tokens")
        stats: dict = {}
        if first_at is not None:
            stats["time_to_first_token_seconds"] = round(first_at - started, 6)
            decode_s = ended - first_at
            if decode_s > 0 and output_tokens:
                stats["tokens_per_second"] = round(float(output_tokens) / decode_s, 4)
        if input_tokens is not None:
            stats["input_tokens"] = int(input_tokens)
        if output_tokens:
            stats["total_output_tokens"] = int(output_tokens)
        details = usage.get("completion_tokens_details")
        if isinstance(details, dict) and details.get("reasoning_tokens") is not None:
            stats["reasoning_output_tokens"] = int(details["reasoning_tokens"])
        elif thinking_chunks:
            # One streamed piece is about one token in both channels.
            stats["thinking_share"] = thinking_chunks / (thinking_chunks + chunk_tokens)
        if thinking_chunks and first_at is not None:
            stats["thinking_seconds"] = round((answer_at or ended) - first_at, 3)
        return {
            "id": f"resp_{int(started * 1000)}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": "".join(content_parts),
                    },
                    "finish_reason": finish_reason or "stop",
                }
            ],
            "usage": {
                "prompt_tokens": int(input_tokens or 0),
                "completion_tokens": int(output_tokens or 0),
                "total_tokens": int((input_tokens or 0) + (output_tokens or 0)),
            },
            "_stats": stats,
            "_cut_reason": cut_reason,
            "thinking_text": "".join(thinking_parts),
        }

    # --- BackendClient seam (thin aliases only, no logic change) ---

    def get_loaded_model(self, model_id: str) -> str | None:
        """Loaded-model lookup for CLI parity (reads the /v1/models snapshot)."""
        return model_id if model_id in self._loaded_models else None

    async def generate(
        self, model_id: str, prompt: str, options: dict | None = None
    ) -> dict:
        """Generate a completion (delegates to chat_completion)."""
        opts = options or {}
        return await self.chat_completion(
            model=model_id,
            input_text=prompt,
            temperature=opts.get("temperature", 0.7),
            max_output_tokens=opts.get(
                "max_output_tokens", opts.get("max_tokens", 512)
            ),
            top_p=opts.get("top_p"),
            top_k=opts.get("top_k"),
            min_p=opts.get("min_p"),
            presence_penalty=opts.get("presence_penalty"),
            reasoning=opts.get("reasoning"),
            stop_sequences=opts.get("stop_sequences") or opts.get("stop"),
        )

    async def unload(self, model_id: str) -> bool:
        """Unload a model (delegates to the refusal: Unsloth owns the model)."""
        return await self.unload_model(model_id)
