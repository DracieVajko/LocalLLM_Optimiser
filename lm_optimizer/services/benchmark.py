"""Benchmark service with deterministic test suite."""

import asyncio
import statistics
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

# Single source of truth for benchmark suite - import from benchmark/suite.py
from lm_optimizer.benchmark.suite import BENCHMARK_SUITE as _BENCHMARK_SUITE
from lm_optimizer.config import config
from lm_optimizer.domain.models import (
    BenchmarkCase,
    BenchmarkMetrics,
    ConfigurationResult,
    LoadConfiguration,
)
from lm_optimizer.logging_config import get_logger
from lm_optimizer.services.host.lm_studio import LMStudioClient
from lm_optimizer.services.best_effort import log_best_effort

logger = get_logger(__name__)

# Re-export for backward compat - authoritative definition is in benchmark/suite.py
BENCHMARK_SUITE = _BENCHMARK_SUITE

# Categories whose answer quality is judged (speed probes are excluded).
QUALITY_CASE_CATEGORIES = frozenset({"instruction", "reasoning", "context", "coding", "format", "recall"})


class PhaseTimer:
    """Context manager that times a named phase and records it."""

    def __init__(self, name: str, timings: dict):
        self.name = name
        self.timings = timings
        self._start = 0.0

    def __enter__(self):
        self._start = time.perf_counter()
        return self

    def __exit__(self, *exc):
        elapsed_ms = (time.perf_counter() - self._start) * 1000
        self.timings[self.name] = self.timings.get(self.name, 0.0) + elapsed_ms
        return False




def _looks_incomplete(text: str) -> bool:
    """True when an answer ends mid-thought (no closing punctuation).

    Reasoning-first models asked to answer with thinking off often stop
    mid-sentence or emit a shallow partial answer. Those answers score below
    the quality gate even though the model can answer correctly with thinking.
    """
    from lm_optimizer.services.quality import _ends_properly

    stripped = (text or "").strip()
    if not stripped:
        return True
    return not _ends_properly(stripped)


# Benchmark style presets: category -> temperature override.
# precise: code/math need determinism; creative: summarization benefits from
# variance; balanced: suite defaults. Recorded in ConfigurationResult.generation.
STYLE_TEMPERATURE_OVERRIDES: dict[str, dict[str, float]] = {
    "precise": {"coding": 0.1, "reasoning": 0.1},
    "creative": {"context": 0.9},
    "balanced": {},
}

VALID_STYLES = ("precise", "balanced", "creative")


def _sample_mem() -> dict:
    """One VRAM/RAM snapshot; {} when unavailable (never fabricated)."""
    try:
        from lm_optimizer.services.host.hostguard import gpu_free_mb, mem_free_gb

        out: dict = {}
        try:
            gpus = gpu_free_mb() or []
            primary = next((g for g in gpus if isinstance(g, dict) and "free_mb" in g), None)
            if primary:
                out["vram_free_mb"] = float(primary["free_mb"])
                out["vram_total_mb"] = float(primary["total_mb"])
        except Exception as exc:
            log_best_effort("best-effort operation failed", exc)
        try:
            mem = mem_free_gb() or {}
            if "ram_free_gb" in mem:
                out["ram_free_gb"] = float(mem["ram_free_gb"])
                out["ram_total_gb"] = float(mem["total_ram_gb"])
        except Exception as exc:
            log_best_effort("best-effort operation failed", exc)
        return out
    except Exception:
        return {}


def _collect_thermal() -> dict:
    """Thermal/power snapshot after a generation (spec §11.4).

    Missing values stay None (never fabricated). A GPU above 85 C is flagged
    as thermally contaminated so a winner cannot silently be a throttled
    measurement.
    """
    try:
        from lm_optimizer.services.host.metrics_providers import collect_metrics

        metrics = collect_metrics()
    except Exception:
        return {}
    gpu = metrics.gpus[0] if metrics.gpus else None
    temp = getattr(gpu, "temperature_c", None)
    flag = "throttled" if isinstance(temp, (int, float)) and temp >= 85.0 else ""
    return {
        "gpu_temp_c": temp,
        "gpu_util_pct": getattr(gpu, "utilization_pct", None),
        "gpu_power_w": getattr(gpu, "power_w", None),
        "on_ac": metrics.power.on_ac,
        "thermal_flag": flag,
    }


def _extract_mtp_metrics(stats: dict | None) -> dict:
    """MTP / speculative-decoding metrics from the server's chat stats.

    LM Studio's native /api/v1/chat `stats` object may expose draft token
    counters when speculative decoding or MTP is active. Field spelling
    differs between runtime versions, so every accepted alias is probed and
    the FIRST match wins. Missing fields stay at their honest defaults
    (0 proposed / 0 accepted / 0.0 acceptance) - never fabricated.

    A non-empty result means the server really reported the counters; an
    empty dict means "not exposed" and the caller keeps the neutral values.
    """
    if not isinstance(stats, dict):
        return {}

    def _int(*keys: str) -> int:
        for key in keys:
            value = stats.get(key)
            if isinstance(value, (int, float)):
                return int(value)
        return 0

    def _float(*keys: str) -> float:
        for key in keys:
            value = stats.get(key)
            if isinstance(value, (int, float)):
                return float(value)
        return 0.0

    proposed = _int(
        "draft_tokens_proposed",
        "draft_tokens",
        "predicted_draft_tokens",
        "speculative_draft_tokens",
        "n_draft",
    )
    accepted = _int(
        "draft_tokens_accepted",
        "accepted_draft_tokens",
        "draft_tokens_accepted_count",
        "n_accepted",
    )
    acceptance = _float(
        "draft_acceptance_rate",
        "acceptance_rate",
        "draft_tokens_accepted_ratio",
    )
    if acceptance <= 0.0 and proposed > 0 and accepted > 0:
        acceptance = accepted / proposed

    if proposed <= 0 and accepted <= 0 and acceptance <= 0.0:
        # Server exposed no draft counters at all: leave the neutral values.
        return {}

    return {
        "draft_tokens_proposed": proposed,
        "draft_tokens_accepted": accepted,
        "acceptance_rate": round(acceptance, 4),
    }


def _process_ram_gb() -> float | None:
    """Sum the working set (RSS) of LM Studio / llama-server processes.

    Returns None when psutil is unavailable or no matching process is found,
    so a missing measurement stays missing instead of being fabricated.
    """
    try:
        import psutil
    except Exception:
        return None
    names = ("lm studio", "lm-studio", "lmstudio", "llama-server", "llama_server")
    total_bytes = 0
    found = False
    try:
        for proc in psutil.process_iter(["name", "memory_info"]):
            info = proc.info or {}
            name = str(info.get("name") or "").lower()
            if not any(n in name for n in names):
                continue
            mi = info.get("memory_info")
            if mi is None:
                try:
                    mi = proc.memory_info()
                except Exception:
                    mi = None
            if mi is None:
                continue
            rss = getattr(mi, "rss", None)
            if rss is None:
                continue
            total_bytes += int(rss)
            found = True
    except Exception:
        return None
    if not found or total_bytes <= 0:
        return None
    return round(total_bytes / (1024 ** 3), 2)


def _peak_usage(before: dict | None, after: dict | None) -> tuple[float | None, float | None]:
    """Peak GB used = total - min(free) over snapshots; None if unmeasurable.

    When the free-memory delta cannot be computed, RAM falls back to the
    working set of the LM Studio / llama-server processes (psutil). A missing
    measurement stays ``None`` instead of being fabricated.
    """
    peak_vram = peak_ram = None
    try:
        frees = [
            float(s.get("vram_free_mb"))
            for s in (before, after)
            if isinstance(s, dict) and s.get("vram_free_mb") is not None
        ]
        totals = [
            float(s.get("vram_total_mb"))
            for s in (before, after)
            if isinstance(s, dict) and s.get("vram_total_mb")
        ]
        if frees and totals:
            peak_vram = round((totals[0] - min(frees)) / 1024, 2)
    except (TypeError, ValueError):
        pass
    try:
        frees = [
            float(s.get("ram_free_gb"))
            for s in (before, after)
            if isinstance(s, dict) and s.get("ram_free_gb") is not None
        ]
        totals = [
            float(s.get("ram_total_gb"))
            for s in (before, after)
            if isinstance(s, dict) and s.get("ram_total_gb")
        ]
        if frees and totals:
            peak_ram = round(totals[0] - min(frees), 2)
    except (TypeError, ValueError):
        pass
    # Cross-check against the LM Studio / llama-server working set only when
    # the free-memory delta is unavailable (keeps the measurement
    # deterministic for a known snapshot and still fills a real gap).
    if before or after:
        if peak_ram is None:
            peak_ram = _process_ram_gb()
    return peak_vram, peak_ram


def _load_verification(load_config, applied: dict | None, client) -> dict:
    """REQUESTED vs APPLIED verification, never claiming the request applied.

    Unsloth owns loading, so its benchmark record additionally carries the
    honest note that the requested load config was not applied; other
    backends keep the plain ``verify_applied`` result.
    """
    from lm_optimizer.services import control_adapter as _ca

    verification = _ca.verify_applied(load_config.to_api_params(), applied)
    if getattr(client, "backend_name", "") == "unsloth":
        from lm_optimizer.services.host.unsloth import UNSLOTH_LOAD_NOTE

        verification["note"] = UNSLOTH_LOAD_NOTE
    return verification


@dataclass
class BenchmarkConfig:
    """Benchmark configuration."""

    repetitions: int = 3
    warmup_repetitions: int = 1
    timeout_seconds: float = 300.0
    load_timeout_seconds: float = 60.0
    generation_timeout_seconds: float = 120.0
    # Cost control for slow models: scales every case's max_tokens
    # (0.25-4.0). Below 1.0 risks truncation-failed quality gates; above 1.0
    # gives verbose models room to finish (proportionally slower).
    max_tokens_scale: float = 1.0


class BenchmarkService:
    """Runs benchmarks against LM Studio.

    Error contract: a failed case is recorded as ``BenchmarkMetrics`` with
    ``success=False`` and an ``error`` string; the service does not raise for
    per-case failures. Transport/load failures propagate as ``LMStudioError``
    so the optimizer can decide whether to retry the candidate.
    """

    def __init__(
        self,
        client: LMStudioClient,
        benchmark_config: BenchmarkConfig | None = None,
        style: str = "balanced",
        reasoning: str | None = "off",
        gpu_via_cli: bool = False,
        include_categories: set[str] | None = None,
        test_only: bool = False,
        speed_only: bool = False,
        quality_only: bool = False,
        speed_context: int | None = None,
        mtp_test: bool = False,
        reasoning_sweep: bool = False,
        quality_lab: bool = False,
        test_names: list[str] | None = None,
        flash_attention: bool = True,
        offload_kv_cache_to_gpu: bool = True,
        min_tps: float = 1.0,
        quality_reasoning_fallback: bool = True,
        security_probe: bool = False,
    ):
        self.client = client
        self.config = benchmark_config or BenchmarkConfig(
            repetitions=config.optimization.benchmark_runs,
            warmup_repetitions=config.optimization.warmup_runs,
        )
        if style not in VALID_STYLES:
            raise ValueError(f"Unknown style {style!r}, expected one of {VALID_STYLES}")
        self.style = style
        # GPU offload the REST API cannot express goes through `lms load
        # --gpu` when enabled (and available); otherwise REST with the ratio
        # recorded-but-not-applied (never silently claimed as applied).
        self.gpu_via_cli = gpu_via_cli
        self.include_categories = include_categories
        self.test_only = test_only
        self.speed_only = speed_only
        self.quality_only = quality_only
        self.speed_context = speed_context
        self.mtp_test = mtp_test
        self.reasoning_sweep = reasoning_sweep
        self.quality_lab = quality_lab
        self.flash_attention = flash_attention
        self.offload_kv_cache_to_gpu = offload_kv_cache_to_gpu
        self.min_tps = min_tps
        # --test / --test-only: exact case names to run.
        self.test_names = [str(n) for n in (test_names or []) if str(n).strip()]
        # Set (model id) only when the trailing ensure_unloaded of an attempt
        # could NOT verify the model left the host. The optimizer reads this
        # between candidates and refuses to load another memory-heavy config.
        # None means the last attempt verified an empty state.
        self.last_unverified_unload: str | None = None
        # Benchmarks score the ANSWER, not the thinking trace (R32). The native
        # chat endpoint exposes reasoning off/low/medium/high/on; default off
        # keeps outputs deterministic and scorable.
        self.reasoning = reasoning
        # Quality gate protection: when reasoning is off and the answer comes
        # back cut off mid-thought, retry that case once with thinking enabled
        # so a reasoning-first model is not scored on a truncated answer.
        self.quality_reasoning_fallback = quality_reasoning_fallback
        # Behavioral security guard (canary prompts): opt-in so unit tests and
        # library callers are unchanged; the CLI benchmark/optimize enables it.
        self.security_probe = security_probe
        self._security_probe_done = False
        self.security_report: dict | None = None
        # MTP / KV cache settings
        self.flash_attention = flash_attention
        self.offload_kv_cache_to_gpu = offload_kv_cache_to_gpu

    async def _channel_load(
        self, model_id: str, cfg: LoadConfiguration
    ) -> tuple[bool, str | None, object | None, str, dict | None, str]:
        """Load via the authoritative channel.

        Returns (ok, identifier_or_error, loaded_config, channel, applied,
        load_error). CLI is used only for gpu_ratio REST cannot express and
        only when enabled + available; CLI failure falls back to REST.

        A pre-load unload guarantees that a slow unload under host load can
        never leave the previous instance alive and make this load a SECOND
        instance of the same model (observed live 2026-10-22: two copies of
        one LLM in LM Studio).
        """
        from lm_optimizer.services import control_adapter as _ca

        owns_loading = getattr(self.client, "owns_model_loading", False) is True
        if not owns_loading:
            try:
                if not await self.client.ensure_unloaded(model_id):
                    self.last_unverified_unload = model_id
                    return (
                        False,
                        None,
                        None,
                        "precheck",
                        None,
                        "model is still loaded after an unload attempt; refusing to "
                        "stack a second instance",
                    )
                self.last_unverified_unload = None
            except Exception as e:  # noqa: BLE001 - a failed precheck must not crash the run
                logger.warning("Pre-load unload check failed", model=model_id, error=str(e)[:160])
        else:
            # The backend owns loading (Unsloth): the resident model is reused
            # and must never be unloaded, so there is no double-load risk.
            self.last_unverified_unload = None

        if (
            self.gpu_via_cli
            and getattr(cfg, "gpu_ratio", None) is not None
            and _ca.lms_cli.lms_available()
        ):
            result, channel, applied = await _ca.load_with_channel(
                self.client, model_id, cfg, gpu_via_cli=True
            )
            if getattr(result, "success", False):
                return True, getattr(result, "identifier", None), None, channel, applied, ""
            err = getattr(result, "error", "") or "CLI load failed"
            return False, None, None, channel, applied, f"Model load failed: {err}"
        res = await self.client.load_model(model_id, cfg)
        if not res.success:
            return False, None, None, "REST", None, f"Model load failed: {res.error}"
        applied = None
        if getattr(res, "loaded_config", None) is not None:
            try:
                applied = res.loaded_config.to_dict()
            except Exception:
                applied = None
        return (
            True,
            getattr(res, "identifier", None),
            getattr(res, "loaded_config", None),
            "REST",
            applied,
            "",
        )

    async def _served_context(self) -> int | None:
        """Context the backend actually serves, when it owns loading.

        Unsloth loads the model itself, so a requested context is never
        applied by us and ``/v1/props`` is the only honest source. Other
        backends return None (their load echo already covers this).
        """
        if getattr(self.client, "owns_model_loading", False) is not True:
            return None
        get_ctx = getattr(self.client, "get_context_length", None)
        if not callable(get_ctx):
            return None
        try:
            served = await get_ctx()
        except Exception as exc:  # noqa: BLE001 - informational, never fatal
            logger.warning("Served context probe failed", error=str(exc)[:160])
            return None
        return int(served) if served else None

    @staticmethod
    def _effective_context(requested: int, served: int | None) -> int:
        """Context cases may use: the served one when it is smaller."""
        if served is not None and served < requested:
            logger.warning(
                "Requested context exceeds the served context; clamping cases",
                requested=requested,
                served=served,
            )
            return served
        return requested

    async def smoke_test(
        self,
        model_id: str,
        load_config: LoadConfiguration | None = None,
        prompt: str = "Say hi in 5 words.",
        max_tokens: int = 30,
    ) -> tuple[bool, float, str]:
        """Quick load + single-chat gate. Returns (ok, tok_s, error). Always unloads."""
        cfg = load_config or LoadConfiguration(
            context_length=2048, flash_attention=True, offload_kv_cache_to_gpu=True
        )
        try:
            ok, _ident, _loaded, _channel, _applied, err = await self._channel_load(model_id, cfg)
            if not ok:
                return False, 0.0, err
            out = await self.client.chat_completion(
                model=model_id,
                input_text=prompt,
                temperature=0.3,
                max_output_tokens=max_tokens,
                reasoning=self.reasoning,
            )
            stats = out.get("_stats", {}) or {}
            return True, stats.get("tokens_per_second", 0) or 0.0, ""
        except Exception as e:
            return False, 0.0, f"{type(e).__name__}: {e}"
        finally:
            if getattr(self.client, "owns_model_loading", False) is True:
                # The backend owns the model: leaving it loaded is expected.
                self.last_unverified_unload = None
            else:
                try:
                    if await self.client.ensure_unloaded(model_id):
                        self.last_unverified_unload = None
                    else:
                        self.last_unverified_unload = model_id
                        logger.warning("Smoke left model loaded", model=model_id)
                except Exception as e:
                    self.last_unverified_unload = model_id
                    logger.warning(
                        "Smoke unload verification failed", model=model_id, error=str(e)[:160]
                    )

    async def measure_throughput(
        self,
        model_id: str,
        load_config: LoadConfiguration,
        parallelism: int,
        prompt: str = "Summarize: concurrency probe.",
        max_tokens: int = 32,
        temperature: float = 0.3,
        reasoning: str | None = None,
    ) -> dict[str, object]:
        """Execute N concurrent requests and MEASURE aggregate throughput.

        Returns the recorded block (parallelism, total tokens, wall-clock
        elapsed, aggregate tok/s = total/wall, per-request tok/s, failures,
        queue/wait). Always unloads. One shared load serves all N requests.
        """
        import time as _time

        from lm_optimizer.services.workload import _RequestOutcome, summarize_throughput

        active_reasoning = self.reasoning if reasoning is None else reasoning
        parallel = max(1, parallelism)
        try:
            ok, _ident, _loaded, channel, _applied, load_err = await self._channel_load(
                model_id, load_config
            )
            if not ok:
                failed = summarize_throughput(
                    parallel,
                    [
                        _RequestOutcome(
                            tokens=0, elapsed_s=0.0, ok=False, error=f"load failed: {load_err}"
                        )
                        for _ in range(parallel)
                    ],
                    wall_s=0.0,
                )
                out = failed.to_dict()
                out["load_channel"] = channel
                return out

            async def _one() -> _RequestOutcome:
                start = _time.perf_counter()
                try:
                    response = await self.client.chat_completion(
                        model=model_id,
                        input_text=prompt,
                        temperature=temperature,
                        max_output_tokens=max_tokens,
                        reasoning=active_reasoning,
                    )
                    usage, _text, _stats = self._extract_response(response)
                    elapsed = _time.perf_counter() - start
                    tokens = int(usage.get("completion_tokens", 0))
                    if not _text.strip() or tokens <= 0:
                        return _RequestOutcome(
                            tokens=0, elapsed_s=elapsed, ok=False, error="Empty output"
                        )
                    return _RequestOutcome(tokens=tokens, elapsed_s=elapsed, ok=True)
                except Exception as e:
                    elapsed = _time.perf_counter() - start
                    return _RequestOutcome(
                        tokens=0,
                        elapsed_s=elapsed,
                        ok=False,
                        error=f"{type(e).__name__}: {e}"[:160],
                    )

            wall_start = _time.perf_counter()
            outcomes = list(await asyncio.gather(*(_one() for _ in range(parallel))))
            wall_s = _time.perf_counter() - wall_start
            out = summarize_throughput(parallel, outcomes, wall_s).to_dict()
            out["load_channel"] = channel
            return out
        finally:
            if getattr(self.client, "owns_model_loading", False) is True:
                # The backend owns the model: leaving it loaded is expected.
                self.last_unverified_unload = None
            else:
                try:
                    if await self.client.ensure_unloaded(model_id):
                        self.last_unverified_unload = None
                    else:
                        self.last_unverified_unload = model_id
                        logger.warning("Throughput probe left model loaded", model=model_id)
                except Exception as e:
                    self.last_unverified_unload = model_id
                    logger.warning(
                        "Throughput unload verification failed",
                        model=model_id, error=str(e)[:160],
                    )

    def create_cases_for_context(
        self, 
        context_length: int, 
        style: str | None = None,
    ) -> list[BenchmarkCase]:
        """Create benchmark cases adapted for the given context length and style."""
        from lm_optimizer.benchmark.suite import create_benchmark_cases

        active_style = style or self.style
        overrides = STYLE_TEMPERATURE_OVERRIDES.get(active_style, {})
        try:
            scale = float(getattr(self.config, "max_tokens_scale", 1.0) or 1.0)
        except (TypeError, ValueError):
            scale = 1.0
        scale = min(4.0, max(0.25, scale))
        
        # Determine context length for speed_only mode
        effective_context = self.speed_context if self.speed_only and self.speed_context else context_length
        
        cases = create_benchmark_cases(
            effective_context, 
            include_categories=self.include_categories,
            reasoning_sweep=self.reasoning_sweep
        )

        # --test / --test-only: restrict the suite to the named tests. Names
        # are the exact case names (short_instruction, medium_reasoning,
        # long_context, coding_task, structured_output). Unknown names are
        # kept out with a warning so a typo cannot silently run everything.
        names = getattr(self, "test_names", None)
        if names:
            wanted = [str(n).strip().lower() for n in names if str(n).strip()]
            selected = [c for c in cases if c.name.lower() in wanted]
            missing = sorted(set(wanted) - {c.name.lower() for c in selected})
            if missing:
                logger.warning("Unknown --test name(s) ignored", missing=missing)
            if not selected:
                # Never silently fall back to the full suite.
                raise ValueError(
                    f"None of the requested tests exist: {missing or names}"
                )
            cases = selected

        return [
            BenchmarkCase(
                name=c.name,
                category=c.category,
                prompt=c.prompt,
                max_tokens=max(32, int(c.max_tokens * scale)),
                temperature=overrides.get(c.category, c.temperature),
                stop_sequences=c.stop_sequences,
            )
            for c in cases
        ]

    async def run_benchmark(
        self,
        model_id: str,
        load_config: LoadConfiguration,
        context_length: int,
        style: str | None = None,
        reasoning: str | None = None,
        keep_loaded: bool = False,
        assume_loaded: bool = False,
    ) -> ConfigurationResult:
        """Run full benchmark suite for a configuration."""
        # Unsloth owns loading: size cases from the context it serves, not the
        # requested --context (which was never applied).
        served = await self._served_context()
        effective_context = self._effective_context(context_length, served)
        cases = self.create_cases_for_context(effective_context, style=style or self.style)
        return await self.run_cases(
            model_id,
            load_config,
            context_length,
            cases,
            style=style,
            reasoning=reasoning,
            keep_loaded=keep_loaded,
            assume_loaded=assume_loaded,
        )

    async def _already_loaded_matches(
        self, model_id: str, load_config: LoadConfiguration
    ) -> bool:
        """True when the server already has this exact config loaded.

        Compares only the keys we would send; server-side defaults for other
        keys are irrelevant. Used by final validation to avoid re-loading the
        same winner between repetitions (loads dominate slow models).
        """
        try:
            instances = await self.client.get_loaded_instances()
        except Exception:
            return False
        requested = load_config.to_api_params()
        for inst in instances:
            if inst.get("model") != model_id:
                continue
            echo = inst.get("config") or {}
            if all(echo.get(k) == v for k, v in requested.items()):
                return True
        return False

    async def run_cases(
        self,
        model_id: str,
        load_config: LoadConfiguration,
        context_length: int,
        cases: list[BenchmarkCase] | None = None,
        repetitions: int | None = None,
        warmup_repetitions: int | None = None,
        style: str | None = None,
        reasoning: str | None = None,
        keep_loaded: bool = False,
        assume_loaded: bool = False,
    ) -> ConfigurationResult:
        """Run an explicit case list (full suite or a recovery subset).

        Same load → verify → preheat → measured → unload skeleton as the
        former run_benchmark body; only the case list varies. `warmup=0`
        disables preheat chats (measured runs still execute).

        `assume_loaded` skips the load when the server already reports the same
        config; `keep_loaded` skips the trailing unload (caller must unload).
        Both default off, so legacy behaviour is unchanged.
        """
        from uuid import uuid4

        active_style = style or self.style
        active_reasoning = self.reasoning if reasoning is None else reasoning
        reps = self.config.repetitions if repetitions is None else repetitions
        warmups = (
            self.config.warmup_repetitions if warmup_repetitions is None else warmup_repetitions
        )
        config_id = uuid4()
        result = ConfigurationResult(
            id=config_id,
            config=load_config,
            context_length=context_length,
            status="running",
        )

        logger.info("Starting benchmark", config_id=str(config_id), model=model_id)

        load_time_ms = 0.0
        loaded_ok = False
        try:
            # Load model inside try: any failure from here on still unloads.
            if assume_loaded and await self._already_loaded_matches(model_id, load_config):
                # Warm path: the exact config is already loaded, so skip the
                # load (and the pre-load unload) and reuse the server state.
                ok, loaded_cfg, channel, applied, load_err = (
                    True,
                    load_config,
                    "warm",
                    load_config.to_api_params(),
                    None,
                )
            else:
                load_start = time.perf_counter()
                ok, _ident, loaded_cfg, channel, applied, load_err = await self._channel_load(
                    model_id, load_config
                )
                load_time_ms = (time.perf_counter() - load_start) * 1000

            if not ok:
                result.status = "failed"
                result.error = load_err
                result.tested_at = datetime.now()
                return result
            loaded_ok = True

            # Use actual loaded config
            actual_config = loaded_cfg or load_config

            # What the backend actually serves (Unsloth owns loading). Cases
            # are clamped to it so a request we never applied cannot overflow
            # the real context window.
            served_context = await self._served_context()
            effective_context = self._effective_context(context_length, served_context)

            active_cases = (
                cases
                if cases is not None
                else self.create_cases_for_context(effective_context, style=active_style)
            )
            generation = {
                "style": active_style,
                "phase_timings_ms": {},
                "temperature_overrides": STYLE_TEMPERATURE_OVERRIDES.get(active_style, {}),
                "reasoning": active_reasoning,
                "load_channel": channel,
                # REQUESTED vs APPLIED (§13): never report requested as verified.
                "load_verification": _load_verification(
                    load_config, applied, self.client
                ),
                "requested_context_length": context_length,
                "served_context_length": served_context,
                "context_clamped": (
                    served_context is not None and served_context < context_length
                ),
                "max_tokens_scale": getattr(self.config, "max_tokens_scale", 1.0),
                "mem_before": _sample_mem(),
            }
            generation["phase_timings_ms"]["load"] = load_time_ms
            all_metrics: list[BenchmarkMetrics] = []

            # PREHEAT phase (LOAD done above; VERIFY+PREHEAT identical across
            # candidates, timed separately, never contaminates load_time_ms).
            from lm_optimizer.services.preheat import PreheatConfig, run_preheat_phase

            if warmups and warmups > 0:
                preheat = await run_preheat_phase(
                    self.client,
                    model_id,
                    PreheatConfig(repetitions=warmups),
                    reasoning=active_reasoning,
                )
            else:
                preheat = await run_preheat_phase(
                    self.client,
                    model_id,
                    PreheatConfig(enabled=False),
                    reasoning=active_reasoning,
                )
            generation["preheat"] = preheat.to_dict()
            if not preheat.ok and preheat.error == "cancelled during preheat":
                result.status = "failed"
                result.error = "cancelled during preheat"
                result.tested_at = datetime.now()
                return result
            logger.debug("Preheat complete", **preheat.to_dict())

            # Burn-in: one throwaway run to warm page cache and CUDA context.
            # Metrics are discarded; duration recorded as burn_in_ms.
            burn_in_ms = 0.0
            try:
                burn_start = time.perf_counter()
                if active_cases:
                    await self._run_single_case(model_id, active_cases[0], active_reasoning)
                burn_in_ms = (time.perf_counter() - burn_start) * 1000
            except Exception as exc:
                log_best_effort("burn-in benchmark", exc)
            generation["burn_in_ms"] = burn_in_ms

            # Behavioral security guard: run canary probes once per service on
            # the loaded model, before anything is scored. A CRITICAL status
            # (suspicious text repeating across unrelated prompts) blocks the
            # benchmark from producing a "winner" for a poisoned model.
            if self.security_probe:
                if not self._security_probe_done:
                    self._security_probe_done = True
                    from lm_optimizer.services.model_security import run_canary_probes

                    try:
                        self.security_report = await run_canary_probes(
                            self.client, model_id
                        )
                    except Exception as exc:  # noqa: BLE001 - guard must not crash the run
                        self.security_report = {
                            "status": "SKIPPED",
                            "alerts": [],
                            "error": f"{type(exc).__name__}: {str(exc)[:160]}",
                        }
                if self.security_report is not None:
                    generation["security_canary"] = self.security_report
                    if self.security_report.get("status") == "CRITICAL":
                        result.status = "failed"
                        result.error = (
                            "security canary CRITICAL: suspicious text repeated across "
                            "unrelated prompts - model blocked from testing"
                        )
                        result.generation = generation
                        result.tested_at = datetime.now()
                        logger.warning(
                            "Security canary blocked benchmark",
                            model=model_id,
                            status="CRITICAL",
                            alerts=len(self.security_report.get("alerts") or []),
                        )
                        return result

            # Measured runs are always fresh: a cached speed would not be a
            # measurement of this model/config/host combination.
            for run_idx in range(reps):
                logger.debug("Measured run", run=run_idx + 1)
                for case in active_cases:
                    all_metrics.append(
                        await self._run_single_case(model_id, case, active_reasoning)
                    )

            # Peak memory from before/after snapshots (real measurement;
            # None when the host cannot report it — never estimated).
            mem_after = _sample_mem()
            # Record phase timings
            generation["phase_timings_ms"]["total"] = sum(generation["phase_timings_ms"].values())
            # Run recall probe if context is large enough
            try:
                from lm_optimizer.services.recall_probe import run_recall_probe, RecallProbeSpec
                if effective_context >= 4096:
                    spec = RecallProbeSpec(target_tokens=min(int(0.5 * effective_context), 8192))
                    recall_result = await run_recall_probe(self.client, model_id, effective_context, spec)
                    generation["recall"] = {
                        "target_tokens": recall_result.target_tokens,
                        "prompt_tokens": recall_result.prompt_tokens,
                        "status": recall_result.status,
                        "truncated": recall_result.truncated,
                        "answer_raw": recall_result.answer_raw,
                        "estimated_cost_s": recall_result.estimated_cost_s,
                        "actual_cost_s": recall_result.actual_cost_s,
                    }
            except Exception as exc:
                logger.debug("Recall probe skipped", error=str(exc)[:120])

            # Aggregate metrics
            result = self._aggregate_results(
                config_id=config_id,
                model_id=model_id,
                load_config=load_config,
                actual_config=actual_config,
                context_length=context_length,
                metrics=all_metrics,
                load_time_ms=load_time_ms,
                generation=generation,
            )
            peak_vram, peak_ram = _peak_usage(generation.get("mem_before"), mem_after)
            result.peak_vram_gb = peak_vram
            result.peak_ram_gb = peak_ram
            if not result.duration_ms:
                result.duration_ms = generation["phase_timings_ms"].get("total", 0.0)

        except Exception as e:
            logger.error("Benchmark failed", error=str(e))
            result.status = "failed"
            result.error = str(e)
        finally:
            owns_loading = getattr(self.client, "owns_model_loading", False) is True
            keep_between = loaded_ok and not config.safety.auto_unload_between_tests
            if (keep_loaded and loaded_ok) or owns_loading or keep_between:
                # The user turned off unloading between tests (the next load
                # still replaces the model, so results stay comparable), or
                # the caller keeps the winner loaded for warm validation, or the
                # backend owns loading (Unsloth): the resident model is
                # intentional, never unloaded, and never "dirty".
                self.last_unverified_unload = None
            else:
                # Always unload and verify server state; an unverified leftover
                # flags the host dirty (the optimizer stops before its next load).
                try:
                    if await self.client.ensure_unloaded(model_id):
                        self.last_unverified_unload = None
                    else:
                        self.last_unverified_unload = model_id
                        logger.warning("Model may still be loaded", model=model_id)
                except Exception as e:
                    self.last_unverified_unload = model_id
                    logger.warning(
                        "Unload verification failed", model=model_id, error=str(e)[:160]
                    )

        logger.info("Benchmark complete", config_id=str(config_id), status=result.status)
        return result

    async def run_speed_probe(
        self,
        model_id: str,
        load_config: LoadConfiguration,
        context_length: int,
        repetitions: int = 1,
        warmup: bool = True,
        reasoning: str | None = None,
    ) -> ConfigurationResult:
        """Phase-A cheap speed probe: one short prompt, no quality evaluation.

        Never runs the full 5-test suite. Result carries the generation
        phase marker (OptimizationPhase.SPEED) and stays scoreless (score
        None until quality passes).
        """
        from lm_optimizer.domain.models import OptimizationPhase
        from lm_optimizer.services.speed_probe import (
            SPEED_PROBE_MAX_TOKENS,
            speed_probe_case,
        )

        result = await self.run_cases(
            model_id,
            load_config,
            context_length,
            [speed_probe_case()],
            repetitions=repetitions,
            warmup_repetitions=None if warmup else 0,
            reasoning=reasoning,
        )
        gen = dict(result.generation or {})
        gen["phase"] = OptimizationPhase.SPEED.value
        gen["probe"] = True
        gen["probe_max_tokens"] = SPEED_PROBE_MAX_TOKENS
        result.generation = gen
        return result

    def _model_known_no_reasoning(self, model_id: str) -> bool:
        """Whether the model already rejected the reasoning key (duck-typed)."""
        check = getattr(self.client, "model_known_no_reasoning", None)
        return bool(check(model_id)) if callable(check) else False

    async def precision_probe(
        self,
        model_id: str,
        load_config: LoadConfiguration | None = None,
        low_temp: float = 0.2,
    ) -> dict:
        """Compare suite-default temps vs a low temp for max-precision users.

        Runs coding + structured + reasoning tests at both temps (one load).
        Returns {tests: {name: {default_temp, default_text, low_temp, low_text}}}
        plus optional error. Caller evaluates quality. Always unloads.
        """
        from lm_optimizer.benchmark.suite import BENCHMARK_SUITE

        names = ("coding_task", "structured_output", "medium_reasoning")
        prompts = {p.name: p for p in BENCHMARK_SUITE if p.name in names}
        cfg = load_config or LoadConfiguration(
            context_length=2048, flash_attention=True, offload_kv_cache_to_gpu=True
        )
        out: dict = {"tests": {}}
        try:
            res = await self.client.load_model(model_id, cfg)
            if not res.success:
                out["error"] = f"Model load failed: {res.error}"
                return out
            for name in names:
                prompt = prompts[name]
                entry: dict = {"default_temp": prompt.temperature, "low_temp": low_temp}
                for tag, temp in (("default_text", prompt.temperature), ("low_text", low_temp)):
                    response = await self.client.chat_completion(
                        model=model_id,
                        input_text=prompt.prompt,
                        temperature=temp,
                        max_output_tokens=prompt.max_tokens,
                        reasoning=self.reasoning,
                    )
                    usage, text, _stats = self._extract_response(response)
                    entry[tag] = text
                out["tests"][name] = entry
            return out
        except Exception as e:
            out["error"] = f"{type(e).__name__}: {e}"
            return out
        finally:
            try:
                await self.client.ensure_unloaded(model_id)
            except Exception as exc:
                log_best_effort("best-effort operation failed", exc)
    @staticmethod
    def _extract_response(response: dict) -> tuple[dict, str, dict]:
        """Split a converted chat dict into (usage, output_text, stats).

        A reasoning model can spend its whole budget in reasoning_content and
        leave content empty. That is still generated output (and the retry
        path decides whether to ask for an answer), so it is never reported
        as an empty generation.
        """
        usage = response.get("usage", {})
        choices = response.get("choices", [])
        choice = choices[0] if choices else {}
        message = choice.get("message", {}) or {}
        output_text = message.get("content", "") or ""
        if not output_text.strip():
            output_text = message.get("reasoning_content") or message.get("reasoning") or ""
        stats = response.get("_stats", {}) or {}
        return usage, output_text, stats

    async def _run_single_case(
        self, model_id: str, case: BenchmarkCase, reasoning: str | None = None
    ) -> BenchmarkMetrics:
        """Run a single benchmark case via the native chat endpoint."""
        start_time = time.perf_counter()
        #: Start of the generation whose usage/stats are actually reported.
        #: A structured-output nudge issues a second request; timing must then
        #: cover only that scored request, not both.
        measure_start = start_time

        try:
            response = await self.client.chat_completion(
                model=model_id,
                input_text=case.prompt,
                temperature=case.temperature,
                max_output_tokens=case.max_tokens,
                top_p=case.top_p,
                top_k=case.top_k,
                reasoning=reasoning,
            )
            usage, output_text, stats = self._extract_response(response)
            thinking_text = response.get("thinking_text", "") or ""
            can_retry_with_reasoning = (
                reasoning in (None, "off")
                and not self._model_known_no_reasoning(model_id)
            )
            if not output_text.strip() and can_retry_with_reasoning:
                # Model may need thinking to answer: exactly one retry with
                # reasoning on (widest-supported thinking mode; sets vary, R36)
                logger.debug("Empty output, retrying with reasoning", case=case.name)
                response = await self.client.chat_completion(
                    model=model_id,
                    input_text=case.prompt,
                    temperature=case.temperature,
                    max_output_tokens=case.max_tokens,
                    top_p=case.top_p,
                    top_k=case.top_k,
                    reasoning="on",
                )
                usage, output_text, stats = self._extract_response(response)
                thinking_text = response.get("thinking_text", "") or ""
            elif (
                output_text.strip()
                and can_retry_with_reasoning
                and self.quality_reasoning_fallback
                and case.category in QUALITY_CASE_CATEGORIES
                and _looks_incomplete(output_text)
            ):
                # Reasoning off produced a cut-off answer. Retry once with
                # thinking enabled and headroom for the trace, then keep the
                # retry only when it actually completes the answer (never
                # silently downgrade a complete first answer).
                logger.info(
                    "Incomplete quality answer, retrying with reasoning",
                    case=case.name,
                    category=case.category,
                )
                try:
                    retry = await self.client.chat_completion(
                        model=model_id,
                        input_text=case.prompt,
                        temperature=case.temperature,
                        max_output_tokens=max(case.max_tokens, case.max_tokens * 2),
                        top_p=case.top_p,
                        top_k=case.top_k,
                        reasoning="on",
                    )
                    rusage, rtext, rstats = self._extract_response(retry)
                    rthinking = retry.get("thinking_text", "") or ""
                    if rtext.strip() and not _looks_incomplete(rtext):
                        output_text, usage, stats = rtext, rusage, rstats
                        thinking_text = (
                            (thinking_text + "\n" if thinking_text else "") + rthinking
                        )
                except Exception as e:
                    logger.debug(
                        "Quality reasoning retry failed", case=case.name, error=str(e)
                    )
            if not output_text.strip():
                # Degenerate generation (e.g. immediate EOS): must not poison
                # speed stats with absurd tok/s from ~0 tokens.
                return BenchmarkMetrics(
                    test_name=case.name,
                    category=case.category,
                    success=False,
                    error="Empty output",
                    thinking_text=thinking_text,
                    prompt=case.prompt,
                )

            # Structured nudge: think-aloud SFTs sometimes end the turn without
            # emitting any JSON (verified live: thinking-only output under the
            # token budget). Exactly one follow-up asking for JSON only; the
            # first output becomes thinking. Usage/stats describe the scored
            # (second) generation.
            if case.name == "structured_output" and output_text.strip():
                from lm_optimizer.services.quality import _extract_json_object

                if _extract_json_object(output_text) is None:
                    nudge_start = time.perf_counter()
                    try:
                        nudge = await self.client.chat_completion(
                            model=model_id,
                            input_text=(
                                "Your previous message contained no JSON object. "
                                "Reply with ONLY the JSON object, no other text."
                            ),
                            temperature=case.temperature,
                            max_output_tokens=case.max_tokens,
                            top_p=case.top_p,
                            top_k=case.top_k,
                            reasoning=reasoning,
                        )
                        nusage, ntext, nstats = self._extract_response(nudge)
                        if ntext.strip():
                            thinking_text = (
                                (thinking_text + "\n" if thinking_text else "")
                                + output_text
                            )
                            output_text, usage, stats = ntext, nusage, nstats
                            # Usage/stats now describe the nudge request, so
                            # measure only that request's duration.
                            measure_start = nudge_start
                    except Exception as e:
                        logger.debug("Structured nudge failed", case=case.name,
                                     error=str(e))

            total_time_ms = (time.perf_counter() - measure_start) * 1000

            prompt_tokens = usage.get("prompt_tokens", 0)
            completion_tokens = usage.get("completion_tokens", 0)
            total_tokens = usage.get("total_tokens", 0)

            # Real TTFT/tok/s from native stats when available (fallback: old heuristic)
            ttft_s = stats.get("time_to_first_token_seconds") or 0
            server_tok_s = stats.get("tokens_per_second") or 0
            if ttft_s > 0:
                estimated_ttft_ms = ttft_s * 1000
                ttft_source = "measured"
            else:
                estimated_ttft_ms = total_time_ms * 0.1 if prompt_tokens > 0 else total_time_ms
                ttft_source = "estimated"
            if server_tok_s > 0 and completion_tokens > 0:
                generation_ms = completion_tokens / server_tok_s * 1000
                prompt_processing_ms = max(0.0, total_time_ms - generation_ms)
                generation_tok_s = server_tok_s
                # Prompt prefill time is still derived from total minus
                # generation; no backend exposes a native prefill timer here.
                prompt_tok_s_source = "estimated"
            else:
                prompt_processing_ms = total_time_ms * (prompt_tokens / max(total_tokens, 1))
                generation_ms = total_time_ms - prompt_processing_ms
                generation_tok_s = (
                    (completion_tokens / (generation_ms / 1000)) if generation_ms > 0 else 0
                )
                prompt_tok_s_source = "estimated"

            prompt_tok_s = (
                (prompt_tokens / (prompt_processing_ms / 1000)) if prompt_processing_ms > 0 else 0
            )

            mtp = _extract_mtp_metrics(stats)
            thermal = _collect_thermal()

            return BenchmarkMetrics(
                test_name=case.name,
                category=case.category,
                success=True,
                load_time_ms=0,
                estimated_ttft_ms=estimated_ttft_ms,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
                prompt_processing_ms=prompt_processing_ms,
                generation_ms=generation_ms,
                prompt_tok_s=prompt_tok_s,
                generation_tok_s=generation_tok_s,
                ttft_source=ttft_source,
                prompt_tok_s_source=prompt_tok_s_source,
                output_text=output_text,
                thinking_text=thinking_text,
                prompt=case.prompt,
                **mtp,
                **thermal,
            )

        except Exception as e:
            (time.perf_counter() - start_time) * 1000
            logger.warning("Benchmark case failed", case=case.name, error=str(e))
            return BenchmarkMetrics(
                test_name=case.name,
                category=case.category,
                success=False,
                error=str(e),
            )

    def _aggregate_results(
        self,
        config_id,
        model_id: str,
        load_config: LoadConfiguration,
        actual_config: LoadConfiguration,
        context_length: int,
        metrics: list[BenchmarkMetrics],
        load_time_ms: float,
        generation: dict | None = None,
    ) -> ConfigurationResult:
        """Aggregate metrics across runs."""

        result = ConfigurationResult(
            id=config_id,
            config=load_config,
            context_length=context_length,
            generation=generation,
        )

        # Group by test name
        by_test: dict[str, list[BenchmarkMetrics]] = {}
        for m in metrics:
            by_test.setdefault(m.test_name, []).append(m)

        aggregated: list[BenchmarkMetrics] = []
        all_passed = True

        for test_name, test_metrics in by_test.items():
            successful = [m for m in test_metrics if m.success]
            if not successful:
                all_passed = False
                # Preserve specific per-test errors instead of generic "All tests failed"
                test_errors = [
                    str(getattr(m, "error", None) or "")
                    for m in test_metrics
                    if getattr(m, "error", None)
                ]
                unique_errors = list(set(test_errors))
                error_msg = "; ".join(unique_errors[:3]) if unique_errors else "All tests failed"
                aggregated.append(
                    BenchmarkMetrics(
                        test_name=test_name,
                        category=test_metrics[0].category,
                        success=False,
                        error=error_msg[:300],
                    )
                )
                continue

            # Use median for robustness
            # Quality is evaluated on the most complete sample (max completion
            # tokens): single-sample truncation flakes must not fail good configs (R33)
            best_text_run = max(successful, key=lambda m: m.completion_tokens)
            agg = BenchmarkMetrics(
                test_name=test_name,
                category=successful[0].category,
                success=True,
                load_time_ms=load_time_ms,
                estimated_ttft_ms=statistics.median([m.estimated_ttft_ms for m in successful]),
                prompt_tokens=int(statistics.median([m.prompt_tokens for m in successful])),
                completion_tokens=int(statistics.median([m.completion_tokens for m in successful])),
                total_tokens=int(statistics.median([m.total_tokens for m in successful])),
                prompt_processing_ms=statistics.median(
                    [m.prompt_processing_ms for m in successful]
                ),
                generation_ms=statistics.median([m.generation_ms for m in successful]),
                prompt_tok_s=statistics.median([m.prompt_tok_s for m in successful]),
                generation_tok_s=statistics.median([m.generation_tok_s for m in successful]),
                output_text=best_text_run.output_text,
                thinking_text=best_text_run.thinking_text,
                prompt=successful[0].prompt,
            )
            aggregated.append(agg)

        # Calculate stability score
        gen_speeds = [
            m.generation_tok_s for m in aggregated if m.success and m.generation_tok_s > 0
        ]
        stability_score = 1.0
        if len(gen_speeds) > 1:
            cv = statistics.stdev(gen_speeds) / statistics.mean(gen_speeds)
            stability_score = max(0.0, 1.0 - cv)

        result.metrics = aggregated
        result.stability_score = stability_score
        result.status = "passed" if all_passed else "failed"
        if not all_passed:
            result.error = "Some tests failed"
        result.tested_at = datetime.now()

        return result


# Import at end to avoid circular
from datetime import datetime

from lm_optimizer.services.advanced_settings import AdvancedSettings


def build_benchmark_service(
    client: LMStudioClient,
    settings: AdvancedSettings | Mapping[str, Any] | None = None,
    *,
    benchmark_config: BenchmarkConfig | None = None,
    style: str | None = None,
    reasoning: str | None = "off",
    gpu_via_cli: bool | None = None,
    flash_attention: bool = True,
    offload_kv_cache_to_gpu: bool = True,
    min_tps: float = 1.0,
    quality_reasoning_fallback: bool = True,
    security_probe: bool | None = None,
) -> BenchmarkService:
    """Build a ``BenchmarkService`` from one advanced-settings mapping.

    Both the CLI and the API use this factory so the flag list, warmup count
    and max-token scale cannot drift between entrypoints.
    """
    values = AdvancedSettings.coerce(settings)
    config_obj = benchmark_config or BenchmarkConfig()
    if "warmup_runs" in values:
        config_obj.warmup_repetitions = values.warmup_runs
    if "max_tokens_scale" in values:
        config_obj.max_tokens_scale = values.max_tokens_scale
    return BenchmarkService(
        client,
        benchmark_config=config_obj,
        style=style or values.style,
        reasoning=reasoning,
        gpu_via_cli=values.gpu_via_cli if gpu_via_cli is None else gpu_via_cli,
        include_categories=values.include_categories,
        test_only=values.test_only,
        speed_only=values.speed_only,
        quality_only=values.quality_only,
        speed_context=values.speed_context,
        mtp_test=values.mtp_test,
        reasoning_sweep=values.reasoning_sweep,
        quality_lab=values.quality_lab,
        test_names=values.test_names,
        flash_attention=flash_attention,
        offload_kv_cache_to_gpu=offload_kv_cache_to_gpu,
        min_tps=min_tps,
        quality_reasoning_fallback=quality_reasoning_fallback,
        security_probe=(
            bool(values.get("security_probe", False))
            if security_probe is None
            else bool(security_probe)
        ),
    )
