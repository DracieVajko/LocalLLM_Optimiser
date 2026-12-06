"""Tests for AI compare evidence and score primitives."""

from lm_optimizer.services.sandbox_ai_compare import (
    Evidence,
    TaskVerdict,
    aggregate,
    build_evidence,
    build_task_prompt,
    parse_overall_json,
    parse_task_json,
    read_excerpt,
    select_runs,
    ui_score,
    ui_verdict,
    validate_task,
)
from lm_optimizer.services.sandbox_ai_compare import load_history, run_ai_compare


def test_ui_score_prefers_penalized_after_repair():
    assert ui_score({"repair_count": 1, "penalized_score": 0.8,
                     "first_pass_score": 0.0, "final_score": 0.9}) == 0.8
    assert ui_score({"repair_count": 0, "penalized_score": 0.8,
                     "first_pass_score": 0.7, "final_score": None}) == 0.7
    assert ui_score({"repair_count": 0, "final_score": None,
                     "first_pass_score": None, "penalized_score": None}) is None


def test_ui_verdict_maps_pruned_and_no_output():
    assert ui_verdict({"status": "measured", "final_success": True,
                       "artifacts": ["email.txt"]}) == "success"
    assert ui_verdict({"status": "measured", "final_success": True,
                       "artifacts": [], "artifacts_missing": ["email.txt"]}) == "failed"
    assert ui_verdict({"status": "not_measured"}) == "not_measured"


def test_select_runs_all_tests_uses_best_and_worst(tmp_path):
    rows = [
        {"ts": "2026-01-02", "final_score": 1.0, "status": "measured", "workdir": str(tmp_path)},
        {"ts": "2026-01-01", "final_score": 0.2, "status": "measured", "workdir": str(tmp_path)},
    ]
    picked = select_runs(rows, "tests")
    assert [r["final_score"] for r in picked] == [1.0, 0.2]


def test_select_runs_all_not_measured(tmp_path):
    rows = [{"ts": "2026-01-01", "final_score": None, "status": "not_measured",
             "workdir": str(tmp_path)}]
    assert select_runs(rows, "runs") == rows


def test_read_excerpt_excludes_sidecars_and_truncates(tmp_path):
    (tmp_path / "email.txt").write_text("A" * 5000, encoding="utf-8")
    (tmp_path / "model_output.txt").write_text("SHOULD_NOT_APPEAR", encoding="utf-8")
    row = {"workdir": str(tmp_path), "artifacts": ["email.txt", "model_output.txt"],
           "artifacts_empty": [], "task": "email_write"}
    excerpt, sha = read_excerpt(row, cap=100)
    assert "SHOULD_NOT_APPEAR" not in excerpt
    assert "…truncated…" in excerpt
    assert len(sha) == 64


def test_build_evidence_all_not_measured(tmp_path):
    rows = [{"model": "m", "task": "t", "ts": "2026-01-01", "status": "not_measured",
             "final_success": False, "final_score": None, "critical_failures": [],
             "artifacts": [], "workdir": str(tmp_path)}]
    ev = build_evidence("m", ["t"], rows, "tests")
    assert ev["t"].has_evidence is False
    assert ev["t"].verdict == "not_measured"


def test_build_task_prompt_is_blind_and_includes_scores():
    a = Evidence("m1", "email_write", ["r1"], ["t"], "success", 1.0,
                 "measured", [], ["Subject: launch"], ["abc"], True)
    b = Evidence("m2", "email_write", ["r2"], ["t"], "failed", 0.0,
                 "measured", ["bad"], ["hello"], ["def"], True)
    prompt = build_task_prompt("email_write", a, b)
    assert "Candidate A" in prompt and "Candidate B" in prompt
    assert "m1" not in prompt and "m2" not in prompt
    assert "1.0" in prompt and "0.0" in prompt


def test_parse_task_json_rejects_unknown_shape():
    assert parse_task_json('{"winner":"C"}')["valid"] is False
    parsed = parse_task_json('{"winner":"A","confidence":0.8,'
                             '"evidence_a":"Subject: launch","evidence_b":"",'
                             '"reason":"ok","score_conflict":false}')
    assert parsed["winner"] == "A" and parsed["valid"] is True


def test_parse_overall_json_validates_labels():
    assert parse_overall_json('{"winner":"B","confidence":0.7,'
                              '"rationale":"x","strengths":[],"risks":[],'
                              '"task_disagreements":[]}')["winner"] == "B"
    assert parse_overall_json('{"winner":"weird"}')["valid"] is False


def _evidence(model_id, excerpt="", *, has_evidence=True, critical=None, score=None,
              verdict="success", excerpts=None):
    return Evidence(model_id, "t", ["r"], ["ts"], verdict,
                    score, "measured", critical or [],
                    excerpts if excerpts is not None else ([excerpt] if excerpt else []),
                    ["abc"], has_evidence)


def test_validate_task_unknown_label():
    result = {"valid": True, "winner": "C", "confidence": 0.9,
              "evidence_a": "x", "evidence_b": "", "reason": "", "score_conflict": False}
    v = validate_task(result, "m1", "m2", _evidence("m1"), _evidence("m2"))
    assert v.winner is None and "unsupported_verdict" in v.flags


def test_validate_task_whitespace_quote():
    result = {"valid": True, "winner": "A", "confidence": 0.8,
              "evidence_a": "  Subject: launch  ", "evidence_b": "",
              "reason": "", "score_conflict": False}
    v = validate_task(result, "m1", "m2", _evidence("m1", "Subject: launch"), _evidence("m2"))
    assert v.winner == "m1" and v.flags == []


def test_validate_task_hallucinated_quote():
    result = {"valid": True, "winner": "A", "confidence": 0.9,
              "evidence_a": "not in the output", "evidence_b": "",
              "reason": "", "score_conflict": False}
    v = validate_task(result, "m1", "m2", _evidence("m1", "Subject: launch"), _evidence("m2"))
    assert v.winner is None and "unsupported_evidence" in v.flags


def test_validate_task_hard_gate_override():
    result = {"valid": True, "winner": "B", "confidence": 0.9,
              "evidence_a": "", "evidence_b": "hello", "reason": "", "score_conflict": False}
    v = validate_task(result, "m1", "m2", _evidence("m1", has_evidence=False, critical=["boom"]),
                      _evidence("m2", "hello"))
    assert v.winner == "m2" and "hard_gate" in v.flags


def test_validate_task_score_mismatch_flag():
    result = {"valid": True, "winner": "B", "confidence": 0.8,
              "evidence_a": "a", "evidence_b": "b", "reason": "", "score_conflict": False}
    v = validate_task(result, "m1", "m2", _evidence("m1", "a", score=1.0),
                      _evidence("m2", "b", score=0.0))
    assert v.winner == "m2" and "score_mismatch" in v.flags


def test_aggregate_majority_and_conflict():
    verdicts = [
        TaskVerdict("t1", "m1", 0.8, "a", "b", "", False, [], "A"),
        TaskVerdict("t2", "m2", 0.8, "a", "b", "", False, [], "B"),
        TaskVerdict("t3", "m1", 0.7, "a", "b", "", False, [], "A"),
    ]
    overall = aggregate(verdicts, {"winner": "B", "confidence": 0.9, "rationale": "x",
                                   "strengths": [], "risks": [], "task_disagreements": []}, "m1", "m2")
    assert overall.evidence_winner == "m1" and overall.judge_pick == "m2"
    assert "overall_task_conflict" in overall.flags


def test_aggregate_no_majority():
    verdicts = [TaskVerdict("t1", None, 0.5, "", "", "", False, ["tie"], "tie")]
    overall = aggregate(verdicts, {"winner": "A", "confidence": 0.6, "rationale": "x",
                                   "strengths": [], "risks": [], "task_disagreements": []}, "m1", "m2")
    assert overall.winner == "m1" and "no_majority" in overall.flags


class _FakeJudge:
    def __init__(self):
        self.prompts = []

    async def complete(self, prompt):
        self.prompts.append(prompt)
        if "Return JSON for this task" in prompt:
            return ('{"winner":"A","confidence":0.8,"evidence_a":"Subject: ok",'
                    '"evidence_b":"","reason":"ok","score_conflict":false}')
        return ('{"winner":"A","confidence":0.8,"rationale":"ok",'
                '"strengths":[],"risks":[],"task_disagreements":[]}')


async def test_run_ai_compare_end_to_end(tmp_path, monkeypatch):
    rows = [
        {"model": "m1", "task": "email_write", "ts": "2026-01-02",
         "status": "measured", "final_success": True, "final_score": 1.0,
         "first_pass_score": 1.0, "penalized_score": 1.0, "repair_count": 0,
         "critical_failures": [], "artifacts": ["email.txt"],
         "workdir": str(tmp_path)},
        {"model": "m2", "task": "email_write", "ts": "2026-01-02",
         "status": "measured", "final_success": True, "final_score": 0.5,
         "first_pass_score": 0.5, "penalized_score": 0.5, "repair_count": 0,
         "critical_failures": [], "artifacts": ["email.txt"],
         "workdir": str(tmp_path)},
    ]
    (tmp_path / "email.txt").write_text("Subject: ok", encoding="utf-8")
    monkeypatch.setattr("lm_optimizer.services.sandbox_ai_compare.RESULTS_PATH",
                        tmp_path / "compare.jsonl")
    seen = []
    out = await run_ai_compare("m1", "m2", "judge", "tests", rows=rows,
                               judge=_FakeJudge(), progress=lambda *a: seen.append(a))
    assert out["overall"]["winner"] == out["tasks"][0]["winner"]
    assert out["overall"]["winner"] in ("m1", "m2")
    assert seen and seen[-1][1] == seen[-1][2]
    assert (tmp_path / "compare.jsonl").exists()
    assert load_history(1)[0]["model_a"] == "m1"


def test_validate_task_failed_but_viewable_cannot_win():
    result = {"valid": True, "winner": "A", "confidence": 0.9,
              "evidence_a": "a", "evidence_b": "b", "reason": "", "score_conflict": False}
    failed = _evidence("m1", "a", verdict="failed", score=1.0)
    other = _evidence("m2", "b", score=0.5)
    verdict = validate_task(result, "m1", "m2", failed, other)
    assert verdict.winner == "m2" and "hard_gate" in verdict.flags


def test_validate_task_quote_from_second_excerpt():
    result = {"valid": True, "winner": "A", "confidence": 0.9,
              "evidence_a": "second output", "evidence_b": "", "reason": "", "score_conflict": False}
    evidence = _evidence("m1", excerpts=["first output", "second output"])
    verdict = validate_task(result, "m1", "m2", evidence, _evidence("m2"))
    assert verdict.winner == "m1" and "unsupported_evidence" not in verdict.flags


def test_build_task_prompt_includes_all_excerpts_and_stability():
    evidence = _evidence("m1", excerpts=["first output", "second output"])
    prompt = build_task_prompt("email_write", evidence, _evidence("m2"))
    assert "first output" in prompt and "second output" in prompt
    assert "Stability" in prompt or "runs" in prompt


async def test_run_ai_compare_drops_vision_when_one_model_cannot_see(tmp_path, monkeypatch):
    rows = _rows_for_orchestrator(tmp_path)
    for model in ("m1", "m2"):
        rows.append({
            "model": model, "task": "vision_describe", "ts": "2026-01-02",
            "status": "measured", "final_success": True, "final_score": 1.0,
            "first_pass_score": 1.0, "penalized_score": 1.0, "repair_count": 0,
            "critical_failures": [], "artifacts": ["email.txt"],
            "workdir": str(tmp_path),
        })
    monkeypatch.setattr(
        "lm_optimizer.services.model_eligibility.has_vision",
        lambda model_id: model_id == "m2",
    )
    monkeypatch.setattr("lm_optimizer.services.sandbox_ai_compare.RESULTS_PATH",
                        tmp_path / "compare.jsonl")
    out = await run_ai_compare("m1", "m2", "judge", "tests", rows=rows,
                               judge=_FakeJudge())
    assert [task["task_id"] for task in out["tasks"]] == ["email_write"]


async def test_run_ai_compare_skips_no_score_side(tmp_path, monkeypatch):
    rows = _rows_for_orchestrator(tmp_path)
    rows[1]["final_score"] = None
    rows[1]["first_pass_score"] = None
    rows[1]["penalized_score"] = None
    monkeypatch.setattr("lm_optimizer.services.sandbox_ai_compare.RESULTS_PATH",
                        tmp_path / "compare.jsonl")
    judge = _FakeJudge()
    out = await run_ai_compare("m1", "m2", "judge", "tests", rows=rows, judge=judge)
    assert not any("Return JSON for this task" in p for p in judge.prompts)
    assert out["tasks"][0]["winner"] == "m1"


async def test_run_ai_compare_persists_failed_job(tmp_path, monkeypatch):
    rows = _rows_for_orchestrator(tmp_path)

    class _OverallFailJudge(_FakeJudge):
        async def complete(self, prompt):
            if "Return JSON for this task" not in prompt:
                raise RuntimeError("overall judge down")
            return await super().complete(prompt)

    monkeypatch.setattr("lm_optimizer.services.sandbox_ai_compare.RESULTS_PATH",
                        tmp_path / "compare.jsonl")
    out = await run_ai_compare("m1", "m2", "judge", "tests", rows=rows,
                               judge=_OverallFailJudge())
    assert out.get("error")
    assert "timestamp" in out and "duration_s" in out
    assert load_history(1)[0]["error"]


def _rows_for_orchestrator(tmp_path):
    (tmp_path / "email.txt").write_text("Subject: ok\nsecond output", encoding="utf-8")
    out = []
    for model, score in (("m1", 1.0), ("m2", 0.5)):
        out.append({
            "model": model, "task": "email_write", "ts": "2026-01-02",
            "status": "measured", "final_success": True, "final_score": score,
            "first_pass_score": score, "penalized_score": score, "repair_count": 0,
            "critical_failures": [], "artifacts": ["email.txt"],
            "workdir": str(tmp_path),
        })
    return out
