"""User-chosen executable paths for external components.

Kept separate from :mod:`lm_optimizer.services.components` so the individual
finders (Blender, CAD, browser...) can consult the saved path without importing
the installer code.
"""

from __future__ import annotations

from pathlib import Path

_KEY = "component_path_{}"


def configured_path(component_id: str) -> str:
    """Return the saved path when it still points to a file, otherwise ``""``."""
    raw = stored_path(component_id)
    return raw if raw and Path(raw).is_file() else ""


def stored_path(component_id: str) -> str:
    """Return the saved path even when the file has disappeared since."""
    try:
        from lm_optimizer.database.repositories import settings_repo

        return (settings_repo.get(_KEY.format(component_id), "") or "").strip()
    except Exception:  # noqa: BLE001 - a missing database means "no override"
        return ""


def store_path(component_id: str, path: str) -> None:
    from lm_optimizer.database.repositories import settings_repo

    settings_repo.set(_KEY.format(component_id), path)
