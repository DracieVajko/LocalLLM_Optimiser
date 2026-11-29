"""Built-in MTP off/on A/B measurement for a winning load configuration.

The model's own MTP head is toggled with ``speculative_draft_mtp``; no separate
draft model is required. The applied echo is the source of truth — a comparison
is only valid when the baseline echo proves MTP was off and the MTP arm proves
it was on.
"""
from __future__ import annotations

import statistics
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from lm_optimizer.domain.configuration import LoadConfiguration
from lm_optimizer.logging_config import get_logger
from lm_optimizer.services.control_adapter import load_with_channel
from lm_optimizer.services.host.hostguard import gpu_free_mb

logger = get_logger(__name__)

PROBE_PROMPT = (
    "Write a detailed paragraph explaining how a refrigerator keeps food cold."
)
PROBE_TEMPERATURE = 0.3


@dataclass
class MtpProbe:
    label: str
    ok: bool = False
    mtp: bool | None = None
    load_channel: str | None = None
    applied_config: dict[str, Any] | None = None
    samples: list[float] = field(default_factory=list)
    tok_s_median: float | None = None
    ttft_ms_median: float | None = None
    peak_vram_mb: float | None = None
    echo_mtp: bool | None = None
    load_time_ms: float | None = None
    error: str | None = None
    warnings: list[str] = field(default_factory=list)
    unloaded: bool = True

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class MtpAbReport:
    schema: int = 1
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    model: str = ""
    run_id: str | None = None
    config: dict[str, Any] = field(default_factory=dict)
    probe: dict[str, Any] = field(default_factory=dict)
    baseline: MtpProbe | None = None
    mtp: MtpProbe | None = None
    max_tokens: list[MtpProbe] = field(default_factory=list)
    speedup: float | None = None
    comparison_valid: bool = False
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "created_at": self.created_at,
            "model": self.model,
            "run_id": self.run_id,
            "config": self.config,
            "probe": self.probe,
            "baseline": self.baseline.to_dict() if self.baseline else None,
            "mtp": self.mtp.to_dict() if self.mtp else None,
            "max_tokens": [p.to_dict() for p in self.max_tokens],
            "speedup": self.speedup,
            "comparison_valid": self.comparison_valid,
            "notes": list(self.notes),
        }


def _copy_cfg(base: LoadConfiguration, context: int | None) -> LoadConfiguration:
    data = base.to_dict()
    for key in (
        "speculative_draft_mtp",
        "speculative_draft_simple",
        "speculative_draft_model",
        "speculative_draft_max_tokens",
    ):
        data.pop(key, None)
    cfg = LoadConfiguration(
        **{k: v for k, v in data.items() if hasattr(LoadConfiguration, k)}
    )
    cfg.context_length = context if context is not None else base.context_length
    return cfg


def _with_mtp(
    cfg: LoadConfiguration, enabled: bool, max_tokens: int | None = None
) -> LoadConfiguration:
    data = cfg.to_dict()
    data["speculative_draft_mtp"] = enabled
    out = LoadConfiguration(
        **{k: v for k, v in data.items() if hasattr(LoadConfiguration, k)}
    )
    out.speculative_draft_simple = None
    out.speculative_draft_model = None
    out.speculative_draft_max_tokens = max_tokens
    return out


def _vram_used_mb() -> float | None:
    try:
        for info in gpu_free_mb():
            if "error" not in info:
                return float(info["total_mb"]) - float(info["free_mb"])
    except Exception as exc:  # noqa: BLE001 - best effort only
        logger.debug("VRAM read failed", error=str(exc))
    return None


async def _probe(
    client, model_id: str, reps: int, probe_tokens: int
) -> tuple[list[float], list[float], list[str]]:
    speeds: list[float] = []
    ttfts: list[float] = []
    errors: list[str] = []
    for _ in range(max(1, reps)):
        try:
            out = await client.chat_completion(
                model=model_id,
                input_text=PROBE_PROMPT,
                temperature=PROBE_TEMPERATURE,
                max_output_tokens=probe_tokens,
            )
        except Exception as exc:  # noqa: BLE001 - a failed probe is recorded
            message = str(exc)
            if message not in errors:
                errors.append(message)
            logger.debug("MTP probe failed", error=message)
            continue
        stats = (out or {}).get("_stats") or {}
        tok = float(stats.get("tokens_per_second") or 0)
        if tok > 0:
            speeds.append(tok)
        ttft = stats.get("estimated_ttft_ms") or stats.get("ttft_ms")
        if ttft:
            try:
                ttfts.append(float(ttft))
            except (TypeError, ValueError):
                pass
    return speeds, ttfts, errors


async def _applied_config(client, model_id: str, result, applied) -> LoadConfiguration | None:
    cfg = getattr(result, "loaded_config", None)
    if cfg is None:
        try:
            for inst in await client.get_loaded_instances():
                if inst.get("model") == model_id:
                    echo = inst.get("config") or {}
                    cfg = LoadConfiguration(
                        **{k: v for k, v in echo.items() if hasattr(LoadConfiguration, k)}
                    )
                    break
        except Exception as exc:  # noqa: BLE001 - best effort echo read
            logger.debug("Instance echo read failed", error=str(exc))
    if cfg is None and applied:
        cfg = LoadConfiguration(
            **{k: v for k, v in applied.items() if hasattr(LoadConfiguration, k)}
        )
    return cfg


def _echo_probe_model(client) -> str | None:
    """The small model ``connect()`` legitimately loads to probe the echo."""
    try:
        models = list(getattr(client, "_models_cache", []) or [])
        cands = [
            m for m in models
            if "embed" not in (getattr(m, "id", "") or "").lower()
        ]
        if not cands:
            return None
        return min(cands, key=lambda m: getattr(m, "size_bytes", 0) or 0).id
    except Exception as exc:  # noqa: BLE001 - best effort
        logger.debug("Echo probe detection failed", error=str(exc))
        return None


async def _foreign_model(client, model_id: str) -> str | None:
    allowed = _echo_probe_model(client)
    try:
        for inst in await client.get_loaded_instances():
            loaded = inst.get("model")
            if loaded and loaded != model_id and loaded != allowed:
                return str(loaded)
    except Exception as exc:  # noqa: BLE001 - best effort guard
        logger.debug("Loaded-instance check failed", error=str(exc))
    return None


async def _load_and_probe(
    client,
    model_id: str,
    cfg: LoadConfiguration,
    label: str,
    reps: int,
    probe_tokens: int,
) -> MtpProbe:
    probe = MtpProbe(label=label, ok=False, mtp=cfg.speculative_draft_mtp)
    started = time.monotonic()
    try:
        result, channel, applied = await load_with_channel(
            client, model_id, cfg, gpu_via_cli=cfg.gpu_ratio is not None
        )
        probe.load_channel = channel
        if not getattr(result, "success", False):
            probe.error = getattr(result, "error", None) or "load failed"
            return probe
        probe.load_time_ms = round((time.monotonic() - started) * 1000, 1)
        applied_cfg = await _applied_config(client, model_id, result, applied)
        probe.applied_config = applied_cfg.to_dict() if applied_cfg else dict(applied or {})
        probe.echo_mtp = getattr(applied_cfg, "speculative_draft_mtp", None)
        probe.peak_vram_mb = _vram_used_mb()
        samples, ttfts, errors = await _probe(client, model_id, reps, probe_tokens)
        if errors and not probe.error:
            probe.error = " | ".join(errors[:2])
        probe.samples = samples
        if samples:
            probe.tok_s_median = statistics.median(samples)
            probe.ok = True
        if ttfts:
            probe.ttft_ms_median = statistics.median(ttfts)
        if cfg.gpu_ratio is not None:
            ratio = (applied or {}).get("gpu_ratio")
            if ratio is None or float(ratio) != float(cfg.gpu_ratio):
                probe.warnings.append("requested gpu_ratio was not applied")
        if channel == "CLI":
            probe.warnings.append(
                "flash_attention/batch settings are REST-only and were not applied"
            )
    finally:
        try:
            probe.unloaded = bool(await client.ensure_unloaded(model_id))
        except Exception as exc:  # noqa: BLE001
            probe.unloaded = False
            probe.warnings.append(f"unload failed: {exc}")
        if not probe.unloaded:
            probe.warnings.append(f"unload failed after {label}")
    return probe


async def run_mtp_ab(
    client,
    model_id: str,
    base_cfg: LoadConfiguration,
    *,
    context: int | None = None,
    max_tokens_variants: tuple[int, ...] = (),
    reps: int = 3,
    probe_tokens: int = 128,
) -> MtpAbReport:
    report = MtpAbReport(
        model=model_id,
        probe={"reps": reps, "tokens": probe_tokens, "temperature": PROBE_TEMPERATURE},
        config=_copy_cfg(base_cfg, context).to_dict(),
    )
    report.notes.append("quality not measured")

    foreign = await _foreign_model(client, model_id)
    if foreign:
        report.notes.append(f"foreign model loaded: {foreign}")
        return report

    try:
        started_ok = bool(await client.ensure_unloaded(model_id))
    except Exception as exc:  # noqa: BLE001
        started_ok = False
        report.notes.append(f"pre-unload failed: {exc}")
    if not started_ok:
        return report

    base = _copy_cfg(base_cfg, context)
    report.baseline = await _load_and_probe(
        client, model_id, _with_mtp(base, False), "baseline", reps, probe_tokens
    )
    report.notes.extend(report.baseline.warnings)
    if not report.baseline.ok or not report.baseline.unloaded:
        return report
    if report.baseline.echo_mtp is not False:
        report.notes.append("baseline echo did not prove MTP was off")
        return report

    report.mtp = await _load_and_probe(
        client, model_id, _with_mtp(base, True), "mtp", reps, probe_tokens
    )
    report.notes.extend(report.mtp.warnings)
    for n in max_tokens_variants:
        variant = await _load_and_probe(
            client,
            model_id,
            _with_mtp(base, True, max_tokens=n),
            f"mtp_max_{n}",
            reps,
            probe_tokens,
        )
        report.max_tokens.append(variant)
        report.notes.extend(variant.warnings)
        if not variant.ok or not variant.unloaded:
            break

    probes = [report.baseline, report.mtp]
    ratio_mismatch = any(
        "gpu_ratio" in warning
        for probe in probes
        if probe is not None
        for warning in probe.warnings
    )
    if ratio_mismatch:
        report.notes.append("comparison invalid: requested gpu_ratio was not applied")
    if (
        all(
            p is not None
            and p.ok
            and p.unloaded
            and p.tok_s_median is not None
            and p.tok_s_median > 0
            for p in probes
        )
        and report.mtp.echo_mtp is True
        and not ratio_mismatch
    ):
        report.comparison_valid = True
        report.speedup = round(report.mtp.tok_s_median / report.baseline.tok_s_median, 3)
    else:
        report.notes.append("MTP arm echo did not prove MTP was on or a probe failed")
    return report
