"""Where program files and user data live.

Two roots are kept apart:

* :func:`resource_root` holds read-only files shipped with the program
  (``benchmarks/``, ``skills/``, ``prompts/`` and the UI inside the package).
* :func:`state_root` holds everything the program writes (``data/``,
  ``results/``, ``logs/``).

In a source checkout both are the repository root. The packaged engine has no
repository: its resources are inside the bundle and its data goes to one folder
per user, the same one the desktop window uses.

This module must stay free of project imports: ``lm_optimizer.config`` needs it.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

HOME_ENV = "LM_OPTIMIZER_HOME"


def is_frozen() -> bool:
    """True inside the packaged engine, which contains its own Python."""
    return bool(getattr(sys, "frozen", False))


def package_dir() -> Path:
    return Path(__file__).resolve().parent


def resource_root() -> Path:
    """Folder that contains ``benchmarks/``, ``skills/`` and ``prompts/``."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)).resolve()
    return package_dir().parent


def user_data_dir() -> Path:
    """Per-user folder of an installed copy (mirrored in ``desktop/src/engine.rs``)."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        return Path(base) / "LLMOptimiser" if base else Path.home() / "AppData/Local/LLMOptimiser"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "LLMOptimiser"
    base = os.environ.get("XDG_DATA_HOME")
    return (Path(base) if base else Path.home() / ".local" / "share") / "llmoptimiser"


def custom_home() -> Path | None:
    """The folder chosen with ``LM_OPTIMIZER_HOME``, if any."""
    raw = (os.environ.get(HOME_ENV) or "").strip()
    return Path(raw).expanduser().resolve() if raw else None


def state_root() -> Path:
    """Folder that contains ``data/`` and ``results/``."""
    return custom_home() or (user_data_dir() if is_frozen() else package_dir().parent)


def data_default(*parts: str) -> Path:
    """Default for a configurable path below ``data/``.

    A source checkout keeps the historical behaviour (relative to the current
    folder); an installed copy or an explicit home never depends on it.
    """
    if custom_home() or is_frozen():
        return state_root().joinpath("data", *parts)
    return Path("data", *parts).resolve()


def enter_state_root() -> None:
    """Make relative ``results/`` and ``data/`` paths land in the data folder."""
    if custom_home() or is_frozen():
        root = state_root()
        root.mkdir(parents=True, exist_ok=True)
        os.chdir(root)


def which(name: str) -> str | None:
    """Find an installed program without ever looking in the current folder.

    ``shutil.which`` looks there first on Windows, so a planted ``git.exe`` in a
    downloaded folder would run instead of the installed one. A name that is
    already a path is checked as it is.
    """
    if Path(name).is_absolute():
        return shutil.which(name)
    if Path(name).name != name:
        return None
    for folder in _path_folders():
        for candidate in _program_files(folder, name):
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    return None


def _path_folders() -> list[Path]:
    raw = os.environ.get("PATH", "").split(os.pathsep)
    return [Path(entry) for entry in raw if entry and Path(entry).is_absolute()]


def _program_files(folder: Path, name: str) -> list[Path]:
    if sys.platform != "win32" or Path(name).suffix:
        return [folder / name]
    endings = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";")
    return [folder / f"{name}{ending}" for ending in endings if ending]
