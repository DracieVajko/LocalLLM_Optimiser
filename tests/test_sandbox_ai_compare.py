"""Tests for AI compare evidence and score primitives."""

from lm_optimizer.services.sandbox_ai_compare import (
    Evidence,
    build_evidence,
    build_task_prompt,
    parse_overall_json,
    parse_task_json,
    read_excerpt,
    select_runs,
    ui_score,
    ui_verdict,
)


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
