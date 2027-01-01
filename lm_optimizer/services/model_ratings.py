"""How good the models are, from the tests they really did.

One place for the numbers of the Ratings and Compare pages, so the window and
the browser never disagree. The answers hold facts and codes only; each page
puts them into words in the language of the user.

Rules:
* Results scored by different rules are never averaged. For one model and one
  test only the runs with its newest rules count.
* Every test weighs the same, however often it was repeated.
* A comparison uses only the tests all chosen models did.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from statistics import fmean
from typing import Any

from lm_optimizer.services.sandbox_history import SPECIAL_TASKS, list_runs, scoring_version_of
from lm_optimizer.services.token_usage import usage_of_row

AREAS = ("web", "writing", "research", "thinking", "security", "cad", "blender", "vision", "custom")
STRONG, WEAK = 85.0, 60.0
#: A smaller difference of the average score says nothing about the models.
CLOSE = 5.0
#: With fewer common tests the result is only a hint.
FEW_TESTS = 5
MAX_MODELS = 12

_AREA_OF = {
    "company_website": "web", "minecraft_world": "web", "minecraft_iterate": "web",
    "email_write": "writing", "calendar_event": "writing", "chaos_notes": "writing",
    "language_puzzle": "writing", "research_synthesis": "research",
}  # fmt: skip
_AREA_PREFIX = (
    ("security_", "security"), ("thinking_", "thinking"), ("vision_", "vision"),
    ("blender_", "blender"), ("cad_", "cad"), ("fusion_", "cad"),
)  # fmt: skip


def area_of(task: str) -> str:
    if task in _AREA_OF:
        return _AREA_OF[task]
    return next((area for prefix, area in _AREA_PREFIX if task.startswith(prefix)), "custom")


def _mean(values: Iterable[Any]) -> float | None:
    known = [float(value) for value in values if isinstance(value, (int, float))]
    return round(fmean(known), 2) if known else None


def _measured(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        row
        for row in rows
        if str(row.get("status")) == "measured"
        and row.get("task") not in SPECIAL_TASKS
        and isinstance(row.get("final_score"), (int, float))
    ]


def _cell(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """One model in one test; ``rows`` share their rules and come newest first."""
    usages = [usage for usage in map(usage_of_row, rows) if usage]
    newest = rows[0]
    return {
        "model": newest["model"],
        "task": newest["task"],
        "area": area_of(newest["task"]),
        "runs": len(rows),
        "version": scoring_version_of(newest),
        "score": _mean(100 * row["final_score"] for row in rows),
        "first_score": _mean(
            100 * row["first_pass_score"]
            for row in rows
            if isinstance(row.get("first_pass_score"), (int, float))
        ),
        "passed": _mean(100.0 if row.get("final_success") else 0.0 for row in rows),
        "speed": _mean(row.get("generation_tok_s") for row in rows),
        "prompt_speed": _mean(row.get("prefill_tok_s") for row in rows),
        "time_s": _mean(row.get("generate_s") or row.get("duration_s") for row in rows),
        "input": _mean(usage.get("input") for usage in usages),
        "thinking": _mean(usage.get("thinking") for usage in usages),
        "output": _mean(usage.get("output") for usage in usages),
        "estimated": any(usage.get("estimated") for usage in usages),
        "run_id": newest.get("run_id", ""),
        "ts": newest.get("ts", ""),
    }


def _by_version(rows: list[dict[str, Any]]) -> dict[tuple[str, str], dict[int, list[dict[str, Any]]]]:
    grouped: dict[tuple[str, str], dict[int, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for row in _measured(rows):
        grouped[(str(row["model"]), str(row["task"]))][scoring_version_of(row)].append(row)
    return grouped


_AVERAGED = ("score", "first_score", "passed", "speed", "prompt_speed", "time_s", "input", "thinking", "output")


def _summary(model: str, cells: list[dict[str, Any]]) -> dict[str, Any]:
    areas: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for cell in cells:
        areas[cell["area"]].append(cell)
    per_area = [
        {"area": area, "score": _mean(cell["score"] for cell in areas[area]), "tests": len(areas[area])}
        for area in AREAS
        if area in areas
    ]
    ranked = sorted(per_area, key=lambda item: -item["score"])
    return {
        "model": model,
        **{key: _mean(cell[key] for cell in cells) for key in _AVERAGED},
        "tests": len(cells),
        "runs": sum(cell["runs"] for cell in cells),
        "estimated": any(cell["estimated"] for cell in cells),
        "areas": per_area,
        "strong": [item for item in ranked if item["score"] >= STRONG],
        "weak": [item for item in reversed(ranked) if item["score"] < WEAK],
        "untested": [area for area in AREAS if area not in areas and area != "custom"],
    }


def ratings(
    *, models: list[str] | None = None, tasks: list[str] | None = None,
    area: str = "", rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:  # fmt: skip
    """Every model with its averages, areas and tests, after the chosen filters."""
    rows = list_runs(100_000) if rows is None else rows
    cells = [_cell(versions[max(versions)]) for versions in _by_version(rows).values()]
    all_models = sorted({cell["model"] for cell in cells}, key=str.lower)
    all_tasks = sorted({(cell["area"], cell["task"]) for cell in cells}, key=lambda item: (AREAS.index(item[0]), item[1]))
    shown = [
        cell for cell in cells
        if (not models or cell["model"] in models)
        and (not tasks or cell["task"] in tasks)
        and (not area or cell["area"] == area)
    ]  # fmt: skip
    per_model: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for cell in shown:
        per_model[cell["model"]].append(cell)
    summaries = sorted(
        (_summary(model, found) for model, found in per_model.items()),
        key=lambda item: (-item["score"], -item["tests"], item["model"].lower()),
    )
    return {
        "models": summaries,
        "cells": sorted(shown, key=lambda cell: (cell["task"], -cell["score"])),
        "all_models": all_models,
        "all_tasks": [{"task": task, "area": found} for found, task in all_tasks],
    }


def _verdict(totals: list[dict[str, Any]], tests: list[dict[str, Any]]) -> dict[str, Any]:
    """What the numbers say about keeping one of the models."""
    ranked = sorted(totals, key=lambda item: -item["score"])
    best, second = ranked[0], ranked[1]
    lead = round(best["score"] - second["score"], 1)
    near = [item for item in ranked if best["score"] - item["score"] < CLOSE]
    facts: list[dict[str, Any]] = []
    if lead >= CLOSE:
        keep, reason = best["model"], "score"
        facts.append({"kind": "better", "model": best["model"], "than": second["model"], "points": lead})
    else:
        timed = sorted((item for item in near if item["time_s"]), key=lambda item: item["time_s"])
        facts.append({"kind": "close", "points": lead})
        if len(timed) >= 2 and timed[0]["time_s"] * 1.15 < timed[1]["time_s"]:
            keep, reason = timed[0]["model"], "time"
        else:
            keep, reason = "", "close"
    timed = sorted((item for item in totals if item["time_s"]), key=lambda item: item["time_s"])
    if len(timed) >= 2 and timed[0]["time_s"] * 1.15 < timed[1]["time_s"]:
        times = round(timed[1]["time_s"] / timed[0]["time_s"], 1)
        facts.append({"kind": "quicker", "model": timed[0]["model"], "than": timed[1]["model"], "times": times})
    for area in AREAS:
        mine = {
            item["model"]: next((found["score"] for found in item["areas"] if found["area"] == area), None)
            for item in totals
        }
        known = sorted(((score, model) for model, score in mine.items() if score is not None), reverse=True)
        if len(known) >= 2 and known[0][0] - known[1][0] >= CLOSE:
            facts.append(
                {"kind": "area", "area": area, "model": known[0][1], "points": round(known[0][0] - known[1][0], 1)}
            )
    talkers = sorted((item for item in totals if item["thinking"] is not None), key=lambda item: item["thinking"])
    if len(talkers) >= 2 and talkers[-1]["thinking"] > 500 and talkers[-1]["thinking"] > 2 * talkers[0]["thinking"]:
        facts.append({"kind": "thinks_more", "model": talkers[-1]["model"], "tokens": round(talkers[-1]["thinking"])})
    if len(tests) < FEW_TESTS:
        facts.append({"kind": "few_tests", "count": len(tests)})
    if any(not test["same_rules"] for test in tests):
        facts.append({"kind": "mixed_rules", "count": sum(not test["same_rules"] for test in tests)})
    return {"keep": keep, "reason": reason, "facts": facts}


def compare(
    models: list[str], *, tasks: list[str] | None = None, rows: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Two or more models on the tests all of them did."""
    chosen = list(dict.fromkeys(model for model in models if model))[:MAX_MODELS]
    grouped = _by_version(list_runs(100_000) if rows is None else rows)
    did = {model: {task for name, task in grouped if name == model} for model in chosen}
    common = set.intersection(*did.values()) if did else set()
    available = sorted(common, key=lambda task: (AREAS.index(area_of(task)), task))
    answer: dict[str, Any] = {
        "models": chosen,
        "available": [{"task": task, "area": area_of(task)} for task in available],
        "missing": {model: sorted(set().union(*did.values()) - did[model]) for model in chosen},
        "tests": [], "totals": [], "verdict": None,
    }  # fmt: skip
    wanted = [task for task in available if not tasks or task in tasks]
    if len(chosen) < 2 or not wanted:
        return answer
    per_model: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for task in wanted:
        versions = [grouped[(model, task)] for model in chosen]
        shared = set.intersection(*(set(found) for found in versions))
        cells = [_cell(found[max(shared)] if shared else found[max(found)]) for found in versions]
        top = max(cell["score"] for cell in cells)
        winners = [cell["model"] for cell in cells if top - cell["score"] < 1.0]
        for cell in cells:
            per_model[cell["model"]].append(cell)
        answer["tests"].append(
            {
                "task": task, "area": area_of(task), "results": cells,
                "winner": winners[0] if len(winners) == 1 else "",
                "same_rules": bool(shared),
            }
        )  # fmt: skip
    for model in chosen:
        total = _summary(model, per_model[model])
        total["wins"] = sum(test["winner"] == model for test in answer["tests"])
        answer["totals"].append(total)
    answer["verdict"] = _verdict(answer["totals"], answer["tests"])
    return answer
