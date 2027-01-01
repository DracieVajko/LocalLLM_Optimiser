"""Judge stored sandbox runs again after a scoring change, without a model.

The complete reply of every attempt is kept in ``model_output.txt``, so a task
whose answer is plain text can be scored again at any time. Results that need a
program (a rendered page, a CAD part) are not touched: their rules are the same.
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from lm_optimizer.scoring.version import SCORING_VERSION
from lm_optimizer.services.run_detail import split_attempts
from lm_optimizer.services.sandbox_history import _history_path, _load_entries, _write_entries
from lm_optimizer.services.sandbox_lab import (
    SANDBOX_TASKS,
    evaluate_attempt,
    postprocess_sandbox_output,
    repair_penalty,
)
from lm_optimizer.services.sandbox_runner import extract_payload

#: Oldest version whose untouched tasks were judged by the same rules as now.
_SAME_RULES_SINCE = 9
_REJUDGED = (
    "language_puzzle",
    "research_synthesis",
    "security_code_review",
    "minecraft_world",
    "minecraft_iterate",
)
#: Found out by running the page. That verdict is kept, only the text is read again.
_FROM_A_RUN = ("renders_content", "plays_without_errors", "vision_verify")
_MISSING_PROGRAM = "'sculta' is not recognized"


def _debug(folder: Path) -> dict[str, Any]:
    try:
        value = json.loads((folder / "debug.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _judge_again(
    row: dict[str, Any], folder: Path, debug: dict[str, Any], kept: list[tuple[Path, str]]
) -> bool:
    """Score the stored replies with today's checks; False when they are gone."""
    task = SANDBOX_TASKS.get(str(row.get("task")))
    try:
        replies = split_attempts((folder / "model_output.txt").read_text(encoding="utf-8"))
    except OSError:
        return False
    # What the model handed in: its last correction of each attempt.
    replies = list({r["attempt"]: r for r in replies if not r.get("done")}.values())
    if task is None or not replies:
        return False
    attempts = debug.get("attempts") if isinstance(debug.get("attempts"), list) else []
    ran = [check.name for check in task.checks if check.name in _FROM_A_RUN]
    if ran and len(attempts) < len(replies):
        return False
    judged, files = [], []
    for number, reply in enumerate(replies):
        text = postprocess_sandbox_output(
            task.id, extract_payload(reply["text"], task.artifacts[0])
        )
        files.append(text)
        # The picture judge is optional: without its complaint nothing says that it ran.
        known = {
            name: (False, "") if name in (attempts[number].get("failing") or [])
            else (True if name == "renders_content" else None, "")
            for name in ran
        }  # fmt: skip
        result = evaluate_attempt(task, {task.artifacts[0]: text}, custom_results=known or None)
        judged.append(result)
        if not result.failing:
            break  # It would have stopped here: no repair was needed.
    scores = [round(result.score, 4) for result in judged]
    if judged[-1].failing:  # the best attempt counts, the first one when they are equal
        number = scores.index(max(scores))
    last = judged[number]
    if number != len(replies) - 1 and (folder / task.artifacts[0]).is_file():
        kept.append((folder / task.artifacts[0], files[number]))
    row.update(
        final_score=scores[number],
        first_pass_score=scores[0],
        best_score=max(scores),
        penalized_score=round(last.score * repair_penalty(number), 4),
        repair_count=len(judged) - 1,
        first_pass_success=not judged[0].failing,
        final_success=not last.failing,
        critical_failures=[check.name for check in last.critical],
        score_groups=last.groups,
    )
    if len(attempts) >= len(judged):
        debug["attempts"] = attempts[: len(judged)]
        for attempt, result in zip(debug["attempts"], judged, strict=True):
            attempt.update(
                score=round(result.score, 4),
                passed=not result.failing,
                failing=[check.name for check in result.failing],
                critical=[check.name for check in result.critical],
            )
    return True


def rescore_history(path: Path | None = None, *, write: bool = True) -> list[dict[str, Any]]:
    """Bring stored runs to the current scoring version; return what changed.

    The history is copied next to itself first. ``before_rescore`` in the row
    and in ``debug.json`` keeps the old verdict.
    """
    target = _history_path(path)
    entries = _load_entries(target)
    lines: list[str] = []
    changes: list[dict[str, Any]] = []
    notes: list[tuple[Path, dict[str, Any]]] = []
    kept: list[tuple[Path, str]] = []  # the file of the attempt that counts
    for line, row in entries:
        version = int((row or {}).get("scoring_version") or 0)
        if (
            not row
            or row.get("status") != "measured"
            or not _SAME_RULES_SINCE <= version <= SCORING_VERSION
        ):
            lines.append(line)
            continue
        folder = Path(str(row.get("workdir") or "missing"))
        debug = _debug(folder)
        old = {
            key: row.get(key)
            for key in ("status", "final_score", "final_success", "scoring_version")
        }
        old_debug = {"attempts": json.loads(json.dumps(debug.get("attempts") or []))}
        attempts = debug.get("attempts") or []
        name = str(row.get("task"))
        if attempts and all(_MISSING_PROGRAM in str(a.get("stderr_tail")) for a in attempts):
            row.update(
                status="not_measured",
                final_score=None,
                penalized_score=None,
                first_pass_score=None,
                best_score=None,
                final_success=False,
                critical_failures=[],
                error="The CAD program 'sculta' was not installed, so the answer was never tried.",
            )
        elif name.startswith("vision_") or name in _REJUDGED:
            if not _judge_again(row, folder, debug, kept):
                lines.append(line)  # The reply is gone; the old verdict stays as it was.
                continue
            if debug.get("attempts") != old_debug["attempts"]:
                notes.append((folder, {"before_rescore": old_debug, **debug}))
        elif len(attempts) > 1 and not row.get("final_success"):
            scores = [float(a.get("score") or 0) for a in attempts]
            number = scores.index(max(scores))
            row.update(
                final_score=round(scores[number], 4),
                penalized_score=round(scores[number] * repair_penalty(number), 4),
                critical_failures=list(attempts[number].get("critical") or []),
            )
        row["scoring_version"] = SCORING_VERSION
        if any(row.get(key) != old[key] for key in ("status", "final_score", "final_success")):
            row.setdefault("before_rescore", old)
            changes.append(
                {
                    "model": row.get("model"),
                    "task": name,
                    "ts": row.get("ts"),
                    "old": old["final_score"],
                    "new": row.get("final_score"),
                    "status": row["status"],
                    "passed": row["final_success"],
                }
            )
        lines.append(json.dumps(row, ensure_ascii=False))
    if write and [line for line, _ in entries] != lines:
        shutil.copy2(
            target, target.with_name(f"{target.stem}.before-{datetime.now():%Y%m%d-%H%M%S}.jsonl")
        )
        for folder, debug in notes:
            (folder / "debug.json").write_text(
                json.dumps(debug, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        if len(_load_entries(target)) != len(entries):
            raise RuntimeError("A test was saved in the meantime. Run the command again.")
        for file, text in kept:  # every reply stays in model_output.txt
            file.write_text(text, encoding="utf-8")
        _write_entries(target, lines)
    return changes
