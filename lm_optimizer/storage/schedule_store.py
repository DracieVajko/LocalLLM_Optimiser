"""Atomic JSON persistence for scheduler jobs and daemon state."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_STATE: dict[str, Any] = {
    "daemon": {},
    "quiet": {"enabled": False, "start": "23:00", "end": "06:00"},
    "paused_run_ids": [],
}


def _load(path: Path, default: Any) -> Any:
    if not path.is_file():
        return json.loads(json.dumps(default))
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return json.loads(json.dumps(default))
    if not isinstance(data, dict):
        return json.loads(json.dumps(default))
    return data


def load_jobs(path: Path) -> list[dict[str, Any]]:
    data = _load(path, {"version": 1, "jobs": []})
    jobs = data.get("jobs") or []
    return [j for j in jobs if isinstance(j, dict)]


def save_jobs(path: Path, jobs: list[dict[str, Any]]) -> None:
    _atomic(path, {"version": 1, "jobs": jobs})


def load_state(path: Path) -> dict[str, Any]:
    data = _load(path, DEFAULT_STATE)
    for key, value in json.loads(json.dumps(DEFAULT_STATE)).items():
        data.setdefault(key, value)
    return data


def save_state(path: Path, state: dict[str, Any]) -> None:
    _atomic(path, state)


def _atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
