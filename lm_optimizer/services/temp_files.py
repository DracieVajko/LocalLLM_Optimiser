"""The program's own temporary files: made, removed and counted in one place.

Every temporary file or folder is called ``llmoptimiser-<kind>-<pid>-<random>``
and lies directly in the temporary folder of the system. The name says whose it
is, so nothing of another program is ever touched, and the process number says
whether the instance that made it still runs.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psutil

from lm_optimizer.logging_config import get_logger
from lm_optimizer.paths import data_default

logger = get_logger(__name__)

PREFIX = "llmoptimiser-"
#: Names of versions before 1.13. They carry no process number.
_OLD_PREFIXES = ("lmopt-code-", "lm-blender-")
_OWNER = re.compile(rf"^{PREFIX}[a-z]+-(\d+)-")
MAX_AGE_S = 24 * 3600.0
#: A file of this process that is younger than this may still be in use.
_FRESH_S = 600.0
_REMOVE_TRIES = 20

_open: set[str] = set()
_guard = threading.Lock()


def temp_prefix(kind: str) -> str:
    """Start of the name for a temporary file; ``kind`` is a short word."""
    return f"{PREFIX}{kind}-{os.getpid()}-"


@contextmanager
def temp_folder(kind: str) -> Iterator[str]:
    """A folder that is gone afterwards, also after an error."""
    path = tempfile.mkdtemp(prefix=temp_prefix(kind))
    with _guard:
        _open.add(path)
    try:
        yield path
    finally:
        # A program that has just ended can hold its files for a moment.
        removed = _remove(Path(path), tries=_REMOVE_TRIES)
        with _guard:
            _open.discard(path)
        if not removed:
            logger.warning("Temporary folder stays until the next start", folder=Path(path).name)


def _writable(path: Path) -> None:
    for folder, _, files in os.walk(path):
        for name in files:
            try:
                target = os.path.join(folder, name)
                if not os.path.islink(target):
                    os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                continue


def _remove(path: Path, tries: int = 1) -> bool:
    """Links are not followed: ``rmtree`` removes a link inside, not its target."""
    for attempt in range(tries):
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
        except FileNotFoundError:
            pass
        except OSError:
            if attempt == 0:
                _writable(path)
        if not path.exists():
            return True
        if attempt + 1 < tries:
            time.sleep(0.25)
    return False


def _size(path: Path) -> int:
    try:
        if not path.is_dir():
            return path.lstat().st_size
    except OSError:
        return 0
    total = 0
    for folder, _, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(folder, name)).st_size
            except OSError:
                continue
    return total


def _used(path: Path, info: os.stat_result) -> bool:
    """Whether a running instance may still need it. Unknown counts as used."""
    age = time.time() - info.st_mtime
    owner = _OWNER.match(path.name)
    if owner is None:
        return age < MAX_AGE_S
    pid = int(owner.group(1))
    if pid == os.getpid():
        with _guard:
            return str(path) in _open or age < _FRESH_S
    try:
        # A process that started later only got the same number again.
        return psutil.Process(pid).create_time() <= info.st_mtime
    except psutil.NoSuchProcess:
        return False
    except (psutil.Error, OverflowError):
        return True


def _leftovers() -> list[tuple[Path, os.stat_result]]:
    """Own files and folders in the temporary folder that nobody uses."""
    found = []
    try:
        entries = list(Path(tempfile.gettempdir()).iterdir())
    except OSError:
        return []
    for path in entries:
        if not path.name.startswith((PREFIX, *_OLD_PREFIXES)):
            continue
        try:
            info = path.lstat()
        except OSError:
            continue
        # A shared /tmp: only what this user made, and never through a link.
        if stat.S_ISLNK(info.st_mode) or (hasattr(os, "getuid") and info.st_uid != os.getuid()):
            continue
        if not _used(path, info):
            found.append((path, info))
    return found


def _end_orphans() -> int:
    """End hidden browsers whose LLMOptimiser was killed during a screenshot.

    They would run for ever and hold their profile. Such a browser is known by
    the profile folder on its command line, which only this program creates.
    """
    root = Path(tempfile.gettempdir()).resolve()
    ended = []
    for process in psutil.process_iter(["name"]):
        if not re.match(r"(?i)chrom|google-chrome|msedge|microsoft-edge|brave", process.info["name"] or ""):
            continue
        try:
            for argument in process.cmdline():
                profile = Path(argument.removeprefix("--user-data-dir="))
                if (
                    argument.startswith("--user-data-dir=")
                    and profile.name.startswith(f"{PREFIX}browser-")
                    and profile.parent.resolve() == root
                    and profile.is_dir()
                    and not _used(profile, profile.lstat())
                ):
                    process.kill()
                    ended.append(process)
        except (psutil.Error, OSError):
            continue
    psutil.wait_procs(ended, timeout=5)
    return len(ended)


def _previews() -> list[Path]:
    """Saved pictures of results. They are drawn again when they are needed."""
    folder = data_default("previews")
    return [path for path in folder.glob("*.png") if path.is_file() and not path.is_symlink()]


def usage() -> dict[str, Any]:
    paths = [path for path, _ in _leftovers()] + _previews()
    return {"bytes": sum(_size(path) for path in paths), "items": len(paths)}


def clear() -> dict[str, Any]:
    """Remove everything ``usage`` counts; say what was freed and what stayed."""
    from lm_optimizer.services.run_preview import drawing

    freed = removed = left = 0
    _end_orphans()
    with drawing:
        for path in [path for path, _ in _leftovers()] + _previews():
            size = _size(path)
            if _remove(path, tries=3):
                freed, removed = freed + size, removed + 1
            else:
                freed, left = freed + max(0, size - _size(path)), left + 1
    logger.info("Temporary files removed", freed_bytes=freed, removed=removed, left=left)
    return {"freed_bytes": freed, "removed": removed, "left": left}


def remove_old() -> int:
    """At the start: leftovers of crashed instances that are older than a day."""
    _end_orphans()
    limit = time.time() - MAX_AGE_S
    old = [path for path, info in _leftovers() if info.st_mtime < limit]
    removed = sum(_remove(path) for path in old)
    if old:
        logger.info("Old temporary files removed", removed=removed, left=len(old) - removed)
    return removed
