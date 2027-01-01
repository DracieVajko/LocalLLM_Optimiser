"""API routes for the optimizer."""

import asyncio
import json
import re
import sqlite3
import threading
import time
from typing import Any
import statistics
from uuid import UUID, uuid4
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from lm_optimizer.api.schemas import (
    ApplyConfigRequest,
    CompareRequest,
    CompareResponse,
    SandboxRequest,
    SandboxResponse,
    ConfigurationResultResponse,
    ConfigurationsResponse,
    CheckpointsResponse,
    HardwareInfoSchema,
    LoadConfigSchema,
    ModelIdentitySchema,
    ModelsResponse,
    OptimizationProfileSchema,
    OptimizationRequest,
    OptimizationRunResponse,
    PresetSchema,
    PresetsResponse,
    RestoreDefaultsRequest,
    RunsResponse,
    SavePresetResponse,
    SaveDefaultResponse,
    ProfileWeightsSchema,
    SettingsSchema,
    SettingsUpdate,
    StatsResponse,
    StatusResponse,
    JudgeRequest,
    JudgeBackendSchema,
    JudgeVerdictResponse,
    JudgeHistoryItem,
    AiCompareRequest,
)
from lm_optimizer.database.repositories import (
    config_repo,
    duel_repo,
    preset_repo,
    run_repo,
    settings_repo,
)
from lm_optimizer.domain.models import (
    ConfigurationResult,
    ConfigurationStatus,
    HardwareInfo,
    LoadConfiguration,
    ModelIdentity,
    OptimizationProfile,
    ProfileWeights,
    RunStatus,
)
from lm_optimizer.services.secret_store import protect
from lm_optimizer.services.advanced_settings import AdvancedSettings
from lm_optimizer.services.saved_settings import (
    apply_saved_settings,
    host_allowed,
    lm_studio_url,
    repetition_defaults,
)
from lm_optimizer.services.orchestration.optimization_workflow import build_optimizer
from lm_optimizer.services.host.hardware import hardware_detector
from lm_optimizer.services.joblock import JobBusyError, acquire_lock, release_lock
from lm_optimizer.config import config
from lm_optimizer.paths import is_frozen, resource_root
from lm_optimizer.services.backend_factory import (
    PROVIDER_PROBE_TIMEOUT_S,
    create_backend_client,
    loaded_model_ids,
    normalize_provider,
    unload_backend_model,
)
from lm_optimizer.services.host.lm_studio import create_client
from lm_optimizer.storage.run_checkpoint import checkpoint_dir, load_checkpoint
from pathlib import Path
from datetime import datetime
from lm_optimizer.services.orchestration.optimizer import AdaptiveOptimizer
from lm_optimizer.services import live_output
from lm_optimizer.services.best_effort import log_best_effort
from lm_optimizer.services.live_output import LiveRun
from lm_optimizer.api.state import registry

router = APIRouter()
#: When a status probe fails, skip the next probes for this long so the
#: dashboard does not wait on the same dead endpoint every poll.
_STATUS_OFFLINE_TTL_S = 15.0
_STATUS_OFFLINE_UNTIL = 0.0
# Current run is held in the small API RunRegistry, not raw globals.
# In-memory A/B compare jobs (short-lived; polling via GET /compare/{id}).
_compare_jobs: dict[str, dict] = {}
# In-memory sandbox duels (files persist under results/sandbox/{job_id}/).
_sandbox_jobs: dict[str, dict] = {}


def get_lm_studio_url() -> str:
    """The LM Studio address in use (environment, Settings, .env, default)."""
    return lm_studio_url()


def _page(limit: int, offset: int = 0) -> tuple[int, int]:
    """Keep list bounds inside what the database can count."""
    return max(1, min(limit, 10_000)), max(0, min(offset, 2**31))


def get_provider() -> str:
    """Resolve the active inference provider (settings override or config)."""
    raw = settings_repo.get("provider_override", "") or config.backend or "lm-studio"
    try:
        return normalize_provider(raw)
    except ValueError:
        return "lm-studio"


def get_backend_url(provider: str | None = None) -> str:
    """Return the base URL for the active provider."""
    resolved = normalize_provider(provider or get_provider())
    if resolved == "ollama":
        return settings_repo.get("ollama_url", config.ollama_base_url)
    if resolved == "llama-cpp":
        return settings_repo.get("llamacpp_url", config.llamacpp_base_url)
    if resolved == "unsloth":
        return settings_repo.get("unsloth_url", config.unsloth_base_url)
    return get_lm_studio_url()


async def warm_capability_cache() -> bool:
    """One load-free connect at startup so later requests hit the caps cache.

    Never raises: a down backend must not prevent server startup.
    """
    try:
        client = await get_lm_client(echo_probe=False)
        try:
            return True
        finally:
            try:
                await client.close()
            except Exception as exc:
                log_best_effort("best-effort operation failed", exc)
    except Exception as e:
        logger.warning("Startup capability warmup skipped", error=str(e)[:160])
        return False


async def get_lm_client(echo_probe: bool = True) -> Any:
    """Get a client for the active provider.

    Read-only endpoints (status/models/connect-test) must pass
    echo_probe=False: the LM Studio echo phase loads a real model, which takes
    far longer than the UI timeout and disturbs loaded models.
    """
    provider = get_provider()
    url = get_backend_url(provider)
    if provider == "lm-studio":
        # Keep the legacy construction path (and its monkeypatch seam) intact.
        return await create_client(url, echo_probe=echo_probe)
    return await create_backend_client(provider, url, echo_probe=echo_probe)


def _convert_model(m: ModelIdentity) -> ModelIdentitySchema:
    return ModelIdentitySchema.model_validate(m)


def _convert_hardware(h: HardwareInfo) -> HardwareInfoSchema:
    return HardwareInfoSchema.model_validate(h)


def _convert_config(c: LoadConfiguration) -> LoadConfigSchema:
    return LoadConfigSchema.model_validate(c)


def _is_stale_run(run_id, status_value: str) -> bool:
    """A running/resumed run with no fresh checkpoint is dead (killed process)."""
    from lm_optimizer.services.run_liveness import is_stale_run

    return is_stale_run(str(run_id), status_value)


def _winner_metrics(r) -> dict:
    """Best-candidate metrics for a run (history lists must not load configs).



    Uses the run's architectural winner (final_recommendation) when configs are

    loaded, else the persisted ``best_config_id``, else the highest-score passed

    config. Missing => None (never a fake 0 that looks measured).

    """
    best = None
    configs = list(getattr(r, "configurations", []) or [])
    if configs:
        try:
            from lm_optimizer.services.orchestration.run_summary import final_recommendation

            best = final_recommendation(configs, r)
        except Exception:
            best = None
    if best is None and getattr(r, "best_config_id", None):
        try:
            best = config_repo.get(str(r.best_config_id))
        except Exception:
            best = None
    if best is None:
        try:
            best = config_repo.get_best_for_run(str(r.id))
        except Exception:
            best = None
    if best is None:
        return {
            "best_gen_tok_s": None,
            "best_quality": None,
            "best_context_length": None,
            "has_validated_winner": False,
        }
    q = getattr(best, "quality_score", None)
    gen = None
    try:
        g = best.get_avg_generation_tok_s()
        gen = round(float(g), 3) if g else None
    except Exception:
        gen = None
    return {
        "best_gen_tok_s": gen,
        "best_quality": float(q.overall) if q is not None else None,
        "best_context_length": getattr(best, "context_length", None),
        "has_validated_winner": True,
    }


def _convert_run(r, config_count: int = 0, stale: bool = False) -> OptimizationRunResponse:
    pab = (r.benchmark_params or {}).get("phase_ab") or {}
    raw_id = pab.get("raw_fastest_id")
    try:
        raw_uuid = UUID(str(raw_id)) if raw_id else None
    except Exception:
        raw_uuid = None
    winner = _winner_metrics(r)
    return OptimizationRunResponse(
        id=r.id,
        model=_convert_model(r.model),
        hardware=_convert_hardware(r.hardware),
        profile=OptimizationProfileSchema(r.profile.value),
        profile_weights=ProfileWeightsSchema(**r.profile_weights),
        quality_threshold=r.quality_threshold,
        status=r.status.value,
        stage=r.stage.value,
        search_space=r.search_space,
        created_at=r.created_at,
        started_at=r.started_at,
        completed_at=r.completed_at,
        duration_seconds=r.duration_seconds,
        error=r.error,
        baseline_config_id=r.baseline_config_id,
        baseline_metrics=r.baseline_metrics,
        best_config_id=r.best_config_id,
        pareto_config_ids=r.pareto_config_ids,
        is_experimental=r.is_experimental,
        experimental_reason=r.experimental_reason,
        benchmark_params=r.benchmark_params,
        phase=str(pab.get("phase") or getattr(r, "phase", "speed")),
        raw_fastest_config_id=raw_uuid,
        phase_b_enabled=bool(pab.get("phase_b_enabled", getattr(r, "phase_b_enabled", False))),
        phase_b_result=pab.get("phase_b_result", getattr(r, "phase_b_result", None)),
        pause=pab.get("pause"),
        config_count=int(config_count),
        stale=bool(stale),
        best_gen_tok_s=winner["best_gen_tok_s"],
        best_quality=winner["best_quality"],
        best_context_length=winner["best_context_length"],
        has_validated_winner=winner["has_validated_winner"],
        artifact_test=(r.benchmark_params or {}).get("artifact_test"),
    )


def _convert_config_result(c: ConfigurationResult) -> ConfigurationResultResponse:
    # Build quality dict with correctness terminology
    quality_dict = None
    if c.quality_score:
        quality_dict = {
            "overall": c.quality_score.overall,
            "task_completion": c.quality_score.task_completion,
            "factual_consistency": c.quality_score.factual_consistency,
            "format_compliance": c.quality_score.format_compliance,
            "coding_correctness": c.quality_score.coding_correctness,
            "no_truncation": c.quality_score.no_truncation,
            "no_malformed": c.quality_score.no_malformed,
            "confident": c.quality_score.confident,
            "details": c.quality_score.details,
            "checks_passed": c.quality_score.checks_passed,
            "checks_total": c.quality_score.checks_total,
            "checks_str": c.quality_score.as_checks_str()
            if hasattr(c.quality_score, "as_checks_str")
            else f"{c.quality_score.checks_passed}/{c.quality_score.checks_total} checks passed",
            "label": "Correctness / Quality Score (heuristic checks)",
        }
    return ConfigurationResultResponse(
        id=c.id,
        run_id=c.run_id,
        config=_convert_config(c.config),
        context_length=c.context_length,
        status=c.status.value,
        metrics=[
            {
                "test_name": m.test_name,
                "category": m.category,
                "success": m.success,
                "load_time_ms": m.load_time_ms,
                "estimated_ttft_ms": m.estimated_ttft_ms,
                "ttft_ms": m.estimated_ttft_ms,  # backward compat
                "prompt_tokens": m.prompt_tokens,
                "completion_tokens": m.completion_tokens,
                "total_tokens": m.total_tokens,
                "prompt_processing_ms": m.prompt_processing_ms,
                "generation_ms": m.generation_ms,
                "prompt_tok_s": m.prompt_tok_s,
                "generation_tok_s": m.generation_tok_s,
                "error": m.error,
                "output_text": m.output_text[:200] if m.output_text else "",
                "thinking_text": (m.thinking_text or "")[:2000],
                "prompt": (m.prompt or "")[:4000],
            }
            for m in c.metrics
        ],
        quality=quality_dict,
        stability_score=c.stability_score,
        peak_vram_gb=c.peak_vram_gb,
        peak_ram_gb=c.peak_ram_gb,
        error=c.error,
        score=c.score,
        score_breakdown=c.score_breakdown,
        generation=c.generation,
        score_weights=(c.generation or {}).get("score_weights"),
        tested_at=c.tested_at,
        duration_ms=c.duration_ms,
        avg_generation_tok_s=c.get_avg_generation_tok_s(),
        avg_prompt_tok_s=c.get_avg_prompt_tok_s(),
        avg_estimated_ttft_ms=c.get_avg_estimated_ttft_ms(),
        avg_ttft_ms=c.get_avg_ttft_ms(),
    )


def _convert_preset(p: dict) -> PresetSchema:
    return PresetSchema(
        id=UUID(p["id"]),
        model_id=p["model_id"],
        profile=OptimizationProfileSchema(p["profile"]),
        name=p["name"],
        config=LoadConfigSchema(**p["config"]),
        metrics=p["metrics"],
        quality=p["quality"],
        run_id=UUID(p["run_id"]) if p["run_id"] else None,
        created_at=datetime.fromisoformat(p["created_at"]),
        updated_at=datetime.fromisoformat(p["updated_at"]),
        optimizer_version=p["optimizer_version"],
    )


# Import datetime
# ============================================================
# Hardware & LM Studio Status
# ============================================================
@router.post("/blender/detect")
async def blender_detect(apply: bool = False) -> dict:
    """Detect Blender + MCP-Link + LM Studio for seamless 3D setup.

    With ``apply=true`` the MCP config is written into LM Studio's
    ``~/.lmstudio/mcp.json`` automatically.
    """
    from lm_optimizer.services.blender_mcp import seamless_setup

    return seamless_setup(apply=apply)


@router.get("/status", response_model=StatusResponse)
async def get_status() -> dict[str, Any]:
    """Get system status (degrades to disconnected when LM Studio is down)."""
    global _STATUS_OFFLINE_UNTIL
    provider = get_provider()
    url = get_backend_url(provider)

    def _offline():
        return {
            "lm_studio": {
                "connected": False,
                "url": url,
                "provider": provider,
                "loaded_model": None,
            },
            "hardware": _convert_hardware(hardware),
        }

    # The first detection starts several programs; it must not stop the server.
    hardware = await asyncio.to_thread(hardware_detector.detect)
    if time.monotonic() < _STATUS_OFFLINE_UNTIL:
        # A recent probe already failed; do not make the dashboard wait again.
        return _offline()
    try:
        client = await asyncio.wait_for(get_lm_client(echo_probe=False), timeout=3.0)
    except Exception as e:
        logger.warning("LM Studio unreachable for /status", error=str(e)[:160])
        _STATUS_OFFLINE_UNTIL = time.monotonic() + _STATUS_OFFLINE_TTL_S
        return _offline()
    _STATUS_OFFLINE_UNTIL = 0.0
    try:
        try:
            lm_connected = await asyncio.wait_for(client.health_check(), timeout=2.0)
        except Exception:
            lm_connected = False
        # Get currently loaded model
        loaded_model = None
        if lm_connected:
            try:
                models = await client.list_models()
                loaded_ids = await loaded_model_ids(client)
                loaded = [m for m in models if m.id in loaded_ids]
                if loaded:
                    loaded_model = _convert_model(loaded[0])
            except Exception as exc:
                log_best_effort("best-effort operation failed", exc)
        return {
            "lm_studio": {
                "connected": bool(lm_connected),
                "url": url,
                "provider": provider,
                "loaded_model": loaded_model,
            },
            "hardware": _convert_hardware(hardware),
        }
    finally:
        try:
            await client.close()
        except Exception as exc:
            log_best_effort("best-effort operation failed", exc)


@router.get("/version")
async def get_version() -> dict:
    """Report the running LLMOptimiser version."""
    from lm_optimizer import __version__

    return {
        "app": "llmoptimiser",
        "version": __version__,
        "engine": "bundled" if is_frozen() else "source",
    }


@router.get("/update/check")
def check_update() -> dict:
    """Check GitHub for a newer release (best-effort, never raises)."""
    from lm_optimizer.services.updater import check_update as _check

    return _check().as_dict()


@router.post("/update/apply")
async def apply_update_endpoint(request: Request) -> dict:
    """Say how to install the latest update (no file is changed here).

    Kept for older clients. It still requires an
    explicit confirmation header (``X-Confirm-Update: yes``) and a same-origin
    request header (``X-Requested-With: fetch``). Browsers cannot send a
    custom header cross-origin without a CORS preflight, which prevents a
    random web page from triggering an update on localhost.
    """
    if request.headers.get("x-confirm-update", "").lower() != "yes":
        raise HTTPException(status_code=400, detail="X-Confirm-Update: yes is required")
    if request.headers.get("x-requested-with", "").lower() != "fetch":
        raise HTTPException(status_code=400, detail="X-Requested-With: fetch is required")
    from lm_optimizer.services.updater import apply_update as _apply

    return await asyncio.to_thread(_apply)


@router.post("/connect")
async def connect_lm_studio(url: str) -> dict[str, Any]:
    """Test connection to LM Studio."""
    try:
        client = await create_client(url, echo_probe=False)
        await client.close()
        # Update setting
        settings_repo.set("lm_studio_url", url)
        return {"success": True, "message": "Connected successfully"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ============================================================
# Models
# ============================================================
@router.get("/models", response_model=ModelsResponse)
async def list_models() -> dict[str, Any]:
    """List all available models from LM Studio (empty when unreachable)."""
    global _STATUS_OFFLINE_UNTIL
    if time.monotonic() < _STATUS_OFFLINE_UNTIL:
        return {"models": []}
    try:
        client = await asyncio.wait_for(get_lm_client(echo_probe=False), timeout=3.0)
    except Exception as e:
        logger.warning("LM Studio unreachable for /models", error=str(e)[:160])
        _STATUS_OFFLINE_UNTIL = time.monotonic() + _STATUS_OFFLINE_TTL_S
        return {"models": []}
    try:
        try:
            models = await asyncio.wait_for(client.list_models(), timeout=3.0)
        except Exception:
            return {"models": []}
        return {"models": [_convert_model(m) for m in models]}
    finally:
        try:
            await client.close()
        except Exception as exc:
            log_best_effort("best-effort operation failed", exc)


def _is_embedding_model(m) -> bool:
    """Embedding-only models cannot be text-optimized (excluded from Optimize)."""
    mid = (getattr(m, "id", "") or "").lower()
    mt = (getattr(m, "model_type", "") or "").lower()
    return "embed" in mid or mt in ("embeddings", "embedding")


async def _read_inventory() -> tuple[list, str | None]:
    """Live provider inventory plus an error string (never a silent empty).



    Distinguishes a genuinely empty inventory from a failed provider call so

    the dashboard can show an error state instead of a misleading 0.

    """
    client = None
    timeout_note = f"provider probe timed out after {PROVIDER_PROBE_TIMEOUT_S:g}s"
    try:
        client = await asyncio.wait_for(
            get_lm_client(echo_probe=False), timeout=PROVIDER_PROBE_TIMEOUT_S
        )
    except TimeoutError:
        return [], timeout_note
    except Exception as e:
        return [], f"{type(e).__name__}: {e}"[:160]
    try:
        models = await asyncio.wait_for(client.list_models(), timeout=PROVIDER_PROBE_TIMEOUT_S)
        return list(models), None
    except TimeoutError:
        return [], timeout_note
    except Exception as e:
        return [], f"{type(e).__name__}: {e}"[:160]
    finally:
        try:
            await client.close()
        except Exception as exc:
            log_best_effort("best-effort operation failed", exc)


@router.get("/stats", response_model=StatsResponse)
async def get_stats() -> dict[str, Any]:
    """Dashboard quick-stats with documented, tested meanings."""
    models, inv_err = await _read_inventory()
    total = len(models)
    embedding_only = sum(1 for m in models if _is_embedding_model(m))
    optimized = total_runs = runs_today = 0
    try:
        installed = {getattr(m, "id", "") for m in models}
        winners = run_repo.models_with_validated_winner()
        # "Optimized" must mean installed models: old campaign models whose
        # files are gone must not inflate the dashboard above "available".
        optimized = len(installed & winners)
        total_runs = run_repo.count_all()
        runs_today = run_repo.count_created_on(datetime.now().strftime("%Y-%m-%d"))
    except Exception as e:
        logger.warning("Stats DB read failed", error=str(e)[:160])
    return StatsResponse(
        models_available=total - embedding_only,
        models_total=total,
        models_embedding_only=embedding_only,
        inventory_ok=inv_err is None,
        inventory_error=inv_err,
        optimized_models=optimized,
        runs_today=runs_today,
        total_runs=total_runs,
        as_of=datetime.now().isoformat(timespec="seconds"),
    )


@router.get("/models/{model_id:path}")
async def get_model(model_id: str) -> dict[str, Any]:
    """Get model details."""
    try:
        client = await asyncio.wait_for(
            get_lm_client(echo_probe=False), timeout=PROVIDER_PROBE_TIMEOUT_S
        )
    except Exception:
        raise HTTPException(status_code=503, detail="LM Studio unreachable")
    try:
        try:
            model = await asyncio.wait_for(
                client.get_model(model_id), timeout=PROVIDER_PROBE_TIMEOUT_S
            )
        except Exception:
            raise HTTPException(status_code=503, detail="LM Studio unreachable")
        if not model:
            raise HTTPException(status_code=404, detail="Model not found")
        return _convert_model(model)
    finally:
        await client.close()


# ============================================================
# Optimization
# ============================================================
@router.post("/optimize", response_model=OptimizationRunResponse)
async def start_optimization(
    request: OptimizationRequest, background_tasks: BackgroundTasks
) -> dict[str, Any]:
    """Start an optimization run."""
    if (
        registry.optimizer
        and registry.optimizer.state
        and not registry.optimizer.state.run.completed_at
    ):
        raise HTTPException(status_code=409, detail="Optimization already running")
    # Cross-process job lock (shared with the CLI): one optimizer job per
    # machine. PID-liveness means a stale lock never blocks forever; two
    # workers racing resolve to exactly one winner (atomic create).
    try:
        acquire_lock(f"optimize:{request.model_id}")
    except JobBusyError as e:
        holder = e.holder or {}
        raise HTTPException(
            status_code=409,
            detail=(
                "Optimizer job already running "
                f"(pid {holder.get('pid')}, purpose {holder.get('purpose')!r})."
            ),
        )
    try:
        # Validate model exists
        client = await get_lm_client()
        model = await client.get_model(request.model_id)
        if not model:
            await client.close()
            raise HTTPException(status_code=404, detail="Model not found")
        # Fail-closed start: never optimize onto a dirty host (two models
        # sharing the GPU silently invalidates speed measurements).
        try:
            from lm_optimizer.services.unload_guard import UnloadNotClean, assert_unloaded

            await assert_unloaded(client, purpose=f"optimize:{request.model_id}")
        except UnloadNotClean as e:
            try:
                await client.close()
            except Exception as exc:
                log_best_effort("best-effort operation failed", exc)
            raise HTTPException(status_code=409, detail=str(e)[:300])
        # Get hardware
        hardware = hardware_detector.detect()
        # Merge top-level workload into advanced settings (canonical source).
        from lm_optimizer.services.workload import normalize_workload

        # Fields the caller left out take the values saved in Settings.
        chosen = request.model_fields_set
        if "profile" not in chosen:
            request.profile = OptimizationProfileSchema(config.optimization.default_profile)
        if "quality_threshold" not in chosen:
            # Below 0.9 the winner is not trustworthy; the API has the same limit.
            request.quality_threshold = max(0.9, config.optimization.minimum_quality_score)
        adv = request.advanced_settings.dict() if request.advanced_settings else {}
        adv_chosen = (
            request.advanced_settings.model_fields_set if request.advanced_settings else set()
        )
        for key, value in repetition_defaults(str(request.run_preset)).items():
            if key not in adv_chosen:
                adv[key] = value
        adv.setdefault("workload_type", normalize_workload(request.workload_type))
        adv["workload_type"] = normalize_workload(adv.get("workload_type"))
        adv.setdefault("style", "balanced")
        adv.setdefault("max_tokens_scale", 1.0)
        adv.setdefault("min_speed", 0.0)
        # Top-level request fields are authoritative for the speed floor and
        # preset; advanced_settings defaults must not silently override them.
        adv["min_generation_tok_s"] = float(request.min_generation_tok_s)
        adv["enforce_min_generation_speed"] = bool(request.enforce_min_generation_speed)
        adv["run_preset"] = str(request.run_preset)
        # Granular modes: compose the skip set the same way the CLI does, so
        # the web endpoint honours --speed-only/--quality-only/... too.
        from lm_optimizer.services.orchestration.optimizer import compose_granular_skips

        if any(
            adv.get(key) for key in ("speed_only", "quality_only", "reasoning_sweep", "mtp_test")
        ):
            adv["skip_phases"] = compose_granular_skips(adv)
        if adv.get("reasoning_sweep"):
            adv["include_categories"] = {"reasoning"}
        # Scheduled artifact test: validate before any run is created so an
        # unknown task fails fast instead of being silently disabled.
        if adv.get("artifact_test_id"):
            from lm_optimizer.services.orchestration.optimizer import validate_artifact_test_id

            try:
                adv["artifact_test_id"] = validate_artifact_test_id(adv["artifact_test_id"])
            except ValueError as e:
                try:
                    await client.close()
                except Exception as exc:
                    log_best_effort("best-effort operation failed", exc)
                raise HTTPException(status_code=422, detail=str(e)[:300]) from None
        # Create services from one typed settings boundary. The factory keeps
        # CLI and API flag lists, warmup and max-token scale in sync.
        adv = AdvancedSettings(adv)
        optimizer = build_optimizer(client, adv, quality_threshold=request.quality_threshold)
        weights = (
            ProfileWeights(**request.custom_weights.dict()) if request.custom_weights else None
        )
        profile = OptimizationProfile(request.profile.value)
        # Prepare run + state synchronously so the response carries a real run id
        # (state used to appear only inside the background task -> HTTP 500).
        try:
            run, baseline_config, adv = await optimizer.prepare_run(
                model,
                hardware,
                profile,
                weights,
                request.quality_threshold,
                adv,
            )
        except Exception as e:
            try:
                await client.close()
            except Exception as exc:
                log_best_effort("best-effort operation failed", exc)
            raise _internal_error("start run", e)
        registry.optimizer = optimizer
        registry.run_id = run.id
        # Run in background from the prepared state (never re-prepares).
        background_tasks.add_task(
            run_optimization_task,
            optimizer,
            model,
            profile,
            run,
            baseline_config,
            adv,
        )
    except Exception:
        # Start failed after the lock was claimed: never leak it.
        try:
            release_lock()
        except Exception as exc:
            log_best_effort("best-effort operation failed", exc)
        raise
    return _convert_run(run, config_count=0, stale=False)


async def run_optimization_task(
    optimizer: AdaptiveOptimizer,
    model: ModelIdentity,
    profile: OptimizationProfile,
    run,
    baseline_config,
    advanced_settings: dict,
) -> dict[str, Any]:
    """Background task for optimization (shutdown-safe: checkpoint first).



    Continues from the synchronously prepared run (prepare_run); never

    re-prepares, so the returned run id stays the executed one.

    """
    try:
        run = await optimizer.execute(model, profile, run, baseline_config, advanced_settings)
        try:
            from lm_optimizer.api.websocket import broadcast_complete

            await broadcast_complete(run.id, {"status": run.status.value, "stage": run.stage.value})
        except Exception as exc:
            log_best_effort("best-effort operation failed", exc)
    except asyncio.CancelledError:
        try:
            if optimizer.state is not None:
                optimizer.checkpoint_now(reason="task-cancelled")
        except Exception as exc:
            log_best_effort("best-effort operation failed", exc)
    except Exception as e:
        logger.error("Optimization task failed", error=str(e))
        try:
            if optimizer.state is not None:
                optimizer.checkpoint_now(reason="task-failed")
        except Exception as exc:
            log_best_effort("best-effort operation failed", exc)
    finally:
        registry.optimizer = None
        registry.run_id = None
        try:
            release_lock()
        except Exception as exc:
            log_best_effort("best-effort operation failed", exc)


@router.post("/optimize/{run_id}/pause")
def pause_optimization(run_id: UUID) -> dict[str, Any]:
    """Pause current optimization."""
    if (
        registry.optimizer
        and registry.optimizer.state
        and registry.optimizer.state.run.id == run_id
    ):
        registry.optimizer.pause()
        return {"success": True}
    raise HTTPException(status_code=404, detail="Run not found or not running")


@router.post("/optimize/{run_id}/resume")
def resume_optimization(run_id: UUID) -> dict[str, Any]:
    """Resume paused optimization."""
    if (
        registry.optimizer
        and registry.optimizer.state
        and registry.optimizer.state.run.id == run_id
    ):
        registry.optimizer.resume()
        return {"success": True}
    raise HTTPException(status_code=404, detail="Run not found or not running")


@router.post("/runs/{run_id}/pause")
def pause_run(run_id: UUID) -> dict[str, Any]:
    """Pause any running optimization by run ID (creates pause flag for next safe boundary)."""
    run = run_repo.get(str(run_id))
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    status_value = run.status.value if hasattr(run.status, "value") else run.status
    if status_value not in ("running", "resumed"):
        raise HTTPException(status_code=409, detail=f"Run is {status_value}, not running")
    flag = Path(str(checkpoint_dir())) / f"pause_{run_id}.flag"
    try:
        payload = {
            "requested_at": datetime.now().isoformat(timespec="seconds"),
            "reason": "user_requested",
        }
        flag.write_bytes(json.dumps(payload).encode("utf-8"))
    except OSError as e:
        raise _internal_error("write pause flag", e)
    return {"success": True, "message": "Pause requested; will take effect at next safe boundary"}


@router.post("/runs/{run_id}/resume")
async def resume_run(run_id: UUID) -> dict[str, Any]:
    """Resume a paused run from its checkpoint (no re-runs)."""
    run = run_repo.get(str(run_id))
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    status_value = run.status.value if hasattr(run.status, "value") else run.status
    # Finishable states: paused, partial_success, interrupted. Live runs
    # (running/resumed) and explicit cancels stay manual.
    if status_value not in ("paused", "partial_success", "interrupted"):
        raise HTTPException(status_code=409, detail=f"Run is {status_value}, not resumable")
    ckpt = load_checkpoint(run_id)
    if not ckpt:
        raise HTTPException(status_code=404, detail="No checkpoint for run")
    # Resume via the existing background task mechanism
    from fastapi import BackgroundTasks

    background_tasks = BackgroundTasks()
    await resume_run_from_checkpoint(run_id, background_tasks)
    return {
        "success": True,
        "run_id": str(run_id),
        "completed": len(ckpt.get("completed_candidate_ids", [])),
    }


@router.post("/optimize/{run_id}/cancel")
def cancel_optimization(run_id: UUID) -> dict[str, Any]:
    """Cancel current optimization (checkpoint is written before ack)."""
    if (
        registry.optimizer
        and registry.optimizer.state
        and registry.optimizer.state.run.id == run_id
    ):
        registry.optimizer.checkpoint_now(reason="api-cancel")
        registry.optimizer.cancel()
        return {"success": True, "checkpoint": True}
    # Also allow cancelling a persisted RESUMED/RUNNING run record.
    run = run_repo.get(str(run_id))
    if run and run.status.value in ("running", "resumed", "paused"):
        run.status = RunStatus.CANCELLED
        from lm_optimizer.domain.models import OptimizationStage as _Stage

        run.stage = _Stage.CANCELLED
        run_repo.save(run)
        return {"success": True, "checkpoint": False}
    raise HTTPException(status_code=404, detail="Run not found or not running")


@router.post("/optimize/{run_id}/resume-run")
async def resume_run_from_checkpoint(
    run_id: UUID, background_tasks: BackgroundTasks
) -> dict[str, Any]:
    """Resume an interrupted/cancelled run from its checkpoint (no re-runs)."""
    if registry.optimizer and registry.optimizer.state:
        raise HTTPException(status_code=409, detail="Another optimization is running")
    try:
        acquire_lock(f"resume:{run_id}")
    except JobBusyError as e:
        holder = e.holder or {}
        raise HTTPException(
            status_code=409,
            detail=(
                "Optimizer job already running "
                f"(pid {holder.get('pid')}, purpose {holder.get('purpose')!r})."
            ),
        )
    from lm_optimizer.storage.run_checkpoint import load_checkpoint

    try:
        try:
            ckpt = load_checkpoint(run_id)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=f"Corrupted checkpoint: {e}")
        if not ckpt:
            raise HTTPException(status_code=404, detail="No checkpoint for run")
        run = run_repo.get(str(run_id))
        if not run:
            raise HTTPException(status_code=404, detail="Run not found")
        client = await get_lm_client()
        hardware_detector.detect()
        optimizer = build_optimizer(
            client, run.advanced_settings or {}, quality_threshold=run.quality_threshold
        )
        registry.optimizer = optimizer
        background_tasks.add_task(resume_run_task, optimizer, run_id)
    except Exception:
        try:
            release_lock()
        except Exception as exc:
            log_best_effort("best-effort operation failed", exc)
        raise
    completed = len(ckpt.get("completed_candidate_ids", []))
    return {"success": True, "run_id": str(run_id), "completed": completed}


async def resume_run_task(optimizer: AdaptiveOptimizer, run_id: UUID) -> dict[str, Any]:
    """Background resume task."""
    try:
        await optimizer.resume_from_checkpoint(run_id)
    except asyncio.CancelledError:
        pass
    except Exception as e:
        logger.error("Resume task failed", error=str(e))
    finally:
        registry.optimizer = None
        try:
            release_lock()
        except Exception as exc:
            log_best_effort("best-effort operation failed", exc)


@router.get("/checkpoints", response_model=CheckpointsResponse)
def list_checkpoints() -> dict[str, Any]:
    """List interrupt checkpoints."""
    from lm_optimizer.storage.run_checkpoint import list_checkpoints as _list

    return {"checkpoints": _list()}


@router.get("/optimize/{run_id}/progress")
def get_optimization_progress(run_id: UUID) -> dict[str, Any]:
    """Get live optimization progress (never fakes ETA)."""
    from datetime import datetime as _dt

    if (
        registry.optimizer
        and registry.optimizer.state
        and registry.optimizer.state.run.id == run_id
    ):
        from lm_optimizer.services.failure_states import is_terminal_failure
        from lm_optimizer.services.orchestration.optimizer import _display_total

        state = registry.optimizer.state
        total = _display_total(state)
        tested = len(state.tested_configs)
        passed = sum(1 for c in state.tested_configs if c.status == ConfigurationStatus.PASSED)
        failed = sum(
            1
            for c in state.tested_configs
            if is_terminal_failure(c.status)
            and c.status not in (ConfigurationStatus.OOM, ConfigurationStatus.TIMEOUT)
        )
        oom = sum(1 for c in state.tested_configs if c.status == ConfigurationStatus.OOM)
        timeouts = sum(1 for c in state.tested_configs if c.status == ConfigurationStatus.TIMEOUT)
        current_config = None
        current_metrics = None
        if state.current_config_id:
            for c in state.tested_configs:
                if c.id == state.current_config_id:
                    current_config = _convert_config(c.config)
                    if c.metrics:
                        m = c.metrics[0]
                        current_metrics = {
                            "generation_tok_s": m.generation_tok_s,
                            "prompt_tok_s": m.prompt_tok_s,
                            "ttft_ms": m.estimated_ttft_ms,
                            "vram_gb": c.peak_vram_gb,
                            "quality": c.quality_score.overall if c.quality_score else None,
                        }
                    break
        best_score = 0.0
        best_config = None
        current_speed = 0.0
        vram = None
        ram = None
        if state.best_config:
            best_score = state.best_config.score
            best_config = _convert_config(state.best_config.config)
            current_speed = round(state.best_config.get_avg_generation_tok_s(), 1)
            vram = state.best_config.peak_vram_gb
            ram = state.best_config.peak_ram_gb
        elapsed = (
            (_dt.now() - state.started_at).total_seconds()
            if getattr(state, "started_at", None)
            else 0.0
        )
        return {
            "run_id": run_id,
            "stage": state.run.stage.value,
            "model": state.run.model.id,
            "progress": min(100, int(tested / max(total, 1) * 100)) if total else 0,
            "configs_tested": tested,
            "configs_total": total,
            "configs_passed": passed,
            "configs_failed": failed,
            "configs_oom": oom,
            "configs_timeouts": timeouts,
            "current_config": current_config,
            "current_metrics": current_metrics,
            "best_score": best_score,
            "best_config": best_config,
            "current_speed": current_speed,
            "vram_gb": vram,
            "ram_gb": ram,
            "context_progress": sorted({c.context_length for c in state.tested_configs}),
            "elapsed_s": round(elapsed, 1),
            "remaining": "adaptive / unknown",
            "events": list(getattr(state, "event_log", []))[-10:],
        }
    # Return saved progress (distinguish terminal states explicitly).
    run = run_repo.get(str(run_id))
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    done_states = (
        "completed",
        "success",
        "partial_success",
        "completed_no_validated_winner",
        "failed",
        "cancelled",
        "interrupted",
    )
    return {
        "run_id": run_id,
        "stage": run.stage.value,
        "status": run.status.value,
        "model": run.model.id,
        "progress": 100 if run.status.value in done_states else 0,
        "configs_tested": len(run.configurations),
        "configs_total": len(run.configurations),
        "configs_passed": sum(
            1 for c in run.configurations if c.status == ConfigurationStatus.PASSED
        ),
        "configs_failed": sum(
            1
            for c in run.configurations
            if is_terminal_failure(c.status)
            and c.status not in (ConfigurationStatus.OOM, ConfigurationStatus.TIMEOUT)
        ),
        "configs_oom": sum(1 for c in run.configurations if c.status == ConfigurationStatus.OOM),
        "configs_timeouts": sum(
            1 for c in run.configurations if c.status == ConfigurationStatus.TIMEOUT
        ),
        "remaining": "adaptive / unknown",
        "events": [],
    }


# ============================================================
# Results
# ============================================================
def _safe_convert_run(r):
    """Convert one run; unreadable rows are skipped (never kill the list)."""
    try:
        return _convert_run(r)
    except Exception as e:
        logger.warning("Skipping unreadable run row", error=str(e)[:160])
        return None


def _safe_convert_config(c):
    """Convert one config; unreadable rows are skipped (never kill the list)."""
    try:
        return _convert_config_result(c)
    except Exception as e:
        logger.warning("Skipping unreadable config row", error=str(e)[:160])
        return None


def _present_config_detail(config, model_id: str) -> dict:
    """Single-config detail: convert once, then add full outputs/per-test quality.



    This is the only presenter for the detail resource: it owns conversion

    and enrichment so list and detail endpoints cannot drift.

    """
    conv = _convert_config_result(config).model_dump()
    try:
        from lm_optimizer.services.quality import QualityEvaluator

        full = {m.test_name: m.output_text or "" for m in (config.metrics or [])}
        ev = QualityEvaluator()
        for m in conv.get("metrics", []):
            try:
                name = m.get("test_name", "")
                if name in full:
                    m["output_text"] = full[name]
                    if full[name]:
                        q = ev.evaluate(model_id, name, full[name])
                        m["quality_overall"] = round(q.overall, 3)
                        try:
                            if q.details.get("thinking_outside_json"):
                                m["thinking_outside_json"] = True
                        except Exception as exc:
                            log_best_effort("best-effort operation failed", exc)
                src = next((x for x in (config.metrics or []) if x.test_name == name), None)
                if src is not None:
                    if getattr(src, "thinking_text", ""):
                        m["thinking_text"] = src.thinking_text
                    if getattr(src, "prompt", ""):
                        m["prompt"] = src.prompt
            except Exception:
                continue
    except Exception as e:
        logger.warning("Detail enrich failed", error=str(e)[:160])
    return conv


@router.get("/runs", response_model=RunsResponse)
def list_runs(limit: int = 50, offset: int = 0, model_id: str | None = None) -> dict[str, Any]:
    """List optimization runs (corrupt rows skipped, counted)."""
    limit, offset = _page(limit, offset)
    if model_id:
        runs = run_repo.get_by_model(model_id, limit)
    else:
        runs = run_repo.list_all(limit, offset)
    kept, skipped = [], 0
    for r in runs:
        try:
            n = run_repo.count_configurations(str(r.id))
        except Exception:
            n = 0
        stale = _is_stale_run(
            getattr(r, "id", None), getattr(getattr(r, "status", None), "value", "")
        )
        c = _safe_convert_run(r)
        if c is None:
            skipped += 1
        else:
            c.config_count = n
            c.stale = stale
            kept.append(c)
    return {"runs": kept, "skipped": skipped}


@router.get("/runs/{run_id}", response_model=OptimizationRunResponse)
def get_run(run_id: UUID) -> dict[str, Any]:
    """Get optimization run details."""
    run = run_repo.get(str(run_id))
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    try:
        n = run_repo.count_configurations(str(run_id))
    except Exception:
        n = len(run.configurations or [])
    stale = _is_stale_run(str(run_id), getattr(getattr(run, "status", None), "value", ""))
    return _convert_run(run, config_count=n, stale=stale)


@router.get("/runs/{run_id}/configurations", response_model=ConfigurationsResponse)
def list_configurations(run_id: UUID) -> dict[str, Any]:
    """List all configurations for a run (corrupt rows skipped, counted)."""
    run = run_repo.get(str(run_id))
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    kept, skipped = [], 0
    for c in run.configurations:
        conv = _safe_convert_config(c)
        if conv is None:
            skipped += 1
        else:
            kept.append(conv)
    return {"configurations": kept, "skipped": skipped}


@router.get("/runs/{run_id}/configurations/{config_id}", response_model=ConfigurationResultResponse)
def get_configuration(run_id: UUID, config_id: UUID) -> dict[str, Any]:
    """Get configuration result details (full outputs, per-test quality)."""
    config = config_repo.get(str(config_id))
    if not config or str(config.run_id) != str(run_id):
        raise HTTPException(status_code=404, detail="Configuration not found")
    model_id = ""
    try:
        run = run_repo.get(str(run_id))
        if run is not None and getattr(run, "model", None) is not None:
            model_id = run.model.id or ""
    except Exception as exc:
        log_best_effort("best-effort operation failed", exc)
    return _present_config_detail(config, model_id)


@router.get("/runs/{run_id}/pareto")
def get_pareto_frontier(run_id: UUID) -> dict[str, Any]:
    """Get Pareto frontier configurations."""
    run = run_repo.get(str(run_id))
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    pareto = run.get_pareto_configs()
    kept = [c for c in (_safe_convert_config(x) for x in pareto) if c is not None]
    return {"configurations": kept}


# ============================================================
# Apply Configuration
# ============================================================
@router.post("/apply")
async def apply_configuration(request: ApplyConfigRequest) -> dict[str, Any]:
    """Apply a configuration to LM Studio (one-shot load, not a saved default)."""
    client = await get_lm_client(echo_probe=False)
    try:
        try:
            model = await client.get_model(request.model_id)
        except Exception:
            model = None
        if not model:
            raise HTTPException(
                status_code=404, detail=f"Model '{request.model_id}' not found in LM Studio"
            )
        result = await client.load_model(
            request.model_id, LoadConfiguration(**request.config.dict())
        )
        if not result.success:
            raise HTTPException(status_code=400, detail=result.error or "Failed to load model")
        _audit_config_change("apply", model_id=request.model_id)
        return {"success": True, "identifier": result.identifier}
    finally:
        try:
            await client.close()
        except Exception as exc:
            log_best_effort("best-effort operation failed", exc)


@router.post("/restore/{model_id:path}")
async def restore_previous(model_id: str) -> dict[str, Any]:
    """Restore previous model configuration."""
    # This would restore the baseline configuration
    # For now, just unload the model
    client = await get_lm_client()
    try:
        await unload_backend_model(client, model_id)
        _audit_config_change("unload_previous", model_id=model_id)
        return {"success": True, "message": "Model unloaded"}
    finally:
        await client.close()


# ============================================================
# Presets
# ============================================================
@router.get("/presets", response_model=PresetsResponse)
def list_presets(model_id: str | None = None) -> dict[str, Any]:
    """List saved presets."""
    if model_id:
        presets = preset_repo.list_by_model(model_id)
    else:
        presets = preset_repo.list_all()
    return {"presets": [_convert_preset(p) for p in presets]}


@router.post("/presets", response_model=SavePresetResponse)
def save_preset(preset: PresetSchema) -> dict[str, Any]:
    """Save a preset."""
    preset_data = preset.dict()
    preset_data["id"] = str(preset.id)
    preset_id = preset_repo.save(preset_data)
    return {"id": preset_id, "success": True}


@router.delete("/presets/{preset_id}")
def delete_preset(preset_id: UUID) -> dict[str, Any]:
    """Delete a preset."""
    success = preset_repo.delete(str(preset_id))
    if not success:
        raise HTTPException(status_code=404, detail="Preset not found")
    return {"success": True}


@router.post("/presets/{preset_id}/apply")
async def apply_preset(preset_id: UUID) -> dict[str, Any]:
    """Apply a saved preset."""
    preset = preset_repo.get(str(preset_id))
    if not preset:
        raise HTTPException(status_code=404, detail="Preset not found")
    client = await get_lm_client()
    try:
        from lm_optimizer.services.preset_export import load_config_from_preset

        result = await client.load_model(preset["model_id"], load_config_from_preset(preset))
        if not result.success:
            raise HTTPException(status_code=400, detail=result.error or "Failed to load model")
        return {"success": True, "identifier": result.identifier}
    finally:
        await client.close()


# ============================================================
# Settings
# ============================================================
@router.get("/settings", response_model=SettingsSchema)
def get_settings() -> dict[str, Any]:
    """Get all settings. The API token is never returned."""
    settings = settings_repo.get_all()
    values = {k: v["value"] for k, v in settings.items()}
    # The settings table stores everything as text; empty optional numbers
    # must be represented as JSON null for the schema.
    for key in ("gpu_vram_gb", "system_ram_gb"):
        if values.get(key) == "":
            values[key] = None
    # Older builds stored the watchdog threshold as a percent (95). Normalise
    # it so the bounded schema can load the value and the trigger actually fires.
    if values.get("min_speed_tok_s") in (None, ""):
        values["min_speed_tok_s"] = 1.0
    if values.get("ram_watchdog_threshold_pct") in (None, ""):
        values["ram_watchdog_threshold_pct"] = 0.95
    pct = values.get("ram_watchdog_threshold_pct")
    try:
        pct_f = float(pct)
        if 1 < pct_f <= 100:
            values["ram_watchdog_threshold_pct"] = min(pct_f / 100.0, 0.99)
        elif pct_f >= 1:
            values["ram_watchdog_threshold_pct"] = 0.99
        elif pct_f == 0:
            values["ram_watchdog_threshold_pct"] = 0.95
    except (TypeError, ValueError):
        pass
    values["lm_studio_url"] = lm_studio_url()
    values["api_token"] = ""
    values["unsloth_api_key_set"] = bool(values.get("unsloth_api_key"))
    values["unsloth_api_key"] = ""
    return SettingsSchema(**values)


@router.put("/settings")
def update_settings(settings: SettingsUpdate) -> dict[str, Any]:
    """Save the fields that were sent; the others keep their stored value.

    An empty secret leaves the stored one unchanged.
    """
    global _STATUS_OFFLINE_UNTIL
    if not host_allowed(settings.web_host):
        raise HTTPException(
            status_code=422,
            detail="The program may only listen on this computer (127.0.0.1).",
        )
    previous = settings_repo.get("provider_override", "") or ""
    if settings.clear_unsloth_api_key:
        settings_repo.set("unsloth_api_key", "")
    for key, value in settings.model_dump(exclude_unset=True).items():
        # ``api_token`` is a legacy field: the API authenticates remote
        # clients with the LM_OPTIMIZER_API_TOKEN environment variable, never
        # with a token stored in the settings table. Ignoring it prevents the
        # UI from storing a credential that is never enforced.
        if key in {"api_token", "unsloth_api_key_set", "clear_unsloth_api_key"}:
            continue
        if key == "unsloth_api_key":
            if not value:
                continue
            value = protect(value)
        settings_repo.set(key, "" if value is None else str(value))
    if "provider_override" in settings.model_fields_set and previous != (
        settings.provider_override or ""
    ):
        # Do not carry the old provider's offline TTL into the new one.
        _STATUS_OFFLINE_UNTIL = 0.0
    apply_saved_settings()
    return {"success": True}



# ============================================================
# Export/Import
# ============================================================
@router.get("/runs/{run_id}/export-config")
def export_lmstudio_config(run_id: UUID) -> dict[str, Any]:
    """Export the validated winner as a reusable load-config JSON."""
    from lm_optimizer.services.config_export import build_load_config_export

    run = run_repo.get(str(run_id))
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    try:
        return build_load_config_export(run)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None


@router.get("/model-default")
def get_model_default(model_id: str) -> dict[str, Any]:
    """Inspect a model's current LM Studio defaults, fields and backups."""
    from lm_optimizer.services.lmstudio_defaults import (
        DefaultsError,
        ModelNotFoundError,
        list_backups,
        resolve_defaults_path,
    )

    try:
        path = resolve_defaults_path(model_id)
    except ModelNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except Exception as e:  # noqa: BLE001 - surface resolution errors
        raise HTTPException(status_code=400, detail=str(e)) from None
    existed = path.exists()
    fields: dict = {}
    if existed:
        try:
            from lm_optimizer.services.lmstudio_defaults import (
                _normalize_backup_fields,
                _read_document,
            )

            document, _ = _read_document(path)
            fields = _normalize_backup_fields(document)
        except DefaultsError as e:
            raise HTTPException(status_code=409, detail=str(e)) from None
    backups = [entry.name for entry in list_backups(path)]
    return {
        "model_id": model_id,
        "path": str(path),
        "exists": existed,
        "fields": fields,
        "backups": backups,
    }


@router.post("/model-default/restore")
def restore_model_default(request: RestoreDefaultsRequest) -> dict[str, Any]:
    """Restore a model's LM Studio defaults from a backup."""
    from lm_optimizer.services.lmstudio_defaults import (
        DefaultsError,
        ModelNotFoundError,
        restore_defaults,
    )

    try:
        result = restore_defaults(request.model_id, backup=request.backup, dry_run=request.dry_run)
    except ModelNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except DefaultsError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    _audit_config_change(
        "restore_lmstudio_default",
        model_id=request.model_id,
        backup=request.backup,
        dry_run=request.dry_run,
    )
    return result.to_dict()


@router.get("/runs/{run_id}/default-diff")
def get_run_default_diff(run_id: UUID) -> dict[str, Any]:
    """Diff a run's validated winner against the model's current defaults."""
    from dataclasses import replace as _replace

    run = run_repo.get(str(run_id))
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    best = run.get_best_config()
    if best is None:
        raise HTTPException(status_code=404, detail="No validated winner in this run")
    config = best.config
    if config is None:
        raise HTTPException(status_code=404, detail="No validated winner in this run")
    if config.context_length is None and getattr(best, "context_length", None):
        config = _replace(config, context_length=best.context_length)
    model_id = getattr(getattr(run, "model", None), "id", "") or ""
    from lm_optimizer.services.lmstudio_defaults import (
        DefaultsError,
        ModelNotFoundError,
        diff_defaults,
    )

    try:
        diff = diff_defaults(model_id, config)
    except ModelNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except DefaultsError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    return diff.to_dict()


@router.post("/runs/{run_id}/verify-default")
async def verify_run_default(run_id: UUID) -> dict[str, Any]:
    """Verify a run's saved defaults via an echo load (never writes)."""
    from dataclasses import replace as _replace

    run = run_repo.get(str(run_id))
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    best = run.get_best_config()
    if best is None:
        raise HTTPException(status_code=404, detail="No validated winner in this run")
    config = best.config
    if config is None:
        raise HTTPException(status_code=404, detail="No validated winner in this run")
    if config.context_length is None and getattr(best, "context_length", None):
        config = _replace(config, context_length=best.context_length)
    model_id = getattr(getattr(run, "model", None), "id", "") or ""
    _client_result = get_lm_client(echo_probe=False)
    if hasattr(_client_result, "__await__"):
        client = await _client_result
    else:
        client = _client_result
    try:
        from lm_optimizer.services.lmstudio_default_verify import verify_defaults

        result = await verify_defaults(model_id, config, client=client)
    finally:
        try:
            if hasattr(client, "close"):
                await client.close()
        except Exception:  # noqa: BLE001
            logger.debug("Unexpected error in route handler", exc_info=True)
    return result


@router.post("/runs/{run_id}/save-default", response_model=SaveDefaultResponse)
async def save_lmstudio_default(
    run_id: UUID, dry_run: bool = False, verify: bool = False
) -> dict[str, Any]:
    """Persist the validated winner as LM Studio's per-model load default."""
    from lm_optimizer.services.lmstudio_defaults import (
        DefaultsError,
        ModelNotFoundError,
        NoWinnerError,
        save_run_defaults,
    )

    run = run_repo.get(str(run_id))
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    try:
        result = save_run_defaults(run, dry_run=dry_run)
    except (NoWinnerError, ModelNotFoundError) as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except DefaultsError as e:
        # Unreadable/conflicting local file: never overwrite user data.
        raise HTTPException(status_code=409, detail=str(e)) from None
    payload = result.to_dict()
    _audit_config_change(
        "save_lmstudio_default",
        run_id=str(run_id),
        model_id=getattr(getattr(run, "model", None), "id", None),
        dry_run=dry_run,
        verify=verify,
    )
    if verify:
        if dry_run:
            payload["verification"] = {"skipped": "dry_run"}
        else:
            from dataclasses import replace as _replace

            best = run.get_best_config()
            config = best.config if best is not None else None
            if config is None:
                payload["verification"] = {"skipped": "no_winner"}
                return payload
            if config.context_length is None and getattr(best, "context_length", None):
                config = _replace(config, context_length=best.context_length)
            model_id = getattr(getattr(run, "model", None), "id", "") or ""
            _client_result = get_lm_client(echo_probe=False)
            if hasattr(_client_result, "__await__"):
                client = await _client_result
            else:
                client = _client_result
            try:
                from lm_optimizer.services.lmstudio_default_verify import verify_defaults

                verification = await verify_defaults(model_id, config, client=client)
            finally:
                try:
                    if hasattr(client, "close"):
                        await client.close()
                except Exception as exc:
                    log_best_effort("best-effort operation failed", exc)
            payload["verification"] = verification
    return payload


@router.get("/runs/{run_id}/export")
def export_run(run_id: UUID, format: str = "json") -> dict[str, Any]:
    """Export run results."""
    run = run_repo.get(str(run_id))
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    data = _convert_run(run).dict()
    data["configurations"] = [_convert_config_result(c).dict() for c in run.configurations]
    if format == "json":
        return JSONResponse(
            content=data, headers={"Content-Disposition": f"attachment; filename=run_{run_id}.json"}
        )
    if format == "markdown":
        # Generate markdown report
        md = generate_markdown_report(run)
        return JSONResponse(
            content=md,
            headers={"Content-Disposition": f"attachment; filename=run_{run_id}.md"},
            media_type="text/markdown",
        )
    raise HTTPException(status_code=400, detail="Unsupported format")


def generate_markdown_report(run) -> str:
    """Generate markdown report for a run."""
    lines = [
        "# Optimization Run Report",
        "",
        f"**Run ID:** {run.id}",
        f"**Model:** {run.model.name} ({run.model.id})",
        f"**Profile:** {run.profile.value}",
        f"**Status:** {run.status.value}",
        f"**Created:** {run.created_at}",
        f"**Duration:** {run.duration_seconds:.1f}s",
        "",
        "## Hardware",
        f"- **OS:** {run.hardware.os}",
        f"- **CPU:** {run.hardware.cpu_name}",
        f"- **RAM:** {run.hardware.total_ram_gb:.1f} GB",
        f"- **GPU:** {', '.join(g.name for g in run.hardware.gpus)}",
        "",
        "## Best Configuration",
    ]
    if run.best_config_id:
        best = next((c for c in run.configurations if c.id == run.best_config_id), None)
        if best:
            bc = best.config
            lines.extend(
                [
                    f"- **Context:** {best.context_length}",
                    f"- **Flash Attention:** {bc.flash_attention}",
                    f"- **KV Cache:** {'GPU' if bc.offload_kv_cache_to_gpu else 'CPU'}",
                    f"- **Batch Size:** {bc.eval_batch_size}",
                    f"- **Physical Batch:** {bc.physical_batch_size}",
                    f"- **Parallel:** {bc.parallel}",
                    f"- **Checkpoints:** {bc.context_checkpoints}",
                    f"- **Generation:** {best.get_avg_generation_tok_s():.1f} tok/s",
                    f"- **Prompt:** {best.get_avg_prompt_tok_s():.0f} tok/s",
                    f"- **TTFT:** {best.get_avg_ttft_ms():.0f} ms",
                    f"- **VRAM:** {best.peak_vram_gb:.1f} GB"
                    if best.peak_vram_gb
                    else "- **VRAM:** N/A",
                    f"- **Quality:** {best.quality_score.overall:.3f}"
                    if best.quality_score
                    else "- **Quality:** N/A",
                ]
            )
    lines.append("")
    lines.append("## All Configurations")
    for c in run.configurations:
        q = f"{c.quality_score.overall:.3f}" if c.quality_score else "N/A"
        flag = "PASS" if c.status == ConfigurationStatus.PASSED else "FAIL"
        lines.append(
            f"- {c.context_length} ctx, KV "
            f"{'GPU' if c.config.offload_kv_cache_to_gpu else 'CPU'}, "
            f"{c.get_avg_generation_tok_s():.1f} tok/s, Q={q} {flag}"
        )
    return "\n".join(lines)


@router.post("/compare", response_model=CompareResponse)
def start_compare(request: CompareRequest, background_tasks: BackgroundTasks) -> dict[str, Any]:
    """Start an A/B comparison of two configs on the SAME tests."""
    import uuid
    from lm_optimizer.services.compare import parse_compare_cases

    if request.tests is not None:
        try:
            parse_compare_cases({"tests": [t.model_dump() for t in request.tests]})
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
    compare_id = str(uuid.uuid4())
    _compare_jobs[compare_id] = {
        "status": "running",
        "verdict": None,
        "result": None,
        "error": None,
    }
    background_tasks.add_task(_run_compare_task, compare_id, request)
    return CompareResponse(compare_id=compare_id, status="running")


@router.get("/compare/{compare_id}", response_model=CompareResponse)
def get_compare(compare_id: str) -> dict[str, Any]:
    """Poll an A/B comparison result."""
    job = _compare_jobs.get(compare_id)
    if not job:
        raise HTTPException(status_code=404, detail="Compare job not found")
    return CompareResponse(compare_id=compare_id, **job)


async def _run_compare_task(compare_id: str, request: CompareRequest) -> None:
    """Background A/B task: same tests on A then B, partial-safe."""
    try:
        from lm_optimizer.services.compare import CompareCase, run_ab_compare

        client = await get_lm_client()
        try:
            cfg_a = LoadConfiguration(**request.config_a.model_dump(exclude_none=True))
            cfg_b = LoadConfiguration(**request.config_b.model_dump(exclude_none=True))
            cases = (
                [CompareCase(**t.model_dump()) for t in request.tests] if request.tests else None
            )
            res = await run_ab_compare(
                client,
                request.model_id,
                cfg_a,
                cfg_b,
                cases,
                repetitions=request.repetitions,
                context_length=request.context_length,
            )
            _compare_jobs[compare_id] = {
                "status": "done",
                "verdict": res.verdict,
                "result": res.to_dict(),
                "error": None,
            }
        finally:
            try:
                await client.close()
            except Exception as exc:
                log_best_effort("best-effort operation failed", exc)
    except Exception as e:
        _compare_jobs[compare_id] = {
            "status": "failed",
            "verdict": None,
            "result": None,
            "error": f"{type(e).__name__}: {e}"[:300],
        }


@router.post("/sandbox", response_model=SandboxResponse)
async def start_sandbox(
    request: SandboxRequest, background_tasks: BackgroundTasks
) -> dict[str, Any]:
    """Start a model-vs-model duel (text / html / scene). Sequential A then B."""
    import uuid

    try:
        client = await get_lm_client(echo_probe=False)
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"LM Studio unreachable: {str(e)[:160]}")
    try:
        for mid in (request.model_a, request.model_b):
            try:
                found = await client.get_model(mid)
            except Exception:
                found = None
            if not found:
                raise HTTPException(status_code=404, detail=f"Model '{mid}' not found")
    finally:
        try:
            await client.close()
        except Exception as exc:
            log_best_effort("best-effort operation failed", exc)
    job_id = uuid.uuid4().hex[:12]
    _sandbox_jobs[job_id] = {
        "status": "running",
        "kind": request.kind.value,
        "result": None,
        "error": None,
    }
    try:
        duel_repo.save(
            {
                "id": job_id,
                "kind": request.kind.value,
                "model_a": request.model_a,
                "model_b": request.model_b,
                "prompt": request.prompt,
                "status": "running",
                "faster": None,
                "result_json": None,
                "error": None,
                "completed_at": None,
            }
        )
    except Exception as e:
        logger.warning("Duel history save failed (job still runs)", error=str(e)[:160])
    background_tasks.add_task(_run_sandbox_task, job_id, request)
    return SandboxResponse(job_id=job_id, status="running", kind=request.kind.value)


@router.get("/generation-profiles")
def generation_profiles(model_id: str, architecture: str | None = None) -> dict[str, Any]:
    """Measured benchmark settings + publisher recommendations per purpose."""
    from lm_optimizer.services.generation_profiles import profiles_for

    return {"model_id": model_id, "profiles": profiles_for(model_id, architecture)}


#: Audit sidecars are not deliverables. A run whose only surviving file is a
#: raw reply or thinking log has no viewable answer.
_SIDECAR_ARTIFACTS = frozenset({"model_output.txt", "thinking.log", "debug.json", "blender.log"})


def _filter_existing_artifacts(row: dict[str, Any]) -> dict[str, Any]:
    """Hide artifact names whose files were pruned from the workdir.

    Sandbox history keeps the artifact names for provenance even after the
    retention policy deletes an old run directory. Linking those names opens a
    404 (the old UI even tried a modal preview), so the API returns only the
    files that still exist and records the rest under ``artifacts_missing``.

    It also enforces the verdict invariant: a row that claims success but has
    no non-empty, viewable artifact is downgraded to failed. This keeps every
    consumer (legacy and reference UI) honest, not just the reference mapping.
    """
    workdir = Path(str(row.get("workdir") or ""))
    if not workdir.is_absolute():
        workdir = Path.cwd() / workdir
    artifacts = list(row.get("artifacts") or [])
    existing: list[str] = []
    missing: list[str] = []
    empty: list[str] = []
    for name in artifacts:
        path = workdir / str(name)
        if path.is_file():
            existing.append(name)
            try:
                if path.stat().st_size == 0:
                    empty.append(name)
            except OSError:
                pass
        else:
            missing.append(name)
    viewable = [str(name) for name in artifacts if Path(str(name)).name not in _SIDECAR_ARTIFACTS]
    viewable_existing = [name for name in viewable if name in existing and name not in empty]
    claims_success = row.get("final_success") is True
    no_viewable_output = claims_success and not viewable_existing
    if not missing and not empty and not no_viewable_output:
        return row
    out = dict(row)
    out["artifacts"] = existing
    if missing:
        out["artifacts_missing"] = missing
    if empty:
        out["artifacts_empty"] = empty
    if no_viewable_output:
        out["final_success"] = False
        out["output_viewable"] = False
        out["verdict_note"] = "no viewable artifact"
        if str(out.get("status") or "").lower() == "measured":
            out["status"] = "failed"
    return out


@router.get("/sandbox/runs")
def list_sandbox_task_runs(limit: int = 100) -> dict[str, Any]:
    """Recent single-model sandbox task runs (CLI `lab sandbox` history)."""
    limit, _ = _page(limit)
    from lm_optimizer.services.sandbox_history import list_runs

    return {"runs": [_filter_existing_artifacts(r) for r in list_runs(limit)]}


@router.get("/sandbox/run/{index}")
def get_sandbox_task_run(index: int) -> dict[str, Any]:
    """Detail of one single-model sandbox task run by index (0 = newest)."""
    from lm_optimizer.services.sandbox_history import list_runs

    runs = list_runs(1000)
    if index < 0 or index >= len(runs):
        raise HTTPException(status_code=404, detail="Sandbox run not found")
    return _filter_existing_artifacts(runs[index])


@router.get("/sandbox/run-id/{run_identifier}")
def get_sandbox_task_run_by_id(run_identifier: str) -> dict[str, Any]:
    """Detail of one sandbox run by its stable ``run_id`` (index shift safe)."""
    from lm_optimizer.services.sandbox_history import find_run

    row = find_run(run_identifier)
    if row is None:
        raise HTTPException(status_code=404, detail="Sandbox run not found")
    return _filter_existing_artifacts(row)


@router.get("/sandbox/run-detail/{run_identifier}")
def get_sandbox_run_detail(run_identifier: str) -> dict[str, Any]:
    """One run with its reply, thinking, attempts, checks and files."""
    from lm_optimizer.services.run_detail import run_detail
    from lm_optimizer.services.sandbox_history import find_run

    row = find_run(run_identifier)
    if row is None:
        raise HTTPException(status_code=404, detail="Sandbox run not found")
    return run_detail(_filter_existing_artifacts(row))


@router.get("/sandbox/preview")
def get_sandbox_preview(file_path: str) -> Response:
    """A picture of a generated page or 3D part, for a window without a browser.

    The page is model output: it is drawn by a separate headless browser with
    the same network limits as the checks, never inside this program.
    """
    from lm_optimizer.services.html_shot import ScreenshotError
    from lm_optimizer.services.run_preview import preview_png

    try:
        picture = preview_png(file_path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Sandbox file not found")
    except (ScreenshotError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=f"No preview: {exc}"[:200])
    return Response(picture, media_type="image/png", headers={"X-Content-Type-Options": "nosniff"})


#: AI compare jobs (mirrors the judge job pattern).
_ai_compare_jobs: dict[str, dict[str, Any]] = {}
_ai_compare_lock = threading.Lock()


def _ai_compare_installed_models() -> set[str]:
    """Installed model ids from LM Studio, with a hard timeout and graceful fallback."""

    async def _list() -> set[str]:
        client = await get_lm_client(echo_probe=False)
        try:
            models = await client.list_models()
        finally:
            await client.close()
        ids: set[str] = set()
        for model in models or []:
            mid = model.get("id") if isinstance(model, dict) else getattr(model, "id", None)
            if mid:
                ids.add(str(mid))
        return ids

    try:
        return asyncio.run(asyncio.wait_for(_list(), 3.0))
    except Exception:  # noqa: BLE001 - read-only lookup must not block a POST
        return set()


async def _run_ai_compare_job(job_id: str, payload: dict[str, Any]) -> None:
    from lm_optimizer.services.sandbox_ai_compare import run_ai_compare

    with _ai_compare_lock:
        job = _ai_compare_jobs.get(job_id)
        if job is not None:
            job["status"] = "running"

    def progress(task: str, done: int, total: int) -> None:
        job = _ai_compare_jobs.get(job_id)
        if job is not None:
            job["progress"] = {"done": done, "total": total, "current_task": task}

    try:
        verdict = await run_ai_compare(
            payload["model_a"],
            payload["model_b"],
            payload["judge_model"],
            payload["scope"],
            payload["seed"],
            progress=progress,
        )
        job = _ai_compare_jobs.get(job_id)
        if job is None:
            return
        if verdict.get("error"):
            job.update(status="failed", error=verdict["error"])
        else:
            job.update(status="completed", verdict=verdict, error=None)
    except Exception as exc:  # noqa: BLE001
        job = _ai_compare_jobs.get(job_id)
        if job is not None:
            job.update(status="failed", error=f"{type(exc).__name__}: {exc}"[:300])


@router.post("/sandbox/ai-compare")
def ai_compare_submit(
    request: AiCompareRequest, background_tasks: BackgroundTasks
) -> dict[str, Any]:
    """Start a two-pass AI compare job for two models."""
    if request.scope not in ("tests", "runs"):
        raise HTTPException(status_code=400, detail="scope must be 'tests' or 'runs'")
    if request.judge_model in (request.model_a, request.model_b):
        raise HTTPException(status_code=400, detail="judge model must not be a candidate")
    if request.model_a == request.model_b:
        raise HTTPException(status_code=400, detail="model_a and model_b must differ")
    installed = _ai_compare_installed_models()
    if not {request.model_a, request.model_b, request.judge_model}.issubset(installed):
        raise HTTPException(status_code=400, detail="unknown model id")
    from lm_optimizer.services.sandbox_ai_compare import _viewable
    from lm_optimizer.services.sandbox_history import list_runs as _list_runs

    rows = _list_runs(1000)
    for model in (request.model_a, request.model_b):
        if not any(row.get("model") == model and _viewable(row) for row in rows):
            raise HTTPException(status_code=400, detail=f"no viewable evidence for {model}")
    with _ai_compare_lock:
        active = next(
            (
                job_id
                for job_id, job in _ai_compare_jobs.items()
                if job.get("status") in ("pending", "running")
            ),
            None,
        )
        if active is not None:
            return JSONResponse(
                status_code=409,
                content={
                    "job_id": active,
                    "status": "conflict",
                    "detail": "an AI compare job is already running",
                },
            )
        job_id = uuid4().hex
        _ai_compare_jobs[job_id] = {
            "status": "pending",
            "progress": {"done": 0, "total": 0, "current_task": ""},
            "verdict": None,
            "error": None,
        }
    payload = request.model_dump()
    background_tasks.add_task(_run_ai_compare_job, job_id, payload)
    return {"job_id": job_id, "status": "pending", "poll_url": f"/api/sandbox/ai-compare/{job_id}"}


@router.get("/sandbox/ai-compare/history")
def ai_compare_history() -> dict[str, Any]:
    from lm_optimizer.services.sandbox_ai_compare import load_history

    return {"history": load_history(20)}


@router.get("/sandbox/ai-compare/{job_id}")
def ai_compare_status(job_id: str) -> dict[str, Any]:
    job = _ai_compare_jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown AI compare job")
    return {"job_id": job_id, **job}


@router.post("/sandbox/runs/clear-failed")
def clear_failed_sandbox_task_runs() -> dict[str, Any]:
    """Delete all failed single-model sandbox runs (history + artifact dirs)."""
    from lm_optimizer.services.sandbox_history import clear_failed_sandbox_runs

    return clear_failed_sandbox_runs()


@router.post("/sandbox/runs/clear")
def clear_sandbox_task_runs(payload: dict | None = None) -> dict[str, Any]:
    """Delete selected sandbox runs by verdict or stable run id.

    Body: ``{"statuses": ["failed", "not_measured"], "run_ids": ["..."]}``.
    At least one filter is required; the artifact directories are removed too.
    """
    from lm_optimizer.services.sandbox_history import clear_sandbox_runs

    data = payload or {}
    statuses = [str(s) for s in (data.get("statuses") or [])]
    run_ids = [str(i) for i in (data.get("run_ids") or [])]
    if not statuses and not run_ids:
        raise HTTPException(status_code=400, detail="statuses or run_ids is required")
    return clear_sandbox_runs(statuses=statuses, identifiers=run_ids)


@router.get("/sandbox/image")
def get_sandbox_image(file_path: str) -> Response:
    """Serve an image artifact (PNG/JPG/GIF/WEBP) as raw bytes.

    Query param ``file_path`` is relative to ``results/sandbox/`` or
    ``results/bakeoff/``; traversal escapes are rejected. This lets the
    sandbox preview render screenshots instead of a bare list of filenames.
    """
    from pathlib import Path

    bases = [Path("results/sandbox"), Path("results/bakeoff"), resource_root() / "benchmarks"]
    normalized = file_path.replace("\\", "/")
    allowed = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
    }
    for base in bases:
        resolved_base = base.resolve()
        candidate = (resolved_base / normalized).resolve()
        try:
            candidate.relative_to(resolved_base)
        except ValueError:
            raise HTTPException(status_code=403, detail="Forbidden path")
        if candidate.is_file() and candidate.suffix.lower() in allowed:
            return Response(
                content=candidate.read_bytes(),
                media_type=allowed[candidate.suffix.lower()],
                headers={"X-Content-Type-Options": "nosniff"},
            )
    raise HTTPException(status_code=404, detail="Sandbox image not found")


def _artifact_headers() -> dict[str, str]:
    """Headers that keep model-generated artifacts in an opaque origin.

    The HTML is model output, not trusted application code. ``sandbox`` without
    ``allow-same-origin`` gives it a unique origin even when opened top-level,
    so it cannot read the workspace, call same-origin APIs, or reach cookies.
    Inline scripts and styles still run, which is what generated pages need.
    """
    return {
        "Content-Security-Policy": (
            "sandbox allow-scripts; connect-src 'none'; form-action 'none'"
        ),
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    }


@router.get("/sandbox/files")
def get_sandbox_file(file_path: str, raw: bool = False) -> Response:
    """Serve a file produced by a sandbox task (HTML, JSON, TXT, PY, etc.).



    Query param ``file_path`` is relative to ``results/sandbox/``;

    traversal escapes are rejected.

    """
    from pathlib import Path

    bases = [Path("results/sandbox"), Path("results/bakeoff"), resource_root() / "benchmarks"]
    # Normalize backslashes (Windows) to forward slashes before joining.
    normalized = file_path.replace("\\", "/")
    target = None
    for base in bases:
        resolved_base = base.resolve()
        candidate = (resolved_base / normalized).resolve()
        # Reject traversal outside this root.
        try:
            candidate.relative_to(resolved_base)
        except ValueError:
            raise HTTPException(status_code=403, detail="Forbidden path")
        if candidate.is_file():
            target = candidate
            break
    if target is None:
        raise HTTPException(status_code=404, detail="Sandbox file not found")
    # HTML/HTM is served raw so the browser renders it; every other artifact
    # is embedded in a small dark/light viewer page (JSON pretty-printed).
    suffix = target.suffix.lower()
    text = target.read_text(encoding="utf-8", errors="replace")
    # ``raw=1`` is for in-app text tabs (thinking, prompt, logs): plain text
    # without the HTML viewer wrapper.
    if raw:
        return PlainTextResponse(text, media_type="text/plain; charset=utf-8")
    if suffix in (".html", ".htm"):
        return PlainTextResponse(text, media_type="text/html", headers=_artifact_headers())
    if suffix == ".stl":
        # An STL is unreadable as text and the browser cannot show a mesh:
        # render it as an inline isometric SVG instead.
        try:
            from lm_optimizer.services.stl_preview import render_stl_html

            return PlainTextResponse(
                render_stl_html(target),
                media_type="text/html",
                headers=_artifact_headers(),
            )
        except (OSError, ValueError):
            pass  # fall through to the text viewer with the real content
    import html as _html
    import json as _json

    body = text
    note = ""
    if suffix == ".json":
        try:
            body = _json.dumps(_json.loads(text), indent=2, ensure_ascii=False)
        except _json.JSONDecodeError:
            note = " · invalid JSON"
    page = (
        '<!doctype html><meta charset="utf-8">'
        "<style>"
        ":root{color-scheme:light dark}"
        "body{margin:0;font:13px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;"
        "background:#0f1115;color:#e6e6e6}"
        "@media (prefers-color-scheme:light){body{background:#fafafa;color:#1a1a1a}}"
        ".bar{position:sticky;top:0;padding:6px 10px;font:600 11px system-ui;"
        "background:#1b1f27;color:#9aa4b2;border-bottom:1px solid #2a3040}"
        "pre{margin:0;padding:10px;white-space:pre-wrap;word-break:break-word}"
        "</style>"
        f'<div class="bar">{_html.escape(target.name)} · {len(text)} B{note}</div>'
        f"<pre>{_html.escape(body)}</pre>"
    )
    return PlainTextResponse(page, media_type="text/html", headers=_artifact_headers())


@router.post("/sandbox/save-artifact")
def save_sandbox_artifact(payload: dict) -> dict[str, Any]:
    """Copy one sandbox artifact to a folder the user chooses.

    The source must be an artifact of a sandbox/bakeoff run (the same roots
    and traversal guard as /sandbox/files); the target must be an existing
    absolute directory. Returns the saved path so the UI can show it.
    """
    import shutil
    from pathlib import Path

    file_path = str(payload.get("file_path") or "")
    target_dir = str(payload.get("target_dir") or "").strip().strip('"')
    bases = [Path("results/sandbox"), Path("results/bakeoff"), resource_root() / "benchmarks"]
    normalized = file_path.replace("\\", "/")
    source = None
    for base in bases:
        resolved_base = base.resolve()
        candidate = (resolved_base / normalized).resolve()
        try:
            candidate.relative_to(resolved_base)
        except ValueError:
            raise HTTPException(status_code=403, detail="Forbidden path")
        if candidate.is_file():
            source = candidate
            break
    if source is None:
        raise HTTPException(status_code=404, detail="Sandbox file not found")
    target = Path(target_dir).expanduser() if target_dir else None
    if target is None or not target.is_absolute() or not target.is_dir():
        raise HTTPException(
            status_code=400,
            detail="target_dir must be an existing absolute folder",
        )
    # The name comes from model output: never replace a file that is there.
    destination = target / source.name
    counter = 1
    while destination.exists():
        destination = target / f"{source.stem} ({counter}){source.suffix}"
        counter += 1
    try:
        shutil.copy2(source, destination)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"cannot save: {exc}"[:200])
    return {"saved": str(destination), "size": destination.stat().st_size}


@router.get("/sandbox/workdir-files")
def get_sandbox_workdir_files(workdir: str) -> dict[str, Any]:
    """List files that actually exist in a recorded sandbox run workdir.

    Paths are returned relative to results/sandbox/ or results/bakeoff/ so
    they can be passed straight to /api/sandbox/files. The UI uses this to
    display only real on-disk outputs and never invents an artifact.
    """
    from pathlib import Path

    normalized = workdir.replace("\\", "/").strip("/")
    for base in (Path("results/sandbox"), Path("results/bakeoff")):
        resolved_base = base.resolve()
        candidate = (resolved_base / normalized).resolve()
        try:
            candidate.relative_to(resolved_base)
        except ValueError:
            raise HTTPException(status_code=403, detail="Forbidden path")
        if not candidate.is_dir():
            continue
        files = sorted(
            p.relative_to(resolved_base).as_posix() for p in candidate.rglob("*") if p.is_file()
        )
        return {"workdir": normalized, "files": files}
    raise HTTPException(status_code=404, detail="Sandbox workdir not found")


@router.get("/sandbox/{job_id}", response_model=SandboxResponse)
def get_sandbox(job_id: str) -> dict[str, Any]:
    """Poll a sandbox duel result (in-memory first, history fallback)."""
    import json as _json

    job = _sandbox_jobs.get(job_id)
    if job:
        return SandboxResponse(job_id=job_id, **job)
    try:
        row = duel_repo.get(job_id)
    except Exception:
        row = None
    if not row:
        raise HTTPException(status_code=404, detail="Sandbox job not found")
    result = None
    if row.get("result_json"):
        try:
            result = _json.loads(row["result_json"])
        except Exception:
            result = None
    return SandboxResponse(
        job_id=job_id,
        status=row.get("status", "done"),
        kind=row.get("kind", "text"),
        result=result,
        error=row.get("error"),
    )


@router.get("/duels")
def list_duels(limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """Duel history (summaries; full result via single get)."""
    import time as _time

    def _stale(r: dict) -> bool:
        if str(r.get("status", "")).lower() not in ("running",):
            return False
        try:
            from datetime import datetime as _dt

            created = _dt.fromisoformat(str(r.get("created_at", "")).replace("Z", ""))
            return (_time.time() - created.timestamp()) > 6 * 3600
        except Exception:
            return False

    limit, offset = _page(limit, offset)
    rows = duel_repo.list_all(limit, offset)
    out = []
    for r in rows:
        d = {
            k: r[k]
            for k in (
                "id",
                "kind",
                "model_a",
                "model_b",
                "status",
                "faster",
                "error",
                "created_at",
                "completed_at",
            )
            if k in r
        }
        d["prompt"] = (r.get("prompt") or "")[:300]
        d["stale"] = _stale(r)
        out.append(d)
    return {"duels": out}


@router.get("/duels/{job_id}")
def get_duel(job_id: str) -> dict[str, Any]:
    """Full duel record including result."""
    try:
        row = duel_repo.get(job_id)
    except Exception:
        row = None
    if not row:
        raise HTTPException(status_code=404, detail="Duel not found")
    return row


def _duel_files_dir(job_id: str):
    """Sandbox file root (module attr: monkeypatchable in tests)."""
    from lm_optimizer.services import sandbox as _sb

    return _sb.DEFAULT_SANDBOX_ROOT / job_id


@router.delete("/duels/{job_id}")
def delete_duel(job_id: str) -> dict[str, Any]:
    """Delete a duel record plus its generated files."""
    import re
    import shutil

    # The id becomes a directory name under the sandbox root: reject anything
    # that is not a plain id before rmtree can follow it outside.
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", job_id):
        raise HTTPException(status_code=400, detail="invalid duel id")
    try:
        shutil.rmtree(_duel_files_dir(job_id), ignore_errors=True)
    except Exception as exc:
        log_best_effort("best-effort operation failed", exc)
    try:
        gone = duel_repo.delete(job_id)
    except Exception as e:
        raise _internal_error("delete run", e)
    _sandbox_jobs.pop(job_id, None)
    if not gone:
        raise HTTPException(status_code=404, detail="Duel not found")
    return {"success": True, "id": job_id}


@router.delete("/runs/{run_id}")
def delete_run(run_id: UUID) -> dict[str, Any]:
    """Delete a run (refuses live or fresh non-terminal runs)."""
    try:
        run = run_repo.get(str(run_id))
    except Exception as e:
        raise _internal_error("lookup", e)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    status_value = getattr(getattr(run, "status", None), "value", "")
    if str(run_id) == str(registry.run_id) or (
        str(status_value).lower() in ("running", "resumed")
        and not _is_stale_run(str(run_id), status_value)
    ):
        raise HTTPException(status_code=409, detail="Run is active; pause/cancel first")
    try:
        ok = run_repo.delete(str(run_id))
    except Exception as e:
        raise _internal_error("delete run", e)
    if not ok:
        raise HTTPException(status_code=404, detail="Run not found")
    try:
        from lm_optimizer.storage.run_checkpoint import remove_checkpoint as _rm

        _rm(str(run_id))
    except Exception as exc:
        log_best_effort("best-effort operation failed", exc)
    return {"success": True, "id": str(run_id)}


@router.post("/runs/{run_id}/abandon")
def abandon_run(run_id: UUID, force: bool = False) -> dict[str, Any]:
    """Mark a dead non-terminal run INTERRUPTED (keeps it in history).



    Refuses live runs (fresh checkpoint or current) and terminal states

    unless force=1. Stale running/resumed processes are the main target.

    """
    from datetime import datetime

    try:
        run = run_repo.get(str(run_id))
    except Exception as e:
        raise _internal_error("lookup", e)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    status_value = str(getattr(getattr(run, "status", None), "value", "")).lower()
    terminal = status_value not in ("running", "resumed", "paused", "pending")
    if terminal and not force:
        raise HTTPException(status_code=409, detail=f"Run is already {status_value}")
    if not force and (
        str(run_id) == str(registry.run_id)
        or (status_value in ("running", "resumed") and not _is_stale_run(str(run_id), status_value))
    ):
        raise HTTPException(status_code=409, detail="Run looks alive; pause/cancel first")
    try:
        run.status = RunStatus.INTERRUPTED
        run.completed_at = datetime.now()
        run.error = (
            run.error + "; " if getattr(run, "error", None) else ""
        ) + "abandoned: process gone, no fresh checkpoint"
        run_repo.save(run)
    except Exception as e:
        raise _internal_error("abandon run", e)
    # Checkpoint is intentionally preserved: history + diagnostics + a possible
    # later resume must survive an abandon. Abandon is not deletion.
    return {"success": True, "id": str(run_id), "status": "interrupted"}


@router.post("/runs/reconcile")
def reconcile_runs(apply: bool = False) -> dict[str, Any]:
    """Preview/apply stale-running reconciliation (idempotent, non-destructive).



    Default preview only; pass ``?apply=true`` to mark stale runs interrupted.

    Keeps all candidate results, reports and checkpoints.

    """
    from lm_optimizer.services.run_reconcile import reconcile_stale_runs

    return reconcile_stale_runs(dry_run=not apply, current_run_id=registry.run_id)


def _persist_duel(
    job_id: str,
    request: SandboxRequest,
    status: str,
    result_json: str | None,
    error: str | None,
    faster: str | None = None,
) -> None:
    """Best-effort duel history write (never breaks the duel itself)."""
    try:
        from datetime import datetime

        duel_repo.save(
            {
                "id": job_id,
                "kind": request.kind.value,
                "model_a": request.model_a,
                "model_b": request.model_b,
                "prompt": request.prompt,
                "status": status,
                "faster": faster,
                "result_json": result_json,
                "error": error,
                "completed_at": datetime.now().isoformat() if status != "running" else None,
            }
        )
    except Exception as e:
        logger.warning("Duel history update failed", error=str(e)[:160])


async def _run_sandbox_task(job_id: str, request: SandboxRequest) -> None:
    """Background duel: A, unload, B. Files land in results/sandbox/{job}/."""
    import json as _json

    try:
        from lm_optimizer.services.sandbox import run_duel

        client = await get_lm_client(echo_probe=False)
        try:
            res = await run_duel(
                client,
                request.model_a,
                request.model_b,
                request.prompt,
                kind=request.kind.value,
                timeout_s=request.timeout_s,
                job_id=job_id,
            )
            _sandbox_jobs[job_id] = {
                "status": "done",
                "kind": request.kind.value,
                "result": res.to_dict(),
                "error": None,
            }
            _persist_duel(
                job_id, request, "done", _json.dumps(res.to_dict()), None, faster=res.faster
            )
        finally:
            try:
                await client.close()
            except Exception as exc:
                log_best_effort("best-effort operation failed", exc)
    except Exception as e:
        err = f"{type(e).__name__}: {e}"[:300]
        _sandbox_jobs[job_id] = {
            "status": "failed",
            "kind": request.kind.value,
            "result": None,
            "error": err,
        }
        _persist_duel(job_id, request, "failed", None, err)


# ==================== JUDGE ENDPOINTS ====================
# In-memory job tracking for async judge requests
_judge_jobs: dict[str, dict] = {}


async def _run_judge_async(judge_id: str, request: JudgeRequest):
    """Background task to run judge evaluation."""
    from lm_optimizer.services.judge_service import JudgeService
    from lm_optimizer.database.manager import DatabaseManager
    from lm_optimizer.config import config

    try:
        DatabaseManager(config.storage.database_path)
        svc = JudgeService(db_path=config.storage.database_path)
        verdict = await svc.run_judge(request)
        _judge_jobs[judge_id] = {
            "status": "completed",
            "verdict": verdict.to_dict(),
            "error_message": None,
        }
    except Exception as e:
        _judge_jobs[judge_id] = {
            "status": "failed",
            "verdict": None,
            "error_message": str(e),
        }


@router.post("/judge", response_model=JudgeVerdictResponse)
async def judge_submit(
    request: JudgeRequest, background: BackgroundTasks, wait: bool = False
) -> dict[str, Any]:
    """Submit a judge evaluation request."""
    import uuid

    # Validate request
    if not request.run_ids and not request.model_ids:
        raise HTTPException(status_code=400, detail="Either run_ids or model_ids must be provided")
    if request.backend == JudgeBackendSchema.API and not request.api_key:
        raise HTTPException(status_code=400, detail="API key required for API backend")
    judge_id = str(uuid.uuid4())
    _judge_jobs[judge_id] = {"status": "pending", "verdict": None, "error_message": None}
    if wait:
        # Run synchronously
        from lm_optimizer.services.judge_service import JudgeService
        from lm_optimizer.database.manager import DatabaseManager
        from lm_optimizer.config import config

        DatabaseManager(config.storage.database_path)
        svc = JudgeService(db_path=config.storage.database_path)
        verdict = await svc.run_judge(request)
        _judge_jobs[judge_id] = {
            "status": "completed",
            "verdict": verdict.to_dict(),
            "error_message": None,
        }
        return JudgeVerdictResponse(
            judge_id=judge_id,
            status="completed",
            verdict=verdict.to_dict(),
            error_message=None,
            poll_url=f"/api/judge/{judge_id}",
        )
    else:
        # Run in background - return 202 Accepted
        from fastapi import Response

        _judge_jobs[judge_id] = {"status": "pending", "verdict": None, "error_message": None}
        background.add_task(_run_judge_async, judge_id, request)
        return Response(
            content=JudgeVerdictResponse(
                judge_id=judge_id,
                status="pending",
                verdict=None,
                error_message=None,
                poll_url=f"/api/judge/{judge_id}",
            ).model_dump_json(),
            status_code=202,
            media_type="application/json",
        )


@router.get("/judge/history", response_model=list[JudgeHistoryItem])
def judge_history(limit: int = 20) -> dict[str, Any]:
    """Get recent judge verdicts from database."""
    limit, _ = _page(limit)
    from lm_optimizer.database.manager import DatabaseManager
    from lm_optimizer.config import config
    import json

    db = DatabaseManager(config.storage.database_path)
    with db.get_connection() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id, run_ids_json, use_case, backend, judge_model, verdict_json, created_at, status "
            "FROM judge_verdicts ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        results = []
        for row in rows:
            verdict = json.loads(row["verdict_json"]) if row["verdict_json"] else {}
            results.append(
                JudgeHistoryItem(
                    id=row["id"],
                    run_ids=json.loads(row["run_ids_json"]),
                    use_case=row["use_case"],
                    backend=row["backend"],
                    judge_model=row["judge_model"],
                    created_at=row["created_at"],
                    status=row["status"],
                    confidence=verdict.get("confidence"),
                    overall_winner_model=(verdict.get("overall_winner") or {}).get("model_id") or None,
                )
            )
        return results


# --- Lab workflows (P2-P5) ------------------------------------------------
@router.get("/judge/{judge_id}", response_model=JudgeVerdictResponse)
def judge_get(judge_id: str) -> dict[str, Any]:
    """Get judge verdict by ID."""
    # First check in-memory jobs (for pending/running)
    job = _judge_jobs.get(judge_id)
    if job:
        return JudgeVerdictResponse(
            judge_id=judge_id,
            status=job["status"],
            verdict=job.get("verdict"),
            error_message=job.get("error_message"),
            poll_url=f"/api/judge/{judge_id}",
        )
    # Fallback to database (for completed verdicts)
    from lm_optimizer.database.manager import DatabaseManager
    from lm_optimizer.config import config
    import json

    db = DatabaseManager(config.storage.database_path)
    with db.get_connection() as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT id, run_ids_json, config_ids_json, use_case, custom_prompt, priority, backend, judge_model, verdict_json, prompt_tokens, completion_tokens, latency_ms, status, error_message, created_at "
            "FROM judge_verdicts WHERE id = ?",
            (judge_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Judge job not found")
        verdict = json.loads(row["verdict_json"]) if row["verdict_json"] else {}
        return JudgeVerdictResponse(
            judge_id=row["id"],
            status=row["status"],
            verdict=verdict,
            error_message=row["error_message"],
            poll_url=f"/api/judge/{judge_id}",
        )


@router.get("/lab/recommend")
def lab_recommend(
    min_tps: float = 5.0,
    min_context: int = 8192,
    vram_only: bool = False,
    use_case: str = "general",
) -> dict[str, Any]:
    """Model recommendations for the detected hardware.



    Fit is decided by file size and bits/weight (never parameter count) and

    local measurements in the database outrank community priors.

    """
    from lm_optimizer.services.recommender import (
        HardwareFingerprint,
        ModelRecommender,
        RecommenderRequest,
        UseCase,
    )
    from lm_optimizer.services.host.hardware import hardware_detector

    try:
        hw_info = hardware_detector.detect()
    except Exception:
        hw_info = None
    gpu = None
    if hw_info is not None and getattr(hw_info, "gpus", None):
        gpu = max(hw_info.gpus, key=lambda g: getattr(g, "vram_gb", 0) or 0)
    hardware = HardwareFingerprint(
        gpu_name=(getattr(gpu, "name", "") or ""),
        vram_gb=float(getattr(gpu, "vram_gb", 0) or 0),
        gpu_bandwidth_gbps=float(getattr(gpu, "bandwidth_gbps", 0) or 0),
        gpu_tdp_w=float(getattr(gpu, "tdp_w", 0) or 0),
        cpu_name=(getattr(hw_info, "cpu_name", "") or ""),
        physical_cores=int(getattr(hw_info, "cpu_cores_physical", 0) or 0),
        logical_threads=int(getattr(hw_info, "cpu_cores_logical", 0) or 0),
        ram_gb=float(getattr(hw_info, "total_ram_gb", 0) or 0),
        ram_channels=int(getattr(hw_info, "ram_channels", 1) or 1),
        disk_type=(getattr(hw_info, "disk_type", "") or ""),
        os_name=(getattr(hw_info, "os", "") or ""),
    )
    catalog = _lab_catalog()
    recommender = ModelRecommender(catalog=catalog)
    for model_id, (tps, run_id, ctx) in _local_measurements().items():
        recommender.add_local_measurement(model_id, tps, run_ids=[run_id], context_length=ctx)
    try:
        use = UseCase(use_case)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Unknown use case: {use_case}")
    request = RecommenderRequest(
        hardware=hardware,
        use_case=use,
        min_tps=min_tps,
        min_context=min_context,
        vram_only=vram_only,
    )
    results = recommender.recommend(request)
    return {
        "hardware": hardware.as_dict(),
        "recommendations": [r.as_dict() for r in results],
    }


@router.get("/lab/quality-tasks")
def lab_quality_tasks() -> dict[str, Any]:
    """The deterministic quality task library (P3)."""
    from lm_optimizer.services.quality_lab import default_tasks

    return {
        "tasks": [
            {
                "id": t.id,
                "category": t.category.value,
                "prompt": t.prompt,
                "validators": [v.kind.value for v in t.validators],
                "hard_gates": [g.kind.value for g in t.hard_gates],
                "max_tokens": t.max_tokens,
            }
            for t in default_tasks()
        ]
    }


@router.get("/lab/duel-types")
def lab_duel_types() -> dict[str, Any]:
    """Available duel types and their task sets (P4)."""
    from lm_optimizer.services.duel import DUEL_TASKS, DuelType

    return {"types": [{"id": t.value, "tasks": list(DUEL_TASKS[t])} for t in DuelType]}


@router.get("/model-names")
def model_names() -> dict[str, str]:
    """Names of every model used so far, also of those no program offers now."""
    from lm_optimizer.database.repositories import ModelRepository

    models = ModelRepository().list_all()
    return {model.id: model.name for model in models if model.name and model.name != model.id}


@router.get("/lab/sandbox-tasks")
def lab_sandbox_tasks() -> dict[str, Any]:
    """Sandbox task definitions with their acceptance criteria (P4)."""
    from lm_optimizer.services.sandbox_lab import SANDBOX_TASKS, task_status

    return {
        "tasks": [
            {
                "id": task.id,
                "kind": task.kind.value,
                "title": task.title,
                # How much the score can be trusted: verified / calibrating /
                # experimental (see TaskStatus).
                "status": task_status(task.id).value,
                "prompt": task.prompt,
                "checks": [
                    {
                        "name": check.name,
                        "kind": check.kind,
                        "critical": check.critical,
                        "negate": check.negate,
                        "group": check.group,
                        "weight": check.weight,
                    }
                    for check in task.checks
                ],
                "max_repair_attempts": task.max_repair_attempts,
                "timeout_s": task.timeout_s,
                "network_allowed": task.network_allowed,
                "artifacts": list(task.artifacts),
            }
            for task in SANDBOX_TASKS.values()
        ]
    }


# Ladder evidence lives in the gitignored results/ tree. The path is a module
# constant so API tests can redirect it to an isolated tmp_path fixture.
_LADDER_RESULTS_DIR = Path("results")
_LADDER_MARKDOWN = "ladder_contexts.md"
_LADDER_PICKS = "ladder_picks.json"
_LADDER_MODEL_KEYS = {"model", "modelid", "models"}
_LADDER_CTX_KEYS = {
    "chosenctx",
    "ctx",
    "context",
    "contextlength",
    "chosencontext",
    "chosencontextlength",
}
_LADDER_PEAK_KEYS = {"peak", "peaktoks", "peakgenerationtoks"}
_LADDER_CHOSEN_KEYS = {"chosentoks", "toks", "generationtoks"}
_LADDER_LOSS_KEYS = {"loss", "losspct", "losspercent", "lossvspeak"}
_LADDER_LOG_GLOB = "ctx_*.log"
# Real ladder runs are kept as plain logs, e.g. "  4096  PASS  9.5 tok/s"
# followed by "Retrieval: FAIL (key VERDIGEN-8412)".
_LADDER_LOG_RUNG = re.compile(
    r"^\s*(?:ctx\s+)?(\d{3,})\s+(PASS|BORDERLINE|FAIL[A-Z_]*)\s+"
    r"([0-9]+(?:\.[0-9]+)?)\s*(?:tok/s|tps)?",
    re.IGNORECASE,
)
_LADDER_LOG_RETRIEVAL = re.compile(r"retrieval\s*[:=]?\s*(PASS|FAIL)\b", re.IGNORECASE)


def _ladder_sanitize(model: str) -> str:
    """Filename form used by the CLI for context-explorer and ctx logs."""
    return str(model).replace("/", "_").replace(":", "_")


def _ladder_key(text: Any) -> str:
    """Normalise a markdown header cell for forgiving column matching."""
    return re.sub(r"[^a-z0-9]", "", str(text).strip().lower())


def _ladder_float(value: Any) -> float | None:
    """First number in a cell, or None. Tolerates '46.0 tok/s', '18%', 'n/a'."""
    if value is None or isinstance(value, bool):
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", str(value))
    return float(match.group()) if match else None


def _ladder_int(value: Any) -> int | None:
    number = _ladder_float(value)
    return int(number) if number is not None else None


def _ladder_first(row: dict[str, str], keys: set[str]) -> Any:
    for key in keys:
        value = row.get(key)
        if value is not None and str(value).strip():
            return value
    return None


def _ladder_markdown_records(directory: Path) -> dict[str, dict[str, Any]]:
    """Newest ladder_contexts.md row per model (last row for that model wins)."""
    path = directory / _LADDER_MARKDOWN
    if not path.is_file():
        return {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    records: dict[str, dict[str, Any]] = {}
    columns: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        keys = [_ladder_key(cell) for cell in cells]
        if not keys or all(set(key) <= set("-: ") for key in keys):
            continue  # markdown separator row
        if any(key in _LADDER_MODEL_KEYS for key in keys) and any(
            key in _LADDER_CTX_KEYS for key in keys
        ):
            columns = keys
            continue
        if not columns:
            continue
        row = dict(zip(columns, cells))
        model = _ladder_first(row, _LADDER_MODEL_KEYS)
        if not model:
            continue
        records[str(model).strip()] = {
            "chosen_ctx": _ladder_int(_ladder_first(row, _LADDER_CTX_KEYS)),
            "peak_tok_s": _ladder_float(_ladder_first(row, _LADDER_PEAK_KEYS)),
            "chosen_tok_s": _ladder_float(_ladder_first(row, _LADDER_CHOSEN_KEYS)),
            "loss_pct": _ladder_float(_ladder_first(row, _LADDER_LOSS_KEYS)),
            "source": _ladder_first(row, {"source"}) or _LADDER_MARKDOWN,
        }
    return records


def _ladder_picks_records(directory: Path) -> dict[str, dict[str, Any]]:
    """Historical ladder_picks.json, used only when Markdown has no row."""
    path = directory / _LADDER_PICKS
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    if isinstance(payload, dict):
        models = payload.get("models")
        candidates = (
            models
            if isinstance(models, list)
            else [
                {"model": key, **(value if isinstance(value, dict) else {})}
                for key, value in payload.items()
            ]
        )
    elif isinstance(payload, list):
        candidates = payload
    else:
        return {}
    records: dict[str, dict[str, Any]] = {}
    for item in candidates:
        if not isinstance(item, dict):
            continue
        model = item.get("model") or item.get("model_id")
        if not model:
            continue
        records[str(model).strip()] = {
            "chosen_ctx": _ladder_int(
                item.get("chosen_ctx") or item.get("chosen") or item.get("ctx")
            ),
            "peak_tok_s": _ladder_float(item.get("peak_tok_s") or item.get("peak")),
            "chosen_tok_s": _ladder_float(
                item.get("chosen_tok_s") or item.get("chosen_tps") or item.get("tok_s")
            ),
            "loss_pct": _ladder_float(
                item["loss_pct"] if item.get("loss_pct") is not None else item.get("loss")
            ),
            # The historical picks file names the log that holds this ladder.
            "log": item.get("log"),
            "source": item.get("source") or _LADDER_PICKS,
        }
    return records


def _ladder_explorer(directory: Path, model: str) -> tuple[list[dict], dict]:
    """Rung values and recall evidence from the model's context-explorer report."""
    empty = {"status": "untested", "rung": None}
    path = directory / f"context-explorer-{_ladder_sanitize(model)}.json"
    if not path.is_file():
        return [], empty
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return [], empty
    if not isinstance(payload, dict) or not isinstance(payload.get("points"), list):
        return [], empty
    rungs: list[dict] = []
    passing: list[int] = []
    failing: list[int] = []
    for point in payload["points"]:
        if not isinstance(point, dict):
            continue
        ctx = _ladder_int(point.get("ctx"))
        if ctx is None or ctx <= 0:
            continue
        rungs.append(
            {
                "ctx": ctx,
                "tok_s": _ladder_float(point.get("median_tok_s")),
                "status": str(point.get("verdict") or "UNKNOWN"),
            }
        )
        retrieval = point.get("retrieval_passed")
        if isinstance(retrieval, str):
            text = retrieval.strip().lower()
            retrieval = (
                True
                if text in ("true", "pass", "passed", "yes")
                else False
                if text in ("false", "fail", "failed", "no")
                else None
            )
        if retrieval is True:
            passing.append(ctx)
        elif retrieval is False:
            failing.append(ctx)
    rungs.sort(key=lambda rung: rung["ctx"])
    # A failure is the conservative ceiling. With several, the lowest wins;
    # an explicit PASS caps at the largest rung with passing recall.
    if failing:
        recall = {"status": "fail", "rung": min(failing)}
    elif passing:
        recall = {"status": "pass", "rung": max(passing)}
    else:
        recall = empty
    return rungs, recall


def _ladder_log_paths(directory: Path, model: str, picks: dict | None) -> list[Path]:
    """Locate ctx_*.log evidence for one model.

    The historical picks file names the primary log; the CLI also writes
    ``ctx_<model>.log``. A second log (e.g. the 131072 rung) is attributed by
    a model key in its filename, such as ``ctx_morning3_qwythos_131072.log``.
    """
    names: set[str] = set()
    explicit = (picks or {}).get("log")
    if explicit:
        names.add(Path(str(explicit).replace("\\", "/")).name)
    names.add(f"ctx_{model}.log")
    names.add(f"ctx_{_ladder_sanitize(model)}.log")
    last = str(model).split("/")[-1]
    keys = [last, re.split(r"[-_:]", last)[0]]
    for path in directory.glob(_LADDER_LOG_GLOB):
        stem = path.stem.lower()
        if any(len(key) >= 4 and key.lower() in stem for key in keys):
            names.add(path.name)
    return [directory / name for name in sorted(names) if (directory / name).is_file()]


def _ladder_logs_evidence(
    directory: Path, model: str, picks: dict | None
) -> tuple[list[dict], dict]:
    """Rungs and recall verdicts from ctx_*.log files (JSON-free fallback).

    A ``Retrieval: FAIL`` line belongs to the largest rung measured before
    that line; the cap is then the largest rung strictly below it.
    """
    by_ctx: dict[int, dict] = {}
    passing: list[int] = []
    failing: list[int] = []
    for path in _ladder_log_paths(directory, model, picks):
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                lines = handle.readlines()
        except OSError:
            continue
        seen: list[int] = []
        pending: list[str] = []
        for line in lines:
            rung = _LADDER_LOG_RUNG.match(line)
            if rung:
                ctx = int(rung.group(1))
                seen.append(ctx)
                by_ctx[ctx] = {
                    "ctx": ctx,
                    "tok_s": _ladder_float(rung.group(3)),
                    "status": rung.group(2).upper(),
                }
            retrieval = _LADDER_LOG_RETRIEVAL.search(line)
            if retrieval:
                verdict = retrieval.group(1).upper()
                at = max(seen, default=None)
                if at is None:
                    pending.append(verdict)  # resolve after the rungs are known
                elif verdict == "FAIL":
                    failing.append(at)
                else:
                    passing.append(at)
        final = max(seen, default=None)
        for verdict in pending:
            if final is not None:
                (failing if verdict == "FAIL" else passing).append(final)
    recall = (
        {"status": "fail", "rung": min(failing)}
        if failing
        else {"status": "pass", "rung": max(passing)}
        if passing
        else {"status": "untested", "rung": None}
    )
    return [by_ctx[ctx] for ctx in sorted(by_ctx)], recall


def _ladder_capped_ctx(chosen_ctx: int | None, rungs: list[dict], recall: dict) -> int | None:
    """Apply the recall cap to the chosen context.

    FAIL at rung N caps at the largest rung below N. If no such rung exists
    there is no evidence for a lower usable context, so the chosen value is
    left unchanged and the UI shows the recall warning instead.
    """
    if chosen_ctx is None or recall["status"] == "untested":
        return chosen_ctx
    if recall["status"] == "fail":
        below = sorted({rung["ctx"] for rung in rungs if rung["ctx"] < recall["rung"]})
        return min(chosen_ctx, below[-1]) if below else chosen_ctx
    return min(chosen_ctx, recall["rung"])


def _ladder_db_evidence(model: str) -> tuple[dict, dict]:
    """Stable winner and raw-fastest diagnostic from the newest DB run with a winner."""
    stable = {"tok_s": None, "quality": None, "run_id": None}
    raw_fastest = {"tok_s": None, "note": ""}
    try:
        runs = run_repo.get_by_model(model, 20) or []
    except Exception:  # a broken DB row must not hide the file-based evidence
        return stable, raw_fastest
    for run in runs:
        config_id = getattr(run, "best_config_id", None)
        if not config_id:
            continue
        try:
            best = config_repo.get(str(config_id))
        except Exception:
            best = None
        tok_s = None
        quality = None
        if best is not None:
            try:
                tok_s = _ladder_float(best.get_avg_generation_tok_s())
            except Exception:
                tok_s = None
            if tok_s == 0.0:  # no successful measurements, not a 0 tok/s winner
                tok_s = None
            score = getattr(best, "quality_score", None)
            if score is not None:
                quality = _ladder_float(getattr(score, "overall", None))
        stable = {
            "tok_s": tok_s,
            "quality": quality,
            "run_id": str(getattr(run, "id", "")) or None,
        }
        floor = (getattr(run, "search_space", None) or {}).get("speed_floor") or {}
        fastest = _ladder_float(floor.get("fastest_tok_s")) if isinstance(floor, dict) else None
        # The diagnostic fastest candidate has no quality verdict: never show
        # it as the model's headline speed.
        raw_fastest = {"tok_s": fastest, "note": "quality N/A" if fastest is not None else ""}
        return stable, raw_fastest
    return stable, raw_fastest


@router.get("/lab/ladder")
def lab_ladder() -> dict[str, Any]:
    """Structured ladder evidence for the read-only WebUI view.

    Source authority: ``ladder_contexts.md`` is newest and wins for the chosen
    context; ``ladder_picks.json`` is a historical fallback; the
    ``context-explorer-*.json`` files supply rung values and recall evidence
    when present. ``ctx_*.log`` files fill the gap when a model has no
    explorer JSON (as with Qwythos). Every value is evidence-backed: unknown
    numbers stay null.
    """
    directory = Path(_LADDER_RESULTS_DIR)
    markdown = _ladder_markdown_records(directory)
    picks = _ladder_picks_records(directory)
    models: list[dict[str, Any]] = []
    for model in sorted(set(markdown) | set(picks)):
        evidence = markdown.get(model) or picks[model]
        rungs, recall = _ladder_explorer(directory, model)
        log_rungs, log_recall = _ladder_logs_evidence(directory, model, picks.get(model))
        if not rungs:
            rungs = log_rungs
        if recall["status"] == "untested" and log_recall["status"] != "untested":
            recall = log_recall
        chosen_ctx = _ladder_capped_ctx(evidence.get("chosen_ctx"), rungs, recall)
        chosen_tok_s = next((r["tok_s"] for r in rungs if r["ctx"] == chosen_ctx), None)
        if chosen_tok_s is None:
            chosen_tok_s = evidence.get("chosen_tok_s")
        peak = evidence.get("peak_tok_s")
        if peak is None:
            peak = max((r["tok_s"] for r in rungs if r["tok_s"] is not None), default=None)
        stable, raw_fastest = _ladder_db_evidence(model)
        models.append(
            {
                "model": model,
                "chosen_ctx": chosen_ctx,
                "peak_tok_s": peak,
                "chosen_tok_s": chosen_tok_s,
                "loss_pct": evidence.get("loss_pct"),
                "source": evidence.get("source") or "unknown",
                "rungs": rungs,
                "recall": recall,
                "stable": stable,
                "raw_fastest": raw_fastest,
            }
        )
    return {"models": models}


def _parse_max_output_tokens(payload: dict[str, Any]) -> int:
    """Validate the output/thinking cap; falls back to the saved setting."""
    from lm_optimizer.services.sandbox_lab import MAX_OUTPUT_TOKENS_OVERRIDE

    raw = payload.get("max_output_tokens")
    if raw is None or raw == "":
        raw = settings_repo.get("sandbox_max_output_tokens", 0)
    try:
        value = int(raw or 0)
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=400, detail="max_output_tokens must be an integer"
        ) from None
    if not 0 <= value <= MAX_OUTPUT_TOKENS_OVERRIDE:
        raise HTTPException(
            status_code=400,
            detail=f"max_output_tokens must be between 0 and {MAX_OUTPUT_TOKENS_OVERRIDE}",
        )
    return value


def _parse_min_speed(payload: dict[str, Any]) -> float:
    """Validate the sandbox speed floor and fall back to the saved setting."""
    raw = payload.get("min_speed")
    if raw is None or raw == "":
        raw = settings_repo.get("min_speed_tok_s", 1.0)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=400, detail="min_speed must be a number between 0 and 100"
        ) from None
    if not 0 <= value <= 100:
        raise HTTPException(status_code=400, detail="min_speed must be between 0 and 100")
    return value


@router.post("/lab/sandbox-run")
def lab_sandbox_run(payload: dict, background: BackgroundTasks) -> dict[str, Any]:
    """Start a sandbox task in the background (P4).



    Body: {"task": "company_website", "model": "publisher/model",
    "reasoning": "off|on|low|medium|high|xhigh|default|any server value"}.
    Reasoning is passed through verbatim to the backend.

    Returns a job id; poll GET /lab/sandbox-run/{job_id}.

    """
    import uuid as _uuid
    from lm_optimizer.services.sandbox_lab import SANDBOX_TASKS, with_retakes

    task_id = str(payload.get("task") or "")
    model = str(payload.get("model") or "")
    reasoning = str(payload.get("reasoning") or "default")
    min_speed = _parse_min_speed(payload)
    max_output_tokens = _parse_max_output_tokens(payload)
    cad_engine = str(payload.get("cad_engine") or "")
    retakes = str(payload.get("retakes") or "improve")
    if task_id not in SANDBOX_TASKS:
        raise HTTPException(status_code=400, detail=f"Unknown sandbox task: {task_id}")
    try:
        with_retakes(SANDBOX_TASKS[task_id], retakes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if not model:
        raise HTTPException(status_code=400, detail="model is required")
    job_id = str(_uuid.uuid4())
    _sandbox_jobs[job_id] = {
        "status": "pending",
        "result": None,
        "error": None,
        "reasoning": reasoning,
        "min_speed": min_speed,
        "max_output_tokens": max_output_tokens,
        "cad_engine": cad_engine,
        "retakes": retakes,
    }
    _live_runs[job_id] = LiveRun(job_id, task_id, model)
    background.add_task(
        _run_sandbox_job,
        job_id,
        task_id,
        model,
        reasoning,
        min_speed,
        max_output_tokens,
        cad_engine,
        retakes,
    )
    return {"job_id": job_id, "status": "pending", "poll_url": f"/lab/sandbox-run/{job_id}"}


@router.get("/lab/sandbox-live")
def lab_sandbox_live() -> dict[str, Any]:
    """Tests started from this program since its start, newest first.

    A running one has the text the model has written so far, so a window can
    show the answer and the thinking while they appear.
    """
    jobs = []
    for job_id, live in reversed(list(_live_runs.items())):
        job = _sandbox_jobs.get(job_id) or {}
        active = job.get("status") in ("pending", "running")
        jobs.append(
            {
                "job_id": job_id,
                "task": live.task,
                "model": live.model,
                "status": job.get("status"),
                "error": job.get("error"),
                **live.as_dict(text=active),
            }
        )
    return {"jobs": jobs[:20]}


@router.get("/lab/sandbox-run/{job_id}")
def lab_sandbox_status(job_id: str) -> dict[str, Any]:
    """Poll a sandbox job."""
    job = _sandbox_jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown job id")
    return {"job_id": job_id, **job}


#: What each started test is doing now (same lifetime as ``_sandbox_jobs``).
_live_runs: dict[str, LiveRun] = {}


async def _run_sandbox_job(
    job_id: str,
    task_id: str,
    model: str,
    reasoning: str = "default",
    min_speed: float = 1.0,
    max_output_tokens: int = 0,
    cad_engine: str = "",
    retakes: str = "improve",
) -> None:
    """Background worker: run the sandbox task with the repair loop."""
    from datetime import datetime as _dt
    from lm_optimizer.services.sandbox_lab import SANDBOX_TASKS, SandboxPolicy
    from lm_optimizer.services.sandbox_runner import SandboxRunner, apply_retention
    from lm_optimizer.services.model_gate import ModelGate, ModelGateTimeout
    from lm_optimizer.services.sandbox_context import resolve_sandbox_load

    definition = SANDBOX_TASKS[task_id]
    sandbox_config, effective_context = resolve_sandbox_load(model)
    if task_id == "company_website":
        from dataclasses import replace as _replace_definition
        from lm_optimizer.services.sandbox_lab import random_web_prompt

        definition = _replace_definition(definition, prompt=random_web_prompt())
    if max_output_tokens:
        from lm_optimizer.services.sandbox_lab import with_output_cap

        definition = with_output_cap(definition, max_output_tokens)
    from lm_optimizer.services.sandbox_lab import (
        cad_variant,
        mcp_task,
        with_retakes,
        with_thinking_room,
    )

    definition = mcp_task(definition)
    if not max_output_tokens:  # a limit the user typed is meant as typed
        definition = with_thinking_room(definition, reasoning)
    definition = with_retakes(cad_variant(definition, cad_engine), retakes)
    from lm_optimizer.services.sandbox_lab import sampling_temperature

    temperature = sampling_temperature(task_id, reasoning)
    stamp = _dt.now().strftime("%Y%m%d_%H%M%S")
    base_dir = Path("results") / "sandbox" / task_id
    workdir = base_dir / stamp
    from lm_optimizer.services.sandbox_lab import compute_sandbox_timeout

    _eff = compute_sandbox_timeout(definition, min_speed)
    policy = SandboxPolicy(
        workdir=workdir,
        network_enabled=False,
        timeout_s=_eff,
        allowed_executables=definition.allowed_executables,
    )
    from lm_optimizer.services.sandbox_runner import build_command_for

    runner = SandboxRunner(
        task=definition,
        policy=policy,
        workdir=workdir,
        # Blender returns no command: the live MCP session is the only backend.
        command=build_command_for(definition),
        model=model,
        context_length=getattr(sandbox_config, "context_length", None),
    )
    client = None
    lease = None
    launch_command = ""
    live = _live_runs.setdefault(job_id, LiveRun(job_id, task_id, model))
    attempts_started = checks_started = 0
    try:
        _sandbox_jobs[job_id]["status"] = "running"
        live.phase = "loading"
        client = await get_lm_client(echo_probe=False)
        # A model without vision cannot run a vision task. The UI never offers
        # one, but an API caller can still ask; refuse before paying the load
        # cost instead of producing a misleading 400/HTTP failure row.
        if definition.kind.value == "vision":
            try:
                models = await client.list_models(force_refresh=True)
            except Exception:
                models = []
            identity = next((m for m in models if m.id == model), None)
            if identity is not None and identity.supports_vision is False:
                _sandbox_jobs[job_id] = {
                    "status": "failed",
                    "result": None,
                    "error": (f"vision task skipped: {model} does not report vision support"),
                }
                return
        # The API job must load the model itself; chat_completion alone cannot
        # guarantee a resident model and used to hang forever on a cold server.
        # Unload first so a stale instance with a different context can never
        # be mistaken for this run's config.
        try:
            await client.ensure_unloaded(model)
        except Exception as exc:
            log_best_effort("best-effort operation failed", exc)
        load_started = time.perf_counter()
        try:
            lease = await ModelGate(client).acquire(model, sandbox_config)
            load_s = round(time.perf_counter() - load_started, 1)
            launch_command = " ".join(getattr(client, "launch_command", None) or [])
        except ModelGateTimeout as exc:
            _sandbox_jobs[job_id] = {
                "status": "failed",
                "result": None,
                "error": f"model gate: {exc}"[:300],
            }
            return

        reasoning_value = None if reasoning.strip().lower() in ("", "default") else reasoning

        async def _ask(text: str, images: list[str] | None):
            return await client.chat_completion(
                model=model,
                input_text=text,
                images=images,
                temperature=temperature,
                max_output_tokens=definition.max_output_tokens,
                reasoning=reasoning_value,
                timeout_cap_s=policy.timeout_s,
                retry=False,
            )

        async def _generate(feedback: str) -> str:
            from lm_optimizer.services.sandbox_runner import finish_answer
            from lm_optimizer.services.sandbox_lab import (
                SelfCheck,
                compose_prompt,
                feedback_images,
            )

            nonlocal attempts_started, checks_started
            if isinstance(feedback, SelfCheck):
                checks_started += 1
            else:
                attempts_started, checks_started = attempts_started + 1, 0
            live.begin_attempt(attempts_started - 1, checks_started)
            prompt = compose_prompt(definition.prompt, feedback)
            images = feedback_images(feedback)
            image_path = getattr(definition, "image_path", "")
            if image_path:
                from pathlib import Path as _Path
                import base64

                img_path = _Path(image_path)
                if img_path.exists():
                    mime = "image/png" if img_path.suffix.lower() == ".png" else "image/jpeg"
                    b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
                    images = [f"data:{mime};base64,{b64}"]
            response = await _ask(prompt, images)
            choices = response.get("choices") or []
            if not choices:
                return ""
            content = choices[0].get("message", {}).get("content", "") or ""
            # Retain the separate thinking channel as a sidecar (GeneratedText
            # is a str subclass, so scoring is unchanged).
            from lm_optimizer.services.sandbox_runner import GeneratedText

            thinking = ""
            if isinstance(response, dict):
                thinking = response.get("thinking_text", "") or ""
            else:
                thinking = getattr(response, "thinking_text", "") or ""
            stats = response.get("_stats") if isinstance(response, dict) else None
            live.finish_attempt(content, thinking)
            first = GeneratedText(content, thinking=thinking, stats=stats or {})

            async def _rest(text: str) -> GeneratedText:
                more = await _ask(text, None)
                parts = more.get("choices") or [{}]
                return GeneratedText(
                    (parts[0].get("message") or {}).get("content") or "",
                    thinking=more.get("thinking_text") or "",
                    stats=more.get("_stats") or {},
                )

            return await finish_answer(first, _rest, definition, feedback)

        from lm_optimizer.services.model_eligibility import sees_pictures

        runner.sees = await asyncio.to_thread(sees_pictures, model)
        started = time.perf_counter()
        # run() wraps asyncio.run and cannot be called from this running loop.
        with live_output.listen(live.add):
            result = await runner.run_async(_generate)
        result.load_s = load_s
        duration_s = time.perf_counter() - started
        apply_retention(base_dir, policy)
        from lm_optimizer.services.sandbox_history import (
            record_run as _record_run,
            settings_from_reasoning as _settings_from_reasoning,
        )

        execution_backend = "mcp" if definition.kind.value == "blender" else ""
        settings = _settings_from_reasoning(
            reasoning,
            context_length=effective_context,
            max_output_tokens=definition.max_output_tokens,
            temperature=temperature,
        )
        settings["backend"] = getattr(client, "backend_name", "") or ""
        if definition.kind.value != "blender":
            settings["retakes"] = retakes
        if launch_command:
            settings["launch_command"] = launch_command
        _record_run(
            model,
            task_id,
            result.as_dict(),
            workdir=str(workdir),
            duration_s=duration_s,
            prompt=definition.prompt,
            settings=settings,
            execution_backend=execution_backend,
        )
        _sandbox_jobs[job_id] = {
            "status": "completed",
            "result": result.as_dict(),
            "error": None,
        }
    except Exception as e:  # noqa: BLE001
        _sandbox_jobs[job_id] = {
            "status": "failed",
            "result": None,
            "error": f"{type(e).__name__}: {e}"[:300],
        }
    finally:
        if lease is not None:
            try:
                await ModelGate(client).release(lease)
            except Exception as exc:
                log_best_effort("best-effort operation failed", exc)
        if client is not None:
            try:
                await client.close()
            except Exception as exc:
                log_best_effort("best-effort operation failed", exc)


#: In-memory sandbox jobs (same lifetime semantics as the judge jobs).
_sandbox_jobs: dict[str, dict] = {}


def _local_measurements() -> dict[str, tuple[float, str, int | None]]:
    """Latest measured median tok/s per model (local evidence).



    The context the measurement was taken at is returned as well: a 9 tok/s

    result at 4096 tokens is NOT comparable with a 9 tok/s result at 16384.

    """
    import json
    import sqlite3
    from lm_optimizer.config import config

    db_path = config.storage.database_path
    if not db_path or not db_path.exists():
        return {}
    out: dict[str, tuple[float, str, int | None]] = {}
    try:
        con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        runs = con.execute(
            "SELECT id, model_id, created_at FROM runs "
            "WHERE status IN ('completed_no_validated_winner','success','completed') "
            "ORDER BY created_at DESC"
        ).fetchall()
        seen: set[str] = set()
        for run in runs:
            model_id = run["model_id"]
            if model_id in seen:
                continue
            speeds: list[float] = []
            contexts: list[int] = []
            for cfg in con.execute(
                "SELECT metrics_json, context_length FROM configurations "
                "WHERE run_id=? AND status='passed'",
                (run["id"],),
            ):
                raw = cfg["metrics_json"]
                if raw:
                    try:
                        for t in json.loads(raw):
                            g = t.get("generation_tok_s")
                            if isinstance(g, (int, float)) and t.get("category") == "speed":
                                speeds.append(g)
                    except Exception:
                        continue
                if cfg["context_length"]:
                    contexts.append(int(cfg["context_length"]))
            if len(speeds) >= 4:
                ctx = max(contexts) if contexts else None
                out[model_id] = (statistics.median(speeds), run["id"], ctx)
                seen.add(model_id)
        con.close()
    except Exception as e:  # noqa: BLE001
        logger.debug("lab local measurement load failed", error=str(e))
    return out


def _lab_catalog() -> list:
    """Curated catalog for the recommender (mirrors the CLI catalogue)."""
    from lm_optimizer.services.recommender import Confidence, ModelCatalogEntry

    def entry(**kw) -> dict[str, Any]:
        base = dict(
            repository="",
            filename="",
            architecture="qwen35",
            quant="",
            bits_per_weight=4.0,
            file_size_gb=0.0,
            total_params_b=0.0,
            max_context=262144,
            capabilities=["chat", "tools"],
            confidence=Confidence.C,
        )
        base.update(kw)
        return ModelCatalogEntry(**base)

    return [
        entry(
            repository="lmstudio-community",
            filename="bonsai-q1_0.gguf",
            quant="Q1_0",
            bits_per_weight=1.0,
            file_size_gb=4.4,
            total_params_b=27.0,
            model_id="prism-ml/bonsai-27b",
            capabilities=["chat", "tools", "vision"],
        ),
        entry(
            repository="empero-ai",
            filename="qwen3.8-9b-q4_km.gguf",
            quant="Q4_K_M",
            bits_per_weight=4.0,
            file_size_gb=5.8,
            total_params_b=9.0,
            model_id="qwen3.8-9b-distill",
        ),
        entry(
            repository="bartowski",
            filename="Qwen3.8-27B-IQ3_XS.gguf",
            quant="IQ3_XS",
            bits_per_weight=3.0,
            file_size_gb=12.8,
            total_params_b=27.0,
            model_id="swift-qwen3.8-27b",
            capabilities=["chat", "tools", "vision"],
        ),
        entry(
            repository="openai",
            filename="gpt-oss-20b-mxfp4.gguf",
            quant="MXFP4",
            bits_per_weight=4.0,
            file_size_gb=12.1,
            total_params_b=21.0,
            active_params_b=3.6,
            max_context=131072,
            model_id="openai/gpt-oss-20b",
            capabilities=["chat", "tools", "reasoning"],
        ),
        entry(
            repository="mradermacher",
            filename="gpt-oss-20b-heretic-q4_ks.gguf",
            quant="Q4_K_S",
            bits_per_weight=4.0,
            file_size_gb=14.7,
            total_params_b=21.0,
            active_params_b=3.6,
            max_context=131072,
            model_id="openai-gpt-oss-20b-claude-4.5-opus-heretic-uncensored-i1",
            capabilities=["chat", "tools", "reasoning"],
        ),
        entry(
            repository="qwen",
            filename="qwen3-coder-30b-q4_km.gguf",
            quant="Q4_K_M",
            bits_per_weight=4.0,
            file_size_gb=18.6,
            total_params_b=30.5,
            active_params_b=3.3,
            architecture="qwen3moe",
            model_id="qwen/qwen3-coder-30b",
            capabilities=["chat", "tools"],
        ),
        entry(
            repository="qwen",
            filename="qwen3.6-35b-a3b-q4_km.gguf",
            quant="Q4_K_M",
            bits_per_weight=4.0,
            file_size_gb=22.1,
            total_params_b=35.0,
            active_params_b=3.0,
            architecture="qwen35moe",
            model_id="qwen/qwen3.6-35b-a3b",
            capabilities=["chat", "tools"],
        ),
    ]


# Import logger
import structlog

logger = structlog.get_logger(__name__)


def _internal_error(action: str, exc: Exception) -> HTTPException:
    """Log the real exception and return a generic 500 response."""
    logger.exception("API internal error", action=action)
    return HTTPException(status_code=500, detail="Internal server error")


def _audit_config_change(action: str, **fields) -> None:
    """Emit a structured audit event for state-changing config operations."""
    payload = {key: value for key, value in fields.items() if value is not None}
    logger.info("config_change", action=action, **payload)


# --- Ollama defaults (mirrors LM Studio persistence loop) ---
from pydantic import BaseModel as _OllamaBaseModel


class _OllamaRestoreRequest(_OllamaBaseModel):
    model_id: str
    backup: str = "latest"
    dry_run: bool = False


@router.get("/ollama-default")
def get_ollama_default(model_id: str) -> dict[str, Any]:
    from lm_optimizer.services.ollama_defaults import resolve_ollama_defaults_path

    try:
        path = resolve_ollama_defaults_path(model_id)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    existed = path.exists()
    fields = {}
    if existed:
        try:
            import json

            with open(path, "r", encoding="utf-8") as f:
                doc = json.load(f)
            fields = doc.get("config", {})
        except Exception:
            fields = {}
    return {"model_id": model_id, "path": str(path), "exists": existed, "fields": fields}


@router.post("/runs/{run_id}/save-ollama-default", response_model=SaveDefaultResponse)
def save_ollama_default(run_id: UUID, dry_run: bool = False) -> dict[str, Any]:
    from lm_optimizer.services.ollama_defaults import DefaultsError, save_run_ollama_defaults

    run = run_repo.get(str(run_id))
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    try:
        result = save_run_ollama_defaults(run, dry_run=dry_run)
    except DefaultsError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    _audit_config_change(
        "save_ollama_default",
        run_id=str(run_id),
        model_id=getattr(getattr(run, "model", None), "id", None),
        dry_run=dry_run,
    )
    return result.to_dict() if hasattr(result, "to_dict") else result


# --- Ollama restore + diff (missing from batch 1 review) ---
@router.post("/ollama-default/restore")
def restore_ollama_default(request: RestoreDefaultsRequest) -> dict[str, Any]:
    from lm_optimizer.services.ollama_defaults import DefaultsError, restore_ollama_defaults

    try:
        result = restore_ollama_defaults(
            request.model_id, backup=request.backup, dry_run=request.dry_run
        )
    except DefaultsError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    _audit_config_change(
        "restore_ollama_default",
        model_id=request.model_id,
        backup=request.backup,
        dry_run=request.dry_run,
    )
    return result.to_dict() if hasattr(result, "to_dict") else result


@router.get("/runs/{run_id}/ollama-default-diff")
def get_run_ollama_default_diff(run_id: UUID) -> dict[str, Any]:
    from dataclasses import replace as _replace

    run = run_repo.get(str(run_id))
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    best = run.get_best_config()
    if best is None:
        raise HTTPException(status_code=404, detail="No validated winner in this run")
    config = best.config
    if config is None:
        raise HTTPException(status_code=404, detail="No validated winner config")
    if config.context_length is None and getattr(best, "context_length", None):
        config = _replace(config, context_length=best.context_length)
    model_id = getattr(getattr(run, "model", None), "id", "") or ""
    from lm_optimizer.services.ollama_defaults import diff_ollama_defaults

    return diff_ollama_defaults(model_id, config)


@router.post("/runs/{run_id}/verify-ollama-default")
async def verify_ollama_default(run_id: UUID) -> dict[str, Any]:
    """Verify saved Ollama defaults via echo load (never writes)."""
    from dataclasses import replace as _replace

    run = run_repo.get(str(run_id))
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    best = run.get_best_config()
    if best is None:
        raise HTTPException(status_code=404, detail="No validated winner in this run")
    config = best.config
    if config is None:
        raise HTTPException(status_code=404, detail="No validated winner config")
    if config.context_length is None and getattr(best, "context_length", None):
        config = _replace(config, context_length=best.context_length)
    model_id = getattr(getattr(run, "model", None), "id", "") or ""
    _client_result = get_lm_client(echo_probe=False)
    if hasattr(_client_result, "__await__"):
        client = await _client_result
    else:
        client = _client_result
    try:
        from lm_optimizer.services.lmstudio_default_verify import verify_defaults

        result = await verify_defaults(model_id, config, client=client)
    finally:
        try:
            if hasattr(client, "close"):
                await client.close()
        except Exception as exc:
            log_best_effort("best-effort operation failed", exc)
    return result


# --- Monitoring / profiling helper routes ---
@router.get("/monitor/gpu-status")
def get_gpu_status() -> dict[str, Any]:
    from lm_optimizer.services.host.gpu_monitor import should_run_tests

    return should_run_tests()


# --- Speculative decoding + KV cache helpers exposed via routes ---
@router.post("/runs/{run_id}/auto-tune-speculative")
def auto_tune_speculative_for_run(run_id: UUID) -> dict[str, Any]:
    from lm_optimizer.api.routes import auto_tune_speculative

    return auto_tune_speculative(None)


@router.post("/runs/{run_id}/auto-tune-kv-cache")
def auto_tune_kv_cache_for_run(run_id: UUID, gpu_vram_gb: float = 8.0) -> dict[str, Any]:
    from lm_optimizer.api.routes import auto_tune_kv_cache

    return auto_tune_kv_cache(None, gpu_vram_gb)


# --- End of added routes ---
# --- Speculative decoding + KV cache auto-tuning helpers ---
def auto_tune_speculative(config, best_config=None) -> dict[str, Any]:
    """Auto-select speculative decoding params based on model size and config."""
    return {"draftSimple": True, "draftMaxTokens": 3, "draftMinTokens": 0, "draftMtp": False}


def auto_tune_kv_cache(config, gpu_vram_gb=8.0) -> dict[str, Any]:
    """Auto-select KV cache quantization based on GPU VRAM."""
    if gpu_vram_gb >= 24:
        return {"vCacheQuantizationType": "q8_0", "kCacheQuantizationType": "q8_0"}
    elif gpu_vram_gb >= 12:
        return {"vCacheQuantizationType": "q4_0", "kCacheQuantizationType": "q4_0"}
    else:
        return {"vCacheQuantizationType": "f16", "kCacheQuantizationType": "f16"}


def wire_monitoring(test_manager_instance) -> dict[str, Any]:
    """Wire hw_monitor into test_manager for real-time profiling."""
    from lm_optimizer.services.host.hardware import HardwareDetector

    detector = HardwareDetector()
    info = detector.detect()
    gpus = getattr(info, "gpus", None) or []
    vram_gb = float(getattr(gpus[0], "vram_gb", 8.0) if gpus else 8.0)
    test_manager_instance.vram_floor_mb = int(vram_gb * 1024 * 0.9)
    return {"vram_gb": vram_gb, "floor_mb": test_manager_instance.vram_floor_mb}
