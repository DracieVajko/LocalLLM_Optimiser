"""Regression: `lab score-report` must score an external file without undefined names."""

from types import SimpleNamespace

from typer.testing import CliRunner

from lm_optimizer.cli.lab import app
from lm_optimizer.services import sandbox_history
from lm_optimizer.services.sandbox_runner import SandboxRunner


def test_score_report_scores_external_file(monkeypatch, tmp_path):
    report = tmp_path / "report.txt"
    report.write_text("Subject: launch\nAll checks pass.", encoding="utf-8")

    fake_result = SimpleNamespace(
        as_dict=lambda: {"task_id": "email_write", "final_score": 1.0},
        attempts=[SimpleNamespace(duration_s=1.5)],
    )
    monkeypatch.setattr(
        SandboxRunner,
        "run",
        lambda self, generate: fake_result,
    )
    recorded = {}

    def fake_record(*args, **kwargs):
        recorded["args"] = args
        recorded["kwargs"] = kwargs

    monkeypatch.setattr(sandbox_history, "record_run", fake_record)

    result = CliRunner().invoke(
        app,
        [
            "score-report",
            str(report),
            "--task",
            "email_write",
            "--model",
            "external",
        ],
    )
    assert result.exit_code == 0, result.output
    assert recorded["kwargs"]["duration_s"] == 1.5
    assert "workdir" in result.output
