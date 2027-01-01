"""Read-only data collection for the ``lab mtp-models`` listing.

Sources: ``lms ls --json``, the LM Studio GGUF metadata cache (or its
preserved backup), existing ``mtp-ab-*.json`` reports and the optimizer DB.
Nothing here loads a model or starts a test.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import psutil

from lm_optimizer.paths import state_root
from lm_optimizer.services.host import lms_cli

ROOT = state_root()
DB_PATH = ROOT / "data" / "optimizer.db"
OUT_DIR = ROOT / "data" / "mtp-configs"
BLOCKLIST = frozenset(
    {
        "thinkingmachines/inkling-2-mini",
        "nvidia-nemotron-3.5-bolt-74b-a9b",
    }
)


def _home() -> Path:
    return Path.home()


def _live_cache() -> Path:
    return _home() / ".lmstudio" / ".internal" / "gguf-metadata-cache.json"


def _backup_caches() -> list[Path]:
    return sorted(
        (ROOT / ".local-tools").glob("cache-backup-*/gguf-metadata-cache.json"),
        reverse=True,
    )


def lm_studio_running() -> bool:
    """``lms`` starts LM Studio when it is closed, so look before calling it."""
    names = ("lm studio", "lm-studio", "llmster")
    return any(
        str(process.info["name"] or "").lower().startswith(names)
        for process in psutil.process_iter(["name"])
    )


def list_lms_models(*, may_start: bool = True) -> list[dict[str, Any]]:
    """Downloaded models. With ``may_start=False`` a closed LM Studio stays closed."""
    if not may_start and not lm_studio_running():
        return []
    code, text = lms_cli.run_lms("ls", "--json", timeout=30)
    if code != 0:
        return []
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return []
    if isinstance(data, dict):
        data = data.get("models") or data.get("data") or []
    return [m for m in data if isinstance(m, dict)]


def load_mtp_support() -> dict[str, bool]:
    for path in [_live_cache(), *_backup_caches()]:
        if not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            entries = (payload.get("json") or {}).get("map") or []
            found: dict[str, bool] = {}
            for gguf_path, info in entries:
                metadata = (info or {}).get("metadata") or {}
                if "supportsMtp" in metadata:
                    found[str(gguf_path)] = bool(metadata["supportsMtp"])
            if found:
                return found
        except Exception:
            continue
    return {}


def collect_reports() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for path in sorted((ROOT / "results").glob("mtp-ab-*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        model = data.get("model")
        if not model:
            continue
        previous = out.get(model)
        if not previous or (data.get("created_at") or "") > (previous.get("created_at") or ""):
            out[model] = {
                "speedup": data.get("speedup"),
                "comparison_valid": data.get("comparison_valid"),
                "created_at": data.get("created_at"),
                "path": str(path),
            }
    return out


def _support_key(model: dict[str, Any], support: dict[str, bool]) -> str | None:
    path = str(model.get("path") or "")
    if path in support:
        return path
    name = Path(path).name
    if name:
        for key in support:
            if Path(key).name == name:
                return key
    model_key = str(model.get("modelKey") or "")
    if model_key:
        for key in support:
            if model_key.lower() in key.lower():
                return key
    return None


def _name(model: dict[str, Any], model_id: str) -> str:
    """What to show: a model from a download cache has a hash for its id."""
    name = str(model.get("displayName") or "") or model_id
    quant = str((model.get("quantization") or {}).get("name") or "")
    return f"{name} {quant}".strip()


def resolve_config(model_id: str) -> Path | None:
    if not DB_PATH.is_file():
        return None
    try:
        conn = sqlite3.connect(DB_PATH)
        rows = conn.execute(
            "SELECT c.config_json FROM configurations c "
            "JOIN runs r ON r.id = c.run_id WHERE r.model_id = ? "
            "ORDER BY c.rowid DESC",
            (model_id,),
        ).fetchall()
        conn.close()
    except Exception:
        return None
    for (raw,) in rows:
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if "gpu_ratio" not in data:
            continue
        data.pop("generation", None)
        try:
            OUT_DIR.mkdir(parents=True, exist_ok=True)
            safe = "".join(ch if ch.isalnum() or ch in ".-_" else "-" for ch in model_id)
            path = OUT_DIR / f"{safe}.json"
            path.write_text(json.dumps(data, indent=2), encoding="utf-8")
            return path
        except Exception:
            return None
    return None


def load_draft_compat() -> dict[str, list[str]]:
    """Compatible separate draft models, keyed by GGUF basename."""
    out: dict[str, list[str]] = {}
    for path in sorted((ROOT / ".local-tools").glob("cache-backup-*/draft-model-compatibility-cache.json"), reverse=True):
        try:
            entries = (json.loads(path.read_text(encoding="utf-8")).get("json") or {}).get("map") or []
        except Exception:
            continue
        for model_path, details in entries:
            names = []
            for detail in details or []:
                names += [str(x) for x in ((detail or {}).get("compatibleDraftModelIdentifiers") or [])]
            out[Path(str(model_path)).name] = names
        if out:
            return out
    return out


def build_rows(
    models: list[dict[str, Any]],
    support: dict[str, bool],
    reports: dict[str, dict[str, Any]],
    *,
    include_all: bool = False,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    draft_compat = load_draft_compat()
    for model in models:
        model_id = str(model.get("modelKey") or model.get("id") or "")
        if model_id in BLOCKLIST and not include_all:
            continue
        key = _support_key(model, support)
        mtp = "unknown" if key is None else ("yes" if support[key] else "no")
        report = reports.get(model_id) or {}
        tested = "yes" if report.get("created_at") else "no"
        valid = bool(report.get("comparison_valid")) and report.get("speedup") is not None
        speedup = report.get("speedup") if valid else None
        if valid:
            recommendation = (
                "keep MTP on" if speedup > 1
                else ("keep MTP off" if speedup < 1 else "no difference")
            )
        else:
            recommendation = "not tested"
        command = ""
        if mtp == "yes":
            config = resolve_config(model_id)
            if config is not None:
                command = f"python -m lm_optimizer lab mtp --model {model_id} --config {config}"
            else:
                command = f"python -m lm_optimizer lab mtp --model {model_id} --config <json with gpu_ratio>"
        model_path = str(model.get("path") or "")
        rows.append(
            {
                "model": model_id,
                "name": _name(model, model_id),
                "draft_models": draft_compat.get(Path(model_path).name, []),
                "on_disk": True,
                "size_gb": round(float(model.get("sizeBytes") or 0) / 1e9, 2),
                "mtp": mtp,
                "tested": tested,
                "speedup": speedup,
                "recommendation": recommendation,
                "command": command,
            }
        )
    return rows
