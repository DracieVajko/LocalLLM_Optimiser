"""AI compare: evidence packs, verdict validation and aggregation."""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from lm_optimizer.services.duel import DuelSide, build_blind_pair

#: Audit sidecars are never evidence. They are kept for human inspection only.
SIDECARS = frozenset(
    {"model_output.txt", "thinking.log", "debug.json", "blender.log"}
)
DEFAULT_CAP = 4000
MAX_EXCERPTS = 5
SCORE_MISMATCH_DELTA = 0.2
RESULTS_PATH = Path("results/sandbox_ai_compare.jsonl")


@dataclass
class Evidence:
    """One model's usable evidence for one sandbox task."""

    model_id: str
    task_id: str
    run_ids: list[str]
    ts: list[str]
    verdict: str
    score: float | None
    status: str
    critical_failures: list[str]
    excerpts: list[str]
    excerpt_sha: list[str]
    has_evidence: bool
    reason: str = ""
    excerpt_scores: list[float | None] = field(default_factory=list)
    excerpt_verdicts: list[str] = field(default_factory=list)
    total_runs: int = 0
    passed_runs: int = 0
    failed_runs: int = 0
    score_min: float | None = None
    score_max: float | None = None


def ui_score(row: dict[str, Any]) -> float | None:
    """Headline score, matching reference-api.js (penalised after repair)."""
    if row.get("repair_count", 0) and row.get("penalized_score") is not None:
        return float(row["penalized_score"])
    if row.get("first_pass_score") is not None:
        return float(row["first_pass_score"])
    if row.get("final_score") is not None:
        return float(row["final_score"])
    return None


def ui_verdict(row: dict[str, Any]) -> str:
    """UI-equivalent verdict; 'failed' in stored data is never literal."""
    status = str(row.get("status") or "")
    if status == "measured":
        return "success" if row.get("final_success") is True and _viewable(row) else "failed"
    return status or "unknown"


def _viewable(row: dict[str, Any]) -> bool:
    empty = set(row.get("artifacts_empty") or [])
    artifacts = [
        name
        for name in (row.get("artifacts") or [])
        if name not in SIDECARS and name not in empty
    ]
    workdir = str(row.get("workdir") or "")
    if not workdir:
        return bool(artifacts)
    root = Path(workdir)
    return any((root / name).is_file() for name in artifacts)


def select_runs(rows: list[dict[str, Any]], scope: str) -> list[dict[str, Any]]:
    """Pick the runs that represent one task, newest first."""
    if scope not in ("tests", "runs"):
        raise ValueError(f"unknown scope {scope!r}; expected 'tests' or 'runs'")
    if not rows:
        return []
    ordered = sorted(rows, key=lambda r: str(r.get("ts") or ""), reverse=True)
    scored = [r for r in ordered if ui_score(r) is not None]
    if not scored:
        return ordered[:MAX_EXCERPTS] if scope == "runs" else ordered
    if scope == "tests":
        best = max(scored, key=lambda r: (ui_score(r), str(r.get("ts") or "")))
        worst = min(scored, key=lambda r: (ui_score(r), str(r.get("ts") or "")))
        picked = [best, worst]
        seen: set[str] = set()
        result = []
        for row in picked:
            key = f"{row.get('ts')}:{row.get('final_score')}"
            if key not in seen:
                seen.add(key)
                result.append(row)
        return result
    if len(ordered) <= MAX_EXCERPTS:
        return ordered
    best = max(scored, key=lambda r: (ui_score(r), str(r.get("ts") or "")))
    worst = min(scored, key=lambda r: (ui_score(r), str(r.get("ts") or "")))
    indexes = [0, ordered.index(best), ordered.index(worst), len(ordered) // 3, 2 * len(ordered) // 3]
    picked = []
    for index in indexes:
        row = ordered[index]
        if row not in picked:
            picked.append(row)
    return picked[:MAX_EXCERPTS]


def read_excerpt(row: dict[str, Any], cap: int = DEFAULT_CAP) -> tuple[str, str]:
    """Read the first usable artifact as a bounded text excerpt plus its hash."""
    workdir = Path(str(row.get("workdir") or ""))
    empty = set(row.get("artifacts_empty") or [])
    candidates = [
        name
        for name in (row.get("artifacts") or [])
        if name not in SIDECARS and name not in empty
    ]
    for name in candidates:
        path = workdir / str(name)
        try:
            if not path.is_file():
                continue
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not raw.strip():
            continue
        marker = "…truncated…"
        if len(raw) > cap:
            head = int(cap * 0.75)
            tail = cap - head - len(marker)
            excerpt = raw[:head] + marker + (raw[-tail:] if tail > 0 else "")
        else:
            excerpt = raw
        return excerpt, hashlib.sha256(excerpt.encode("utf-8")).hexdigest()
    return "", ""


def build_evidence(
    model_id: str,
    task_ids: list[str],
    rows: list[dict[str, Any]],
    scope: str,
    cap: int = DEFAULT_CAP,
) -> dict[str, Evidence]:
    """Build one evidence pack per task for a model."""
    out: dict[str, Evidence] = {}
    for task_id in task_ids:
        task_rows = [
            row
            for row in rows
            if row.get("model") == model_id and row.get("task") == task_id
        ]
        latest = (
            max(task_rows, key=lambda r: str(r.get("ts") or ""))
            if task_rows
            else None
        )
        picked = select_runs(task_rows, scope)
        excerpts: list[str] = []
        shas: list[str] = []
        excerpt_scores: list[float | None] = []
        excerpt_verdicts: list[str] = []
        for row in picked:
            excerpt, sha = read_excerpt(row, cap)
            if excerpt:
                excerpts.append(excerpt)
                shas.append(sha)
                excerpt_scores.append(ui_score(row))
                excerpt_verdicts.append(ui_verdict(row))
        run_scores = [ui_score(row) for row in task_rows if ui_score(row) is not None]
        verdicts = [ui_verdict(row) for row in task_rows]
        verdict = ui_verdict(latest) if latest else "not_measured"
        score = ui_score(latest) if latest else None
        if not excerpts:
            reason = "no_viewable_output"
        elif score is None:
            reason = "no_score"
        else:
            reason = ""
        out[task_id] = Evidence(
            model_id=model_id,
            task_id=task_id,
            run_ids=[
                str(row.get("run_id") or f"{row.get('task')}:{row.get('ts')}")
                for row in picked
            ],
            ts=[str(row.get("ts") or "") for row in picked],
            verdict=verdict,
            score=score,
            status=str(latest.get("status") or "") if latest else "not_measured",
            critical_failures=list(latest.get("critical_failures") or []) if latest else [],
            excerpts=excerpts,
            excerpt_sha=shas,
            has_evidence=bool(excerpts),
            reason=reason,
            excerpt_scores=excerpt_scores,
            excerpt_verdicts=excerpt_verdicts,
            total_runs=len(task_rows),
            passed_runs=verdicts.count("success"),
            failed_runs=verdicts.count("failed"),
            score_min=min(run_scores) if run_scores else None,
            score_max=max(run_scores) if run_scores else None,
        )
    return out


TASK_JSON_SCHEMA = (
    '{"winner":"A|B|tie|unresolved","confidence":0.0,'
    '"evidence_a":"<verbatim quote from Candidate A output>",'
    '"evidence_b":"<verbatim quote from Candidate B output>",'
    '"reason":"<short>","score_conflict":false}'
)

OVERALL_JSON_SCHEMA = (
    '{"winner":"A|B|tie","confidence":0.0,"rationale":"<short>",'
    '"strengths":[],"risks":[],"task_disagreements":[]}'
)


def build_task_prompt(
    task: str, evidence_a: Evidence, evidence_b: Evidence
) -> str:
    """Build a blind per-task prompt; never include model ids or speed."""

    def block(label: str, evidence: Evidence) -> list[str]:
        critical = ", ".join(evidence.critical_failures) or "none"
        out = [
            f"Candidate {label} headline score: {evidence.score}",
            f"Candidate {label} critical failures: {critical}",
            (
                f"Candidate {label} Stability: {evidence.total_runs} runs, "
                f"{evidence.passed_runs} passed, {evidence.failed_runs} failed, "
                f"score range {evidence.score_min}..{evidence.score_max}"
            ),
        ]
        for index, excerpt in enumerate(evidence.excerpts or [""]):
            score = (
                evidence.excerpt_scores[index]
                if index < len(evidence.excerpt_scores)
                else None
            )
            verdict = (
                evidence.excerpt_verdicts[index]
                if index < len(evidence.excerpt_verdicts)
                else "unknown"
            )
            out.append(
                f"Candidate {label} output {index + 1} "
                f"(score={score}, verdict={verdict}):\n{excerpt or '[NO VIEWABLE OUTPUT]'}"
            )
        if not evidence.excerpts:
            out.append(f"Candidate {label} output: [NO VIEWABLE OUTPUT]")
        return out

    lines = [
        "You are an impartial evaluator of two anonymized candidates.",
        "Judge the actual outputs as primary evidence; use scores only as a cross-check.",
        "Never assume a candidate's identity, size, speed or history.",
        "Return JSON for this task:",
        f"task: {task}",
        *block("A", evidence_a),
        *block("B", evidence_b),
        "If a candidate has no viewable output, say so explicitly.",
        "Quote evidence verbatim from the output you were given, not from the score.",
        f"Return only JSON of this shape: {TASK_JSON_SCHEMA}",
    ]
    return "\n".join(lines)


def build_overall_prompt(task_verdicts: list, scores: dict) -> str:
    """Build the second-pass synthesis prompt from anonymized A/B verdicts."""
    task_lines = []
    for verdict in task_verdicts:
        flags = ",".join(getattr(verdict, "flags", [])) or "none"
        task_lines.append(
            f"{verdict.task_id}: winner={verdict.raw_winner} "
            f"confidence={verdict.confidence} flags={flags} "
            f"evidence_a={verdict.evidence_a} evidence_b={verdict.evidence_b}"
        )
    score_lines = [f"{key}: {value}" for key, value in (scores or {}).items()]
    flags = sorted(
        {flag for verdict in task_verdicts for flag in getattr(verdict, "flags", [])}
    )
    return "\n".join(
        [
            "You are an impartial evaluator. Choose the overall winner from the",
            "validated per-task verdicts and score table below. Candidates are",
            "still anonymized as A and B. Do not infer identity or speed.",
            "Return only JSON of this shape: " + OVERALL_JSON_SCHEMA,
            "Per-task verdicts:",
            *(task_lines or ["(none)"]),
            "Score table:",
            *(score_lines or ["(none)"]),
            "Flags:",
            *(flags or ["(none)"]),
        ]
    )


def _parse_json(content: str, allowed: set[str]) -> dict | None:
    from lm_optimizer.services.model_judge import parse_json_object

    try:
        parsed = parse_json_object(content)
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, dict) or not set(parsed).issubset(allowed):
        return None
    return parsed


def parse_task_json(content: str) -> dict:
    """Validate a strict per-task judge response."""
    allowed = {"winner", "confidence", "evidence_a", "evidence_b", "reason", "score_conflict"}
    parsed = _parse_json(content, allowed)
    if parsed is None:
        return {"valid": False, "winner": "unresolved"}
    if parsed.get("winner") not in ("A", "B", "tie", "unresolved"):
        return {"valid": False, "winner": "unresolved"}
    try:
        confidence = float(parsed.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    return {
        "valid": True,
        "winner": parsed["winner"],
        "confidence": max(0.0, min(1.0, confidence)),
        "evidence_a": str(parsed.get("evidence_a") or ""),
        "evidence_b": str(parsed.get("evidence_b") or ""),
        "reason": str(parsed.get("reason") or ""),
        "score_conflict": bool(parsed.get("score_conflict", False)),
    }


def parse_overall_json(content: str) -> dict:
    """Validate a strict overall judge response."""
    allowed = {"winner", "confidence", "rationale", "strengths", "risks", "task_disagreements"}
    parsed = _parse_json(content, allowed)
    if parsed is None or parsed.get("winner") not in ("A", "B", "tie"):
        return {"valid": False, "winner": "tie"}
    try:
        confidence = float(parsed.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    return {
        "valid": True,
        "winner": parsed["winner"],
        "confidence": max(0.0, min(1.0, confidence)),
        "rationale": str(parsed.get("rationale") or ""),
        "strengths": list(parsed.get("strengths") or []),
        "risks": list(parsed.get("risks") or []),
        "task_disagreements": list(parsed.get("task_disagreements") or []),
    }


@dataclass
class TaskVerdict:
    """One validated per-task judgement."""

    task_id: str
    winner: str | None
    confidence: float
    evidence_a: str
    evidence_b: str
    reason: str
    score_conflict: bool
    flags: list[str]
    raw_winner: str


@dataclass
class OverallVerdict:
    """Final verdict after cross-checking the judge against the task tally."""

    winner: str | None
    confidence: float
    rationale: str
    strengths: list[str]
    risks: list[str]
    evidence_winner: str | None
    judge_pick: str | None
    flags: list[str]


def _normalize(text: str) -> str:
    return " ".join(str(text or "").split())


def _gated(evidence: Evidence) -> bool:
    return (
        not evidence.has_evidence
        or bool(evidence.critical_failures)
        or evidence.verdict == "failed"
    )


def validate_task(
    result: dict,
    candidate_a: str,
    candidate_b: str,
    evidence_a: Evidence,
    evidence_b: Evidence,
) -> TaskVerdict:
    """Validate a blind per-task response against evidence and hard gates."""
    flags: list[str] = []
    raw_winner = str(result.get("winner") or "unresolved")
    if not result.get("valid") or raw_winner not in ("A", "B", "tie", "unresolved"):
        flags.append("unsupported_verdict")
        raw_winner = "unresolved"
    mapping = {"A": candidate_a, "B": candidate_b}
    winner = mapping.get(raw_winner)
    quote_a = str(result.get("evidence_a") or "")
    quote_b = str(result.get("evidence_b") or "")
    if winner is not None:
        quote = quote_a if raw_winner == "A" else quote_b
        evidence = evidence_a if raw_winner == "A" else evidence_b
        excerpt = _normalize(" ".join(evidence.excerpts)) if evidence.excerpts else ""
        if not _normalize(quote):
            flags.append("no_evidence")
            winner = None
        elif _normalize(quote) not in excerpt:
            flags.append("unsupported_evidence")
            winner = None
    gate_a, gate_b = _gated(evidence_a), _gated(evidence_b)
    if gate_a or gate_b:
        flags.append("hard_gate")
        if winner == candidate_a and gate_a and not gate_b:
            winner = candidate_b
        elif winner == candidate_b and gate_b and not gate_a:
            winner = candidate_a
        elif (gate_a and winner == candidate_a) or (gate_b and winner == candidate_b):
            winner = None
    if (
        winner is not None
        and evidence_a.score is not None
        and evidence_b.score is not None
    ):
        higher = candidate_a if evidence_a.score > evidence_b.score else candidate_b
        delta = abs(evidence_a.score - evidence_b.score)
        if winner != higher and delta > SCORE_MISMATCH_DELTA and not result.get("score_conflict"):
            flags.append("score_mismatch")
    if result.get("score_conflict") and "judge_flagged_score" not in flags:
        flags.append("judge_flagged_score")
    try:
        confidence = float(result.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    return TaskVerdict(
        task_id=evidence_a.task_id,
        winner=winner,
        confidence=max(0.0, min(1.0, confidence)),
        evidence_a=quote_a,
        evidence_b=quote_b,
        reason=str(result.get("reason") or ""),
        score_conflict=bool(result.get("score_conflict", False)),
        flags=flags,
        raw_winner=raw_winner,
    )


def aggregate(
    task_verdicts: list[TaskVerdict],
    overall_result: dict,
    candidate_a: str,
    candidate_b: str,
) -> OverallVerdict:
    """Combine validated task wins with the judge's overall pick."""
    if not isinstance(overall_result, dict):
        overall_result = {"winner": "tie"}
    if overall_result.get("winner") not in ("A", "B", "tie"):
        overall_result = {**overall_result, "winner": "tie"}
    mapping = {"A": candidate_a, "B": candidate_b, "tie": None}
    wins_a = sum(1 for verdict in task_verdicts if verdict.winner == candidate_a)
    wins_b = sum(1 for verdict in task_verdicts if verdict.winner == candidate_b)
    evidence_winner = (
        candidate_a if wins_a > wins_b else (candidate_b if wins_b > wins_a else None)
    )
    judge_pick = mapping.get(overall_result["winner"])
    flags: list[str] = []
    if evidence_winner and judge_pick and judge_pick != evidence_winner:
        flags.append("overall_task_conflict")
    if evidence_winner is None:
        flags.append("no_majority")
    try:
        confidence = float(overall_result.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    return OverallVerdict(
        winner=judge_pick,
        confidence=max(0.0, min(1.0, confidence)),
        rationale=str(overall_result.get("rationale") or ""),
        strengths=list(overall_result.get("strengths") or []),
        risks=list(overall_result.get("risks") or []),
        evidence_winner=evidence_winner,
        judge_pick=judge_pick,
        flags=flags,
    )


def append_result(record: dict[str, Any], path: Path | None = None) -> None:
    """Append one compare record to the auditable JSONL log."""
    target = Path(path) if path is not None else RESULTS_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def load_history(limit: int = 20, path: Path | None = None) -> list[dict[str, Any]]:
    """Read the most recent compare records."""
    target = Path(path) if path is not None else RESULTS_PATH
    if not target.is_file():
        return []
    records = []
    for line in target.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except ValueError:
            continue
    return records[-limit:]


async def run_ai_compare(
    model_a: str,
    model_b: str,
    judge_model: str,
    scope: str = "tests",
    seed: int = 42,
    *,
    rows: list[dict[str, Any]] | None = None,
    judge: Any = None,
    cap: int = DEFAULT_CAP,
    progress: Any = None,
) -> dict[str, Any]:
    """Run both passes and return a validated, persisted compare verdict."""
    if scope not in ("tests", "runs"):
        raise ValueError(f"unknown scope {scope!r}; expected 'tests' or 'runs'")
    if judge_model in (model_a, model_b):
        raise ValueError("judge model must not be one of the candidates")
    started = time.perf_counter()
    if rows is None:
        from lm_optimizer.services.sandbox_history import list_runs

        rows = list_runs(1000)
    if judge is None:
        from lm_optimizer.services.sandbox_ai_judge import LocalAiJudge

        from lm_optimizer.services.saved_settings import lm_studio_url

        judge = LocalAiJudge(judge_model, base_url=f"{lm_studio_url()}/v1")
    task_ids = sorted(
        {
            str(row.get("task"))
            for row in rows
            if row.get("model") in (model_a, model_b) and row.get("task")
        }
    )
    # Vision is only a fair comparison when both models can see. If either
    # local model lacks a projector, drop every vision task from both sides
    # instead of awarding a free win to the model that has vision.
    origins = {
        str(row.get("model")): str(row.get("origin") or "local").lower()
        for row in rows
    }

    def _vision_capable(model_id: str) -> bool:
        if origins.get(model_id) == "frontier":
            return True  # provider capability is not in the local evidence
        from lm_optimizer.services.model_eligibility import has_vision

        return has_vision(model_id)

    if any(task.startswith("vision_") for task in task_ids) and not (
        _vision_capable(model_a) and _vision_capable(model_b)
    ):
        task_ids = [task for task in task_ids if not task.startswith("vision_")]
    evidence_a = build_evidence(model_a, task_ids, rows, scope, cap)
    evidence_b = build_evidence(model_b, task_ids, rows, scope, cap)
    pair = build_blind_pair(
        DuelSide(model_id=model_a), DuelSide(model_id=model_b), seed=seed
    )
    label_to_model = {"A": pair.candidate_a, "B": pair.candidate_b}
    swapped = pair.candidate_a != model_a
    label_evidence = {
        "A": evidence_b if swapped else evidence_a,
        "B": evidence_a if swapped else evidence_b,
    }
    verdicts: list[TaskVerdict] = []
    for index, task_id in enumerate(task_ids):
        evidence_for_a = label_evidence["A"][task_id]
        evidence_for_b = label_evidence["B"][task_id]
        usable_a = evidence_for_a.has_evidence and evidence_for_a.score is not None
        usable_b = evidence_for_b.has_evidence and evidence_for_b.score is not None
        if not usable_a and not usable_b:
            flags = ["no_evidence"] if (
                not evidence_for_a.has_evidence and not evidence_for_b.has_evidence
            ) else ["no_score"]
            verdict = TaskVerdict(task_id, None, 0.0, "", "", "", False, flags, "tie")
        elif not usable_a or not usable_b:
            label = "A" if usable_a else "B"
            chosen = evidence_for_a if usable_a else evidence_for_b
            if _gated(chosen):
                verdict = TaskVerdict(
                    task_id, None, 0.0, "", "", "", False, ["hard_gate"], "tie"
                )
            else:
                verdict = TaskVerdict(
                    task_id,
                    label_to_model[label],
                    0.5,
                    "",
                    "",
                    "",
                    False,
                    ["auto_win_no_evidence"],
                    label,
                )
        else:
            prompt = build_task_prompt(task_id, evidence_for_a, evidence_for_b)
            try:
                content = await judge.complete(prompt)
                parsed = parse_task_json(content)
                if not parsed["valid"]:
                    content = await judge.complete(
                        prompt + "\nReturn ONLY valid JSON, no extra text."
                    )
                    parsed = parse_task_json(content)
            except Exception as exc:
                parsed = {
                    "valid": False,
                    "winner": "unresolved",
                    "reason": f"{type(exc).__name__}: {exc}"[:200],
                }
            verdict = validate_task(
                parsed,
                pair.candidate_a,
                pair.candidate_b,
                evidence_for_a,
                evidence_for_b,
            )
            if not parsed.get("valid") and "unresolved" not in verdict.flags:
                verdict.flags.append("unresolved")
        verdicts.append(verdict)
        if progress is not None:
            progress(task_id, index + 1, len(task_ids))
    score_lines: dict[str, float | None] = {}
    for label in ("A", "B"):
        scores = [
            evidence.score
            for evidence in label_evidence[label].values()
            if evidence.score is not None
        ]
        score_lines[label] = round(sum(scores) / len(scores), 3) if scores else None
    try:
        overall_raw = await judge.complete(
            build_overall_prompt(verdicts, score_lines)
        )
    except Exception as exc:
        failed_record = {
            "job_id": uuid.uuid4().hex,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "model_a": model_a,
            "model_b": model_b,
            "judge_model": judge_model,
            "scope": scope,
            "seed": seed,
            "tasks": [asdict(verdict) for verdict in verdicts],
            "overall": None,
            "flags": [],
            "error": f"{type(exc).__name__}: {exc}"[:300],
            "duration_s": round(time.perf_counter() - started, 2),
        }
        append_result(failed_record)
        if hasattr(judge, "close"):
            await judge.close()
        return failed_record
    overall = aggregate(
        verdicts,
        parse_overall_json(overall_raw),
        pair.candidate_a,
        pair.candidate_b,
    )
    record = {
        "job_id": uuid.uuid4().hex,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "model_a": model_a,
        "model_b": model_b,
        "judge_model": judge_model,
        "scope": scope,
        "seed": seed,
        "tasks": [asdict(verdict) for verdict in verdicts],
        "overall": asdict(overall),
        "flags": list(overall.flags),
        "error": "",
        "duration_s": round(time.perf_counter() - started, 2),
    }
    append_result(record)
    if hasattr(judge, "close"):
        await judge.close()
    return record
