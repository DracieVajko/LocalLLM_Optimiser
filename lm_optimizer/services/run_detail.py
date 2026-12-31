"""Everything that was kept about one sandbox run, in one answer.

The history row has the numbers; the model's reply, its thinking, the attempts
and the files are in the work folder. This module only reads.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from lm_optimizer.scoring.version import SCORING_VERSION

MAX_TEXT = 400_000
_ATTEMPT = re.compile(r"^===== attempt (\d+) =====\r?\n", re.MULTILINE)
_KINDS = {
    ".html": "page", ".htm": "page", ".stl": "model", ".png": "image", ".jpg": "image",
    ".jpeg": "image", ".gif": "image", ".webp": "image", ".blend": "binary", ".step": "binary",
    ".glb": "binary", ".mp3": "binary", ".wav": "binary", ".zip": "binary",
}  # fmt: skip


def _roots() -> tuple[Path, Path]:
    return Path("results/sandbox"), Path("results/bakeoff")


def locate(workdir: str) -> tuple[Path, Path] | None:
    """``(root, folder)`` of a recorded work folder; None when gone or outside."""
    if not workdir:
        return None
    folder = Path(workdir.replace("\\", "/")).resolve()
    for root in _roots():
        base = root.resolve()
        if folder != base and folder.is_relative_to(base) and folder.is_dir():
            return base, folder
    return None


def _read(path: Path) -> str:
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            return handle.read(MAX_TEXT)
    except OSError:
        return ""


def split_attempts(text: str) -> list[dict[str, Any]]:
    """Cut a sidecar file at its ``===== attempt N =====`` lines."""
    marks = list(_ATTEMPT.finditer(text))
    if not marks:
        return [{"attempt": 0, "text": text.strip()}] if text.strip() else []
    ends = [mark.start() for mark in marks[1:]] + [len(text)]
    return [
        {"attempt": int(mark.group(1)), "text": text[mark.end() : end].strip()}
        for mark, end in zip(marks, ends, strict=True)
    ]


def _files(base: Path, folder: Path) -> list[dict[str, Any]]:
    found = []
    for path in sorted(folder.rglob("*")):
        # A link could lead out of the results folder.
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(base):
            continue
        found.append(
            {
                "name": path.relative_to(folder).as_posix(),
                "path": path.relative_to(base).as_posix(),
                "size": path.stat().st_size,
                "kind": _KINDS.get(path.suffix.lower(), "text"),
            }
        )
    return found[:200]


def _debug(folder: Path) -> dict[str, Any]:
    try:
        value = json.loads((folder / "debug.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _checks(row: dict[str, Any], attempts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Checks of the last attempt. Passed ones are listed only when it is certain.

    The run stores the names that failed. The rest passed - but only if the test
    still has the checks it had then, so another scoring version lists failures only.
    """
    failed = set(row.get("critical_failures") or [])
    critical = set(failed)
    if attempts:
        failed |= set(attempts[-1].get("failing_checks") or [])
    checks: list[dict[str, Any]] = []
    scored = str(row.get("status")) == "measured" and (attempts or row.get("final_success"))
    if scored and row.get("scoring_version") == SCORING_VERSION:
        from lm_optimizer.services.sandbox_lab import SANDBOX_TASKS

        task = SANDBOX_TASKS.get(str(row.get("task")))
        for check in task.checks if task else ():
            checks.append(
                {"name": check.name, "passed": check.name not in failed, "critical": check.critical}
            )
    known = {check["name"] for check in checks}
    checks += [
        {"name": name, "passed": False, "critical": name in critical}
        for name in sorted(failed - known)
    ]
    return sorted(checks, key=lambda check: (check["passed"], not check["critical"]))


def run_detail(row: dict[str, Any]) -> dict[str, Any]:
    found = locate(str(row.get("workdir") or ""))
    answer: dict[str, Any] = {
        "run": row, "files_kept": found is not None,
        "files": [], "output": [], "thinking": [], "attempts": [],
    }  # fmt: skip
    if found:
        base, folder = found
        debug = _debug(folder)
        final = debug.get("final")
        attempts = final.get("attempts") if isinstance(final, dict) else None
        answer.update(
            files=_files(base, folder),
            output=split_attempts(_read(folder / "model_output.txt")),
            thinking=split_attempts(_read(folder / "thinking.log")),
            attempts=[item for item in attempts or [] if isinstance(item, dict)],
        )
    answer["checks"] = _checks(row, answer["attempts"])
    return answer
