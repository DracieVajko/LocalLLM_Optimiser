"""Sandbox scoring invariants: passed runs cannot carry critical failures."""

from types import SimpleNamespace

from lm_optimizer.services import sandbox_runner
from lm_optimizer.services.sandbox_lab import (
    AttemptEvaluation,
    SandboxPolicy,
    SandboxTask,
    SandboxTaskKind,
)


def _task():
    return SandboxTask(
        id="t",
        kind=SandboxTaskKind.WEB,
        title="t",
        prompt="p",
        checks=[],
        max_repair_attempts=0,
        timeout_s=10,
        artifacts=("index.html",),
    )


def _check(name):
    return SimpleNamespace(name=name, detail="probe")


def test_passed_attempt_clears_stale_critical_failures(monkeypatch, tmp_path):
    monkeypatch.setattr(
        sandbox_runner,
        "evaluate_attempt",
        lambda *a, **k: AttemptEvaluation(
            score=1.0, failing=[], critical=[_check("stale_critical")]
        ),
    )
    workdir = tmp_path / "wd"
    runner = sandbox_runner.SandboxRunner(
        task=_task(), policy=SandboxPolicy(workdir=workdir), workdir=workdir
    )
    result = runner.run(lambda feedback: "<html>ok</html>")
    assert result.final_success is True
    assert result.final_score == 1.0
    assert result.critical_failures == []


def test_full_score_with_critical_cannot_pass(monkeypatch, tmp_path):
    monkeypatch.setattr(
        sandbox_runner,
        "evaluate_attempt",
        lambda *a, **k: AttemptEvaluation(
            score=1.0,
            failing=[_check("failing")],
            critical=[_check("critical")],
        ),
    )
    workdir = tmp_path / "wd"
    runner = sandbox_runner.SandboxRunner(
        task=_task(), policy=SandboxPolicy(workdir=workdir), workdir=workdir
    )
    result = runner.run(lambda feedback: "<html>bad</html>")
    assert result.final_success is False
    assert result.final_score <= 0.99
    assert "critical" in result.critical_failures
