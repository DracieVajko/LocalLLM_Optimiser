"""Bring the values saved in Settings into the running program.

The settings table is filled by the desktop window and the web page. Everything
below ``lm_optimizer.config`` reads the global ``config`` object, so saved values
have to be copied there; otherwise a field could be saved and never used.

Precedence: an environment variable always wins, because it is the explicit
choice of whoever started this process. The value chosen in Settings comes
next, then the ``.env`` file, then the built-in default. A stored value that
still equals what a new database starts with was not chosen by anyone.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from lm_optimizer.config import Config, config
from lm_optimizer.database.manager import SEEDED_SETTINGS
from lm_optimizer.services.best_effort import log_best_effort

_LOOPBACK = {"127.0.0.1", "localhost", "::1"}
PROFILES = ("speed", "balanced", "context", "quality")
_FALSE = {"0", "false", "no", "off", ""}


def _number(low: float, high: float, kind: Callable[[Any], Any] = float) -> Callable[[str], Any]:
    def parse(raw: str) -> Any:
        value = kind(float(raw))
        if not low <= value <= high:
            raise ValueError(f"{raw!r} is outside {low}-{high}")
        return value

    return parse


def _profile(raw: str) -> str:
    if raw not in PROFILES:
        raise ValueError(f"unknown profile {raw!r}")
    return raw


#: setting key -> (config section, attribute, environment variable, parser).
#: An empty saved value means "automatic" and restores the start-up default.
BINDINGS: dict[str, tuple[str, str, str, Callable[[str], Any]]] = {
    "gpu_vram_gb": ("hardware", "gpu_vram_gb", "HW_GPU_VRAM_GB", _number(0.1, 4096)),
    "system_ram_gb": ("hardware", "system_ram_gb", "HW_SYSTEM_RAM_GB", _number(0.5, 65536)),
    "gpu_name": ("hardware", "gpu_name", "HW_GPU_NAME", str),
    "default_profile": ("optimization", "default_profile", "OPT_DEFAULT_PROFILE", _profile),
    "default_quality_threshold": (
        "optimization", "minimum_quality_score", "OPT_MINIMUM_QUALITY_SCORE", _number(0.0, 1.0),
    ),
    "default_benchmark_repetitions": (
        "optimization", "benchmark_runs", "OPT_BENCHMARK_RUNS", _number(1, 10, int),
    ),
    "default_validation_repetitions": (
        "optimization", "validation_runs", "OPT_VALIDATION_RUNS", _number(1, 10, int),
    ),
    "auto_unload_after_tests": (
        "safety", "auto_unload_between_tests", "SAFETY_AUTO_UNLOAD_BETWEEN_TESTS",
        lambda raw: raw.strip().lower() not in _FALSE,
    ),
    "timeout_seconds": ("lm_studio", "timeout", "LM_STUDIO_TIMEOUT", _number(10, 7200)),
    "web_port": ("web_ui", "port", "WEB_UI_PORT", _number(1024, 65535, int)),
}

_startup: dict[str, Any] = {}


def apply_saved_settings(target: Config | None = None) -> None:
    """Copy saved values into ``config``. A bad stored value is skipped."""
    from lm_optimizer.database.repositories import settings_repo

    target = target or config
    try:
        saved = {key: item["value"] for key, item in settings_repo.get_all().items()}
    except Exception as exc:
        log_best_effort("read saved settings", exc)
        return
    before = (target.hardware.gpu_vram_gb, target.hardware.system_ram_gb, target.hardware.gpu_name)
    for key, (section_name, attribute, variable, parse) in BINDINGS.items():
        if key not in saved or os.environ.get(variable):
            continue
        section = getattr(target, section_name)
        default = _startup.setdefault(key, getattr(section, attribute))
        raw = str(saved[key] or "").strip()
        built_in = type(section).model_fields[attribute].default
        if default != built_in and raw == SEEDED_SETTINGS.get(key):
            raw = ""  # the .env file set it, and nobody chose the stored seed
        try:
            setattr(section, attribute, parse(raw) if raw else default)
        except (TypeError, ValueError) as exc:
            log_best_effort(f"saved setting {key} ignored", exc)
    after = (target.hardware.gpu_vram_gb, target.hardware.system_ram_gb, target.hardware.gpu_name)
    if before != after:
        from lm_optimizer.services.host.hardware import hardware_detector

        hardware_detector.forget()


def lm_studio_url() -> str:
    """The LM Studio address in use, with the same precedence as above."""
    from lm_optimizer.database.repositories import settings_repo

    configured = config.lm_studio.base_url
    if os.environ.get("LM_STUDIO_BASE_URL"):
        return configured
    saved = (settings_repo.get("lm_studio_url", "") or "").strip().rstrip("/")
    return configured if saved in ("", SEEDED_SETTINGS["lm_studio_url"]) else saved


def host_allowed(host: str) -> bool:
    """A saved address may only be this computer, unless remote mode is on."""
    return host.strip().lower() in _LOOPBACK or os.environ.get("LM_OPTIMIZER_ALLOW_REMOTE") == "1"


def repetition_defaults(run_preset: str) -> dict[str, int]:
    """Saved repeat counts for a run that did not choose its own.

    ``quick`` promises a short run and ``custom`` carries explicit values, so
    neither is changed.
    """
    if run_preset in {"quick", "custom"}:
        return {}
    highest = config.optimization.validation_runs
    return {
        "benchmark_repetitions": config.optimization.benchmark_runs,
        "validation_repetitions_min": min(2, highest),
        "validation_repetitions_max": highest,
    }
