"""Open a file a model made in the program the user has for it, or its folder.

Security: the file is model output. Only files inside the results folders are
accepted, no shell is used, and only types that are shown, never run, are
opened. A script (``.py``, ``.js``, ``.bat`` ...) would be started by its
default program, so for those only the folder can be opened. Pages stay with
the isolated viewer route, which takes the file system away from them.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from lm_optimizer.services.run_detail import _roots

#: Types whose default program shows them and does not execute them.
OPENABLE = frozenset(
    ".stl .step .stp .3mf .obj .glb .gltf .ply .blend .png .jpg .jpeg .gif .webp "
    ".txt .md .json .csv .log .sculta .pdf .mp3 .wav".split()
)


class OpenError(ValueError):
    """Why it was not opened, in words for the user."""


def locate_file(file_path: str) -> Path:
    """A result file by its path inside ``results/sandbox`` or ``results/bakeoff``."""
    normalized = (file_path or "").replace("\\", "/")
    for root in _roots():
        base = root.resolve()
        candidate = (base / normalized).resolve()
        if not candidate.is_relative_to(base):
            raise PermissionError("Forbidden path")
        if candidate != base and candidate.exists():
            return candidate
    raise FileNotFoundError(file_path)


def _start(command: list[str]) -> None:
    subprocess.Popen(
        command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )


def open_file(file_path: str) -> None:
    target = locate_file(file_path)
    if not target.is_file():
        raise FileNotFoundError(file_path)
    if target.suffix.lower() not in OPENABLE:
        raise OpenError("This type of file could run as a program. Open its folder instead.")
    try:
        if sys.platform == "win32":
            os.startfile(target)  # noqa: S606 - checked type and place, no shell
        else:
            _start(["open" if sys.platform == "darwin" else "xdg-open", str(target)])
    except OSError:
        raise OpenError("No program is set for this type of file. Open its folder instead.") from None


def open_folder(file_path: str) -> None:
    """Show the file in the file manager, selected where the system can do it."""
    target = locate_file(file_path)
    folder = target if target.is_dir() else target.parent
    try:
        if sys.platform == "win32":
            if target.is_file():
                # Explorer reads its own command line: the quotes belong after the comma.
                # A file name cannot contain a quote on Windows.
                subprocess.Popen(f'explorer.exe /select,"{target}"')  # noqa: S603
            else:
                os.startfile(folder)  # noqa: S606
        elif sys.platform == "darwin":
            _start(["open", "-R", str(target)] if target.is_file() else ["open", str(folder)])
        else:
            _start(["xdg-open", str(folder)])
    except OSError:
        raise OpenError("The folder could not be opened.") from None
