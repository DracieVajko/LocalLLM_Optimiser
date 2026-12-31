"""AI Model Judge - evaluates optimization results and provides recommendations.



This is an optional second-opinion tool. The USER always decides first.

The judge provides analysis to help the user make informed decisions.

"""

import json
import re
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any

import httpx

from lm_optimizer.domain.models import ConfigurationResult, OptimizationRun
from lm_optimizer.services.judge_prompt import JudgeRequest, PromptBuilder, RunData
from lm_optimizer.services.quality import _extract_json_object

DEFAULT_LOCAL_BASE = "http://127.0.0.1:1234/v1"
#: A local model reads the whole prompt and may think first.
LOCAL_TIMEOUT_S = 300.0


class JudgeBackend(str, Enum):
    """Available judge backends."""

    LOCAL = "local"  # Use a local model via LM Studio/Ollama
    API = "api"  # Use external API (OpenRouter, etc.)
    HEURISTIC = "heuristic"  # Rule-based fallback (no AI)


@dataclass
class JudgeConfig:
    """Configuration for the model judge."""

    backend: JudgeBackend = JudgeBackend.HEURISTIC
    model: str | None = None  # Model to use for judging (local or API)
    api_key: str | None = None  # For API backend
    api_base: str | None = None  # For API backend
    temperature: float = 0.1
    max_tokens: int = 2048


@dataclass
class ModelComparison:
    """Comparison input for the judge."""

    run: OptimizationRun
    configs: list[ConfigurationResult]
    use_case: str  # e.g., "coding", "chat", "reasoning", "general"
    hardware_constraints: dict[str, Any]  # vram_gb, ram_gb, etc.
    priority: str  # "speed", "quality", "balanced", "context"
    #: The finished prompt, when the caller already built it from the request.
    prompt: str | None = None


@dataclass
class JudgeVerdict:
    """Judge's recommendation."""

    recommended_config_id: str
    reasoning: str
    confidence: float  # 0.0 - 1.0
    pros: list[str]
    cons: list[str]
    alternative_config_ids: list[str]
    warnings: list[str]
    # Added by service after evaluation
    metadata: dict[str, Any] | None = None
    # What the results page shows: {model_id, config_id, reasoning}
    overall_winner: dict[str, Any] | None = None
    per_model_winner: dict[str, Any] | list[dict[str, Any]] | None = None
    task_breakdown: dict[str, Any] | None = None
    avoid: list[dict[str, Any]] | None = None

    def to_dict(self) -> dict:
        """Convert to dict for JSON serialization."""
        d = asdict(self)
        return d


class ModelJudge(ABC):
    """Abstract base class for model judges."""

    @abstractmethod
    async def evaluate(self, comparison: ModelComparison) -> JudgeVerdict:
        """Evaluate configurations and return a verdict."""
        pass

    @abstractmethod
    async def close(self) -> dict[str, Any]:
        """Clean up resources."""
        pass


class HeuristicJudge(ModelJudge):
    """Rule-based judge - no AI required. Good fallback."""

    async def evaluate(self, comparison: ModelComparison) -> JudgeVerdict:
        configs = comparison.configs
        if not configs:
            return JudgeVerdict(
                recommended_config_id="",
                reasoning="No configurations to evaluate",
                confidence=0.0,
                pros=[],
                cons=[],
                alternative_config_ids=[],
                warnings=["No valid configurations found"],
            )

        # Handle both dict and object configs
        def get_attr(c, key, default=None) -> Any:
            if isinstance(c, dict):
                return c.get(key, default)
            return getattr(c, key, default)

        def get_quality(c) -> float:
            """Quality overall from either an object or the stored JSON.



            The judge service passes the persisted rows as JSON strings

            (`quality_json`), while tests may pass objects. Both must work -

            otherwise every heuristic verdict says "Quality: N/A".

            """
            qs = get_attr(c, "quality_score")
            if isinstance(qs, dict):
                return qs.get("overall", 0) or 0
            if qs is not None:
                return getattr(qs, "overall", 0) or 0
            raw = get_attr(c, "quality_json")
            if isinstance(raw, str) and raw:
                try:
                    parsed = json.loads(raw)
                    if isinstance(parsed, dict):
                        return parsed.get("overall", 0) or 0
                except Exception:
                    return 0
            elif isinstance(raw, dict):
                return raw.get("overall", 0) or 0
            return 0

        def get_speed(c) -> float:
            """Median generation tok/s from a method, a dict or metrics_json."""
            method = get_attr(c, "get_avg_generation_tok_s")
            if callable(method):
                try:
                    return float(method() or 0)
                except Exception:
                    return 0.0
            raw = get_attr(c, "metrics_json")
            tests = None
            if isinstance(raw, str) and raw:
                try:
                    tests = json.loads(raw)
                except Exception:
                    tests = None
            elif isinstance(raw, list):
                tests = raw
            if not isinstance(tests, list):
                return 0.0
            speeds = [
                float(t.get("generation_tok_s") or 0)
                for t in tests
                if isinstance(t, dict)
                and isinstance(t.get("generation_tok_s"), (int, float))
                and t.get("generation_tok_s")
            ]
            if not speeds:
                return 0.0
            speeds.sort()
            return speeds[len(speeds) // 2]

        # Filter passed configs
        passed = [c for c in configs if get_attr(c, "status") == "passed"]
        if not passed:
            return JudgeVerdict(
                recommended_config_id="",
                reasoning="No configurations passed quality threshold",
                confidence=0.0,
                pros=[],
                cons=[],
                alternative_config_ids=[],
                warnings=["All configurations failed quality checks"],
            )
        # Score based on priority
        if comparison.priority == "speed":
            best = max(passed, key=get_speed)
            reasoning = "Highest generation speed among passing configs"
        elif comparison.priority == "quality":
            best = max(passed, key=lambda c: get_quality(c))
            reasoning = "Highest quality score among passing configs"
        elif comparison.priority == "context":
            best = max(passed, key=lambda c: get_attr(c, "context_length", 0))
            reasoning = "Longest context among passing configs"
        else:  # balanced
            # Weighted score: speed * quality
            def balanced_score(c) -> float:
                speed = get_speed(c)
                qual = get_quality(c)
                return speed * qual

            best = max(passed, key=balanced_score)
            reasoning = "Best speed×quality balance among passing configs"
        # Check VRAM constraint
        vram_limit = comparison.hardware_constraints.get("vram_gb")
        warnings = []
        best_vram = get_attr(best, "peak_vram_gb")
        if vram_limit and best_vram and best_vram > vram_limit:
            warnings.append(f"Selected config uses {best_vram:.1f}GB VRAM, limit is {vram_limit}GB")
            # Find best within limit
            # An unmeasured configuration cannot be promised to fit.
            within_limit = [
                c
                for c in passed
                if get_attr(c, "peak_vram_gb") is not None
                and get_attr(c, "peak_vram_gb") <= vram_limit
            ]
            if within_limit:
                if comparison.priority == "speed":
                    best = max(within_limit, key=get_speed)
                elif comparison.priority == "quality":
                    best = max(within_limit, key=lambda c: get_quality(c))
                elif comparison.priority == "context":
                    best = max(within_limit, key=lambda c: get_attr(c, "context_length", 0) or 0)
                else:
                    best = max(within_limit, key=lambda c: get_speed(c) * get_quality(c))
                best_ctx = get_attr(best, "context_length", 0)
                warnings.append(f"Auto-selected alternative within VRAM limit: {best_ctx} ctx")
        alternatives = [
            str(get_attr(c, "id")) for c in passed if get_attr(c, "id") != get_attr(best, "id")
        ][:3]
        best_speed = get_speed(best)
        best_qual = get_quality(best)
        return JudgeVerdict(
            recommended_config_id=str(get_attr(best, "id", "")),
            reasoning=reasoning,
            confidence=0.85,
            pros=[
                f"Speed: {best_speed:.1f} tok/s" if best_speed else "Speed: N/A",
                f"Quality: {best_qual:.3f}" if best_qual else "Quality: N/A",
                f"Context: {get_attr(best, 'context_length', 'N/A')}",
                f"VRAM: {best_vram:.1f}GB" if best_vram else "VRAM: N/A",
            ],
            cons=warnings,
            alternative_config_ids=alternatives,
            warnings=warnings,
            overall_winner={
                "model_id": str(
                    get_attr(best, "model_id")
                    or comparison.hardware_constraints.get("model_id")
                    or ""
                ),
                "config_id": str(get_attr(best, "id", "")),
                "reasoning": reasoning,
            },
        )

    async def close(self) -> dict[str, Any]:
        pass


def _config_row(config: Any) -> dict[str, Any]:
    """One configuration as the row the prompt builder reads.

    The web service passes stored rows (dicts); the command line passes
    ``ConfigurationResult`` objects. Both describe the same thing.
    """
    if isinstance(config, dict):
        return dict(config)
    load = config.config
    quality = config.quality_score
    metrics = getattr(config, "metrics", None)
    status = config.status
    return {
        "id": str(config.id),
        "context_length": config.context_length,
        "config_json": json.dumps(
            {
                "context_length": config.context_length,
                "gpu_ratio": getattr(load, "gpu_ratio", None),
                "eval_batch_size": getattr(load, "eval_batch_size", None),
                "flash_attention": getattr(load, "flash_attention", None),
                "offload_kv_cache_to_gpu": getattr(load, "offload_kv_cache_to_gpu", None),
            }
        ),
        "metrics_json": json.dumps(
            [
                {
                    key: getattr(metric, key, None)
                    for key in (
                        "test_name", "category", "success", "generation_tok_s", "prompt_tok_s",
                        "estimated_ttft_ms", "prompt_text", "output_text", "thinking_text",
                    )
                }
                for metric in (metrics if isinstance(metrics, list) else [])
            ],
            default=str,
        ),
        "quality_json": json.dumps(
            {
                "overall": quality.overall if quality else 0,
                "checks_passed": quality.checks_passed if quality else 0,
                "checks_total": quality.checks_total if quality else 0,
                "by_test": getattr(quality, "by_test", None) or {},
            },
            default=str,
        ),
        "stability_score": config.stability_score,
        "peak_vram_gb": config.peak_vram_gb,
        "peak_ram_gb": config.peak_ram_gb,
        "score": getattr(config, "score", None)
        if isinstance(getattr(config, "score", None), (int, float))
        else None,
        "status": getattr(status, "value", status),
    }


def _texts(value: Any) -> list[str]:
    """A list of strings, whatever the model wrote."""
    if value is None or value == "":
        return []
    return [str(item) for item in value] if isinstance(value, list) else [str(value)]


def parse_json_object(content: str) -> dict[str, Any]:
    """The JSON object in an answer, also behind thinking or a code fence."""
    text = re.sub(r"<think>.*?</think>", "", content or "", flags=re.DOTALL | re.IGNORECASE).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = json.loads(_extract_json_object(text) or "")
    if not isinstance(parsed, dict):
        raise json.JSONDecodeError("the answer is not a JSON object", text, 0)
    return parsed


class ChatJudge(ModelJudge):
    """Shared part of the judges that ask a chat model."""

    backend_name = "local"

    def __init__(self, config: JudgeConfig, client: httpx.AsyncClient):
        self.config = config
        self.client = client

    def _build_prompt(self, comparison: ModelComparison) -> str:
        if comparison.prompt:
            return comparison.prompt
        model_id = comparison.hardware_constraints.get("model_id")
        if not model_id and comparison.run is not None:
            model_id = comparison.run.model.id
        rows = [_config_row(config) for config in comparison.configs]
        by_model: dict[str, list[dict]] = {}
        for row in rows:
            by_model.setdefault(str(row.get("model_id") or model_id or "unknown"), []).append(row)
        return PromptBuilder.build(
            [
                RunData(run_id=self.backend_name, model_id=name, quality_threshold=0.95, configs=group)
                for name, group in by_model.items()
            ],
            JudgeRequest(
                run_ids=[],
                use_case=comparison.use_case,
                priority=comparison.priority,
                backend=self.backend_name,
                judge_model=self.config.model or self.backend_name,
            ),
        )

    async def _ask(self, payload: dict[str, Any]) -> str:
        response = await self.client.post("/chat/completions", json=payload)
        if getattr(response, "status_code", None) == 400 and "response_format" in payload:
            # Not every server knows this option; the prompt asks for JSON too.
            payload.pop("response_format")
            response = await self.client.post("/chat/completions", json=payload)
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"] or ""

    def _verdict(self, data: dict[str, Any], comparison: ModelComparison) -> JudgeVerdict:
        """Read both the documented schema and the older flat one."""
        known = [str(_config_row(config)["id"]) for config in comparison.configs]

        def full_id(value: Any) -> str:
            # The prompt shows eight characters of each id.
            short = str(value or "").strip()
            matches = [item for item in known if short and item.startswith(short)]
            return matches[0] if len(matches) == 1 else short

        def winner(raw: Any) -> dict[str, Any] | None:
            if not isinstance(raw, dict):
                return None
            return {
                "model_id": str(raw.get("model_id") or ""),
                "config_id": full_id(raw.get("config_id")),
                "reasoning": str(raw.get("reasoning") or ""),
            }

        overall = winner(data.get("overall_winner"))
        recommended = full_id(data.get("recommended_config_id")) or (overall or {}).get("config_id", "")
        reasoning = str(data.get("reasoning") or (overall or {}).get("reasoning") or "")
        per_model = data.get("per_model_winner")
        if isinstance(per_model, list):
            per_model = [item for item in map(winner, per_model) if item]
        else:
            per_model = winner(per_model)
        breakdown = data.get("task_breakdown")
        avoid = data.get("avoid")
        warnings = _texts(data.get("warnings"))
        if recommended not in known:
            warnings.append("The judge named a configuration that is not in this run.")
        try:
            confidence = min(1.0, max(0.0, float(data.get("confidence", 0.5))))
        except (TypeError, ValueError):
            confidence = 0.5
        return JudgeVerdict(
            recommended_config_id=recommended,
            reasoning=reasoning,
            confidence=confidence,
            pros=_texts(data.get("pros")),
            cons=_texts(data.get("cons")),
            alternative_config_ids=[full_id(i) for i in _texts(data.get("alternative_config_ids"))],
            warnings=warnings,
            overall_winner=overall
            or {"model_id": "", "config_id": recommended, "reasoning": reasoning},
            per_model_winner=per_model,
            task_breakdown=breakdown if isinstance(breakdown, dict) else None,
            avoid=[i for i in avoid if isinstance(i, dict)] if isinstance(avoid, list) else None,
        )

    async def evaluate(self, comparison: ModelComparison) -> JudgeVerdict:
        payload: dict[str, Any] = {
            "model": self.config.model or self.backend_name,
            "messages": [
                {
                    "role": "system",
                    "content": "You are an expert LLM optimization analyst. Return ONLY valid JSON.",
                },
                {"role": "user", "content": self._build_prompt(comparison)},
            ],
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
            "response_format": {"type": "json_object"},
        }
        attempts = 2
        last_error: Exception | None = None
        for _ in range(attempts):
            try:
                return self._verdict(parse_json_object(await self._ask(payload)), comparison)
            except json.JSONDecodeError as exc:
                last_error = exc
                payload["messages"][0]["content"] += " Return ONLY valid JSON, no extra text."
            except httpx.HTTPStatusError as exc:
                raise RuntimeError(self._status_message(exc.response.status_code)) from exc
            except httpx.TimeoutException as exc:
                raise RuntimeError("The judge model did not answer in time.") from exc
            except httpx.TransportError as exc:
                raise RuntimeError(self._unreachable_message()) from exc
            except (KeyError, IndexError, TypeError) as exc:
                raise RuntimeError("The judge server sent an unexpected answer.") from exc
        raise RuntimeError(
            f"Failed to get valid JSON from the {self.backend_name} judge "
            f"after {attempts} attempts: {last_error}"
        )

    def _status_message(self, status: int) -> str:
        return f"The judge server answered HTTP {status}."

    def _unreachable_message(self) -> str:
        return "Cannot connect to the judge server."

    async def close(self) -> None:
        await self.client.aclose()


class LocalJudge(ChatJudge):
    """Judge using a local model via LM Studio."""

    backend_name = "local"

    def __init__(self, config: JudgeConfig):
        self.base_url = (config.api_base or DEFAULT_LOCAL_BASE).rstrip("/")
        super().__init__(
            config, httpx.AsyncClient(base_url=self.base_url, timeout=LOCAL_TIMEOUT_S)
        )

    def _status_message(self, status: int) -> str:
        if status in (400, 404):
            return (
                f"Model '{self.config.model}' is not ready in LM Studio (HTTP {status}). "
                "Load the model in LM Studio first, or use a different backend."
            )
        return super()._status_message(status)

    def _unreachable_message(self) -> str:
        return (
            f"Cannot connect to LM Studio at {self.base_url}. "
            "Ensure LM Studio is running and the API server is enabled."
        )


class APIJudge(ChatJudge):
    """Judge using an external API (OpenRouter-compatible)."""

    backend_name = "api"

    def __init__(self, config: JudgeConfig):
        headers = {"Authorization": f"Bearer {config.api_key}"} if config.api_key else {}
        super().__init__(
            config,
            httpx.AsyncClient(
                base_url=config.api_base or "https://openrouter.ai/api/v1",
                timeout=60.0,
                headers=headers,
            ),
        )

    async def evaluate(self, comparison: ModelComparison) -> JudgeVerdict:
        if not self.config.api_key:
            raise ValueError("API key required for API backend")
        return await super().evaluate(comparison)

    def _status_message(self, status: int) -> str:
        if status == 401:
            return "The judge server refused the API key."
        return super()._status_message(status)


def create_judge(config: JudgeConfig) -> ModelJudge:
    """Factory function to create a judge based on config."""
    if config.backend == JudgeBackend.HEURISTIC:
        return HeuristicJudge()
    if config.backend == JudgeBackend.LOCAL:
        return LocalJudge(config)
    if config.backend == JudgeBackend.API:
        return APIJudge(config)
    return HeuristicJudge()
