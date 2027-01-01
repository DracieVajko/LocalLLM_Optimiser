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
from lm_optimizer.services.token_usage import add_usage, usage_of_row

MAX_TEXT = 400_000
_ATTEMPT = re.compile(r"^===== attempt (\d+)(?: check (\d+))?( done)? =====\r?\n", re.MULTILINE)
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
        {
            "attempt": int(mark.group(1)),
            # The model looked at its own work: which time, and did it leave it as it was?
            "check": int(mark.group(2) or 0),
            "done": bool(mark.group(3)),
            "text": text[mark.end() : end].strip(),
        }
        for mark, end in zip(marks, ends, strict=True)
    ]


def _files(base: Path, folder: Path) -> list[dict[str, Any]]:
    from lm_optimizer.services.open_result import OPENABLE  # it needs this module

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
                "opens": "app" if path.suffix.lower() in OPENABLE else "browser",
            }
        )
    return found[:200]


def _debug(folder: Path) -> dict[str, Any]:
    try:
        value = json.loads((folder / "debug.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


#: Results of a check that say nothing to a person, in plain words.
PLAIN_REASONS = {
    "miss": "The answer does not contain what this check looks for.",
    "forbidden pattern present": "The answer contains something it must not contain.",
    "invalid json": "The answer is not valid JSON.",
    "missing keys": "Some of the required values are missing.",
    "no .stl artifact": "No 3D part was made.",
    "exit=1": "The program ended with an error.",
    "nothing was reported": "The answer reports nothing at all.",
}
#: The same for results with values. The pages translate the text and then put
#: the values in, so a text here needs an entry in every dictionary.
REASON_PATTERNS = tuple(
    (re.compile(pattern), text)
    for pattern, text in (
        (r"^answered (.*), right is (.*)$", "The model answered {}, right is {}."),
        (r"^missed the bug on line (\d+)$", "The bug on line {} was not found."),
        (r"^safe lines reported: (.+)$", "Safe code was reported as a bug, on line: {}."),
        (r"^missing=\[(.+)\]$", "These files are missing: {}."),
        (r"^(\d+) words \(min (\d+)\)$", "The answer has {} words, it needs at least {}."),
        (r"^components=(\d+) expected (\d+)", "The part is made of {} loose pieces instead of {}."),
        (r"^x=(\S+) expected (\S+)$", "The length is {} mm instead of {} mm."),
        (r"^y=(\S+) expected (\S+)$", "The width is {} mm instead of {} mm."),
        (r"^z=(\S+) expected (\S+)$", "The height is {} mm instead of {} mm."),
    )
)


def explain(detail: str) -> list[dict[str, Any]]:
    """The result of a check as sentences: ``{"text": ..., "args": [...]}``."""
    if detail in PLAIN_REASONS:
        return [{"text": PLAIN_REASONS[detail], "args": []}]
    parts = [detail]
    if detail.startswith("tris="):
        # Mesh numbers first, then what is wrong with them.
        parts = [part.strip() for part in detail.split(" | ")[0].split(";")[1:]] or [detail]
    sentences = []
    for part in parts:
        for pattern, text in REASON_PATTERNS:
            found = pattern.match(part)
            if found:
                sentences.append({"text": text, "args": [value.replace("'", "") for value in found.groups()]})
                break
        else:
            if part:
                sentences.append({"text": part, "args": []})
    return sentences


def _reasons(attempt: dict[str, Any], stderr: str) -> dict[str, str]:
    """Why the checks of an attempt failed, by name."""
    details = attempt.get("check_details")
    if not isinstance(details, dict):
        # Older runs: one line "name (reason); name (reason)", cut at 300 characters.
        text, details = str(attempt.get("error") or ""), {}
        names = [name for name in attempt.get("failing_checks") or [] if f"{name} (" in text]
        starts = sorted((text.index(f"{name} ("), name) for name in names)
        for number, (start, name) in enumerate(starts):
            end = starts[number + 1][0] if number + 1 < len(starts) else len(text)
            details[name] = text[start + len(name) + 2 : end].rstrip("; ").removesuffix(")")
    reasons = {str(name): str(why) for name, why in details.items()}
    last_words = stderr.strip()[-600:]
    for name in ("model_runs", "script_runs", "exit_zero"):
        if last_words and name in (attempt.get("failing_checks") or []):
            reasons[name] = last_words
    return reasons


def _worth(task: Any) -> dict[str, float]:
    """The points (of 100) each check of a task is worth."""
    groups = {name: weight for name, weight in (task.score_weights or {}).items()}
    used = {check.group for check in task.checks}
    whole = sum(weight for name, weight in groups.items() if name in used)
    worth = {}
    for check in task.checks:
        if groups:
            if check.group not in groups or not whole:
                continue
            share = groups[check.group] / whole
            total = sum(other.weight for other in task.checks if other.group == check.group)
        else:
            share, total = 1.0, sum(other.weight for other in task.checks)
        worth[check.name] = round(100 * share * check.weight / total, 1) if total else 0.0
    return worth


def _checks(
    row: dict[str, Any], attempts: list[dict[str, Any]], stderr: str = ""
) -> list[dict[str, Any]]:
    """Checks of the last attempt. Passed ones are listed only when it is certain.

    The run stores the names that failed. The rest passed - but only if the test
    still has the checks it had then, so another scoring version lists failures only.
    """
    failed = set(row.get("critical_failures") or [])
    critical = set(failed)
    if attempts:
        failed |= set(attempts[-1].get("failing_checks") or [])
    reasons = _reasons(attempts[-1], stderr) if attempts else {}
    worth: dict[str, float] = {}
    checks: list[dict[str, Any]] = []
    scored = str(row.get("status")) == "measured" and (attempts or row.get("final_success"))
    if scored and row.get("scoring_version") == SCORING_VERSION:
        from lm_optimizer.services.sandbox_lab import SANDBOX_TASKS

        task = SANDBOX_TASKS.get(str(row.get("task")))
        worth = _worth(task) if task else {}
        for check in task.checks if task else ():
            checks.append(
                {"name": check.name, "passed": check.name not in failed, "critical": check.critical}
            )
    known = {check["name"] for check in checks}
    checks += [
        {"name": name, "passed": False, "critical": name in critical}
        for name in sorted(failed - known)
    ]
    for check in checks:
        why = "" if check["passed"] else reasons.get(check["name"], "")
        check["reasons"] = explain(why) if why else []
        check["points"] = worth.get(check["name"])
    return sorted(checks, key=lambda check: (check["passed"], not check["critical"]))


def _usage(row: dict[str, Any], answer: dict[str, Any]) -> dict[str, Any] | None:
    """Tokens and seconds of the run; older runs get a sum over their attempts."""
    if isinstance(row.get("usage"), dict):
        return usage_of_row(row)
    written = {part["attempt"]: len(part["text"]) for part in answer["output"]}
    total: dict[str, Any] | None = None
    for attempt in answer["attempts"]:
        total = add_usage(total, usage_of_row(attempt, written.get(attempt.get("attempt"), 0)))
    return total or usage_of_row(row, sum(written.values()))


def run_detail(row: dict[str, Any]) -> dict[str, Any]:
    found = locate(str(row.get("workdir") or ""))
    answer: dict[str, Any] = {
        "run": row, "files_kept": found is not None,
        "files": [], "output": [], "thinking": [], "attempts": [], "usage": None,
    }  # fmt: skip
    stderr = ""
    if found:
        base, folder = found
        debug = _debug(folder)
        final = debug.get("final")
        tries = [item for item in debug.get("attempts") or [] if isinstance(item, dict)]
        stderr = next((str(t.get("stderr_tail") or "") for t in reversed(tries) if "score" in t), "")
        attempts = final.get("attempts") if isinstance(final, dict) else None
        answer.update(
            files=_files(base, folder),
            output=split_attempts(_read(folder / "model_output.txt")),
            thinking=split_attempts(_read(folder / "thinking.log")),
            attempts=[item for item in attempts or [] if isinstance(item, dict)],
        )
    answer["checks"] = _checks(row, answer["attempts"], stderr)
    answer["usage"] = _usage(row, answer)
    return answer
