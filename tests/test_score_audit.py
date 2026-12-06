"""Evidence audit of stored sandbox scores against their artefacts.

The tool is read-only: no score row is rewritten and no sandbox task is
re-run. These tests use only tmp_path fixtures, never the live results/ tree.
"""

from __future__ import annotations

import pytest

from tools.audit_sandbox_scores import Finding, scan, write_report


def _row(tmp_path, **overrides):
    """One measured row with a real, viewable artefact on disk."""
    (tmp_path / "email.txt").write_text("Dear team, here is the complete answer.", encoding="utf-8")
    row = {
        "model": "m",
        "task": "email_write",
        "ts": "2026-01-01",
        "status": "measured",
        "final_success": True,
        "final_score": 1.0,
        "penalized_score": 1.0,
        "repair_count": 0,
        "critical_failures": [],
        "artifacts": ["email.txt"],
        "workdir": str(tmp_path),
    }
    row.update(overrides)
    return row


def _issues(findings: list[Finding]) -> set[str]:
    return {f.issue for f in findings}


def test_high_score_pruned_artifact_is_flagged(tmp_path):
    rows = [{"model": "m", "task": "email_write", "ts": "2026-01-01",
             "status": "measured", "final_success": True, "final_score": 1.0,
             "artifacts": [], "artifacts_missing": ["email.txt"], "workdir": str(tmp_path)}]
    findings = scan(rows, tmp_path)
    assert any(f.issue == "pruned_but_scored" for f in findings)


def test_not_measured_zero_is_flagged(tmp_path):
    rows = [{"model": "m", "task": "vision_describe", "ts": "2026-01-01",
             "status": "not_measured", "final_score": 0.0,
             "artifacts": [], "workdir": str(tmp_path)}]
    findings = scan(rows, tmp_path)
    assert any(f.issue == "not_measured_zero" for f in findings)


def test_zero_with_all_checks_passing_is_flagged(tmp_path):
    findings = scan([_row(tmp_path, final_score=0.0, penalized_score=0.0)], tmp_path)
    assert "zero_with_all_checks_passing" in _issues(findings)


def test_critical_on_pass_is_flagged(tmp_path):
    findings = scan(
        [_row(tmp_path, critical_failures=["has_greeting"])], tmp_path
    )
    assert "critical_on_pass" in _issues(findings)


def test_repair_penalty_mismatch_is_flagged(tmp_path):
    findings = scan(
        [_row(tmp_path, repair_count=1, penalized_score=1.0)], tmp_path
    )
    assert "repair_penalty_mismatch" in _issues(findings)


def test_repair_penalty_rounding_is_not_a_mismatch(tmp_path):
    # Stored scores are rounded to 4 decimals; 0.8667 * 0.9 = 0.78003.
    findings = scan(
        [_row(tmp_path, repair_count=1, final_score=0.8667, penalized_score=0.78)],
        tmp_path,
    )
    assert "repair_penalty_mismatch" not in _issues(findings)


def test_high_outlier_without_viewable_artifact_is_flagged(tmp_path):
    findings = scan(
        [_row(tmp_path, artifacts=[], artifacts_missing=["email.txt"])], tmp_path
    )
    assert "high_outlier_unviewable" in _issues(findings)


def test_low_outlier_with_substantive_output_is_flagged(tmp_path):
    (tmp_path / "model_output.txt").write_text("word " * 100, encoding="utf-8")
    findings = scan(
        [_row(tmp_path, final_success=False, final_score=0.0, penalized_score=0.0,
              artifacts=["model_output.txt"])],
        tmp_path,
    )
    assert "low_outlier_substantive_output" in _issues(findings)


def test_empty_viewable_artifact_with_positive_score_is_flagged(tmp_path):
    # A zero-byte deliverable is a failure under the API/UI verdict rules,
    # even when the stored score is positive but below the outlier threshold.
    row = _row(tmp_path, final_score=0.5, penalized_score=0.5)
    (tmp_path / "email.txt").write_bytes(b"")
    findings = scan([row], tmp_path)
    assert "pruned_but_scored" in _issues(findings)


def test_sidecar_only_output_is_not_flagged_as_substantive(tmp_path):
    row = _row(
        tmp_path,
        final_success=False,
        final_score=0.0,
        penalized_score=0.0,
        artifacts=["debug.json", "blender.log"],
    )
    (tmp_path / "email.txt").unlink()
    (tmp_path / "debug.json").write_text('{"checks": "all failed"} ' * 100, encoding="utf-8")
    (tmp_path / "blender.log").write_text("render failed " * 100, encoding="utf-8")
    findings = scan([row], tmp_path)
    assert "low_outlier_substantive_output" not in _issues(findings)


def test_write_report_refuses_results_directory(tmp_path):
    target = tmp_path / "results" / "audit.md"
    with pytest.raises(ValueError, match="results/"):
        write_report([], target)
    assert not target.exists()


def test_write_report_writes_table_and_findings(tmp_path):
    findings = scan(
        [_row(tmp_path, artifacts=[], artifacts_missing=["email.txt"])], tmp_path
    )
    target = tmp_path / "docs" / "audits" / "report.md"
    assert write_report(findings, target) == target
    text = target.read_text(encoding="utf-8")
    assert "| issue |" in text
    assert "pruned_but_scored" in text
