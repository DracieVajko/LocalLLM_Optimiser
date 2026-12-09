"""CLI parity commands: pareto frontier and abandoning a dead run."""

from __future__ import annotations

import os
import time
import uuid

from typer.testing import CliRunner

from lm_optimizer.cli.main import app
from lm_optimizer.database.repositories import model_repo, run_repo
from lm_optimizer.domain.models import (
    ModelIdentity,
    OptimizationProfile,
    OptimizationRun,
    RunStatus,
)
from lm_optimizer.services.run_liveness import STALE_AFTER_SECONDS, is_stale_run

runner = CliRunner()


def _make_run(status: RunStatus) -> OptimizationRun:
    run = OptimizationRun(
        model=ModelIdentity(id="cli-test-model", name="cli-test-model"),
        profile=OptimizationProfile.BALANCED,
        status=status,
    )
    # The run row references the model row (foreign key).
    model_repo.save(run.model)
    run_repo.save(run)
    return run


def test_pareto_reports_unknown_run():
    result = runner.invoke(app, ["pareto", str(uuid.uuid4())])
    assert result.exit_code == 2
    assert "Run not found" in result.output


def test_pareto_without_frontier_says_so():
    run = _make_run(RunStatus.SUCCESS)
    result = runner.invoke(app, ["pareto", str(run.id)])
    assert result.exit_code == 0
    assert "No configurations on the Pareto frontier" in result.output


def test_abandon_refuses_a_finished_run_without_force():
    run = _make_run(RunStatus.SUCCESS)
    result = runner.invoke(app, ["abandon", str(run.id)])
    assert result.exit_code == 1
    assert "already success" in result.output
    assert run_repo.get(str(run.id)).status == RunStatus.SUCCESS


def test_abandon_marks_a_dead_run_interrupted(tmp_path, monkeypatch):
    run = _make_run(RunStatus.RUNNING)
    checkpoint = tmp_path / "checkpoint.json"
    checkpoint.write_text("{}", encoding="utf-8")
    # An old checkpoint: the process that owned it is gone.
    old = time.time() - STALE_AFTER_SECONDS - 60
    os.utime(checkpoint, (old, old))
    monkeypatch.setattr(
        "lm_optimizer.services.run_liveness.checkpoint_path", lambda _id: checkpoint
    )

    result = runner.invoke(app, ["abandon", str(run.id)])

    assert result.exit_code == 0, result.output
    assert "-> interrupted" in result.output
    saved = run_repo.get(str(run.id))
    assert saved.status == RunStatus.INTERRUPTED
    assert "abandoned" in (saved.error or "")


def test_stale_run_rules(tmp_path, monkeypatch):
    # Terminal statuses are never "stale" (there is no process to judge).
    assert is_stale_run("x", "success") is False
    checkpoint = tmp_path / "cp.json"
    monkeypatch.setattr(
        "lm_optimizer.services.run_liveness.checkpoint_path", lambda _id: checkpoint
    )
    # No checkpoint at all: a running row with no evidence of a process.
    assert is_stale_run("x", "running") is True
    checkpoint.write_text("{}", encoding="utf-8")
    # A fresh checkpoint: the run may be alive.
    assert is_stale_run("x", "running") is False


def test_backend_summary_keeps_the_newest_run_per_backend():
    from lm_optimizer.cli.lab import _backend_summary

    rows = [
        {"task": "t", "model": "m", "created_at": "1", "settings": {"backend": "unsloth"}, "final_score": 0.5},
        {"task": "t", "model": "m", "created_at": "2", "settings": {"backend": "unsloth"}, "final_score": 0.9},
        {"task": "t", "model": "m", "created_at": "1", "settings": {"backend": "lm-studio"}, "final_score": 0.8},
        {"task": "other", "model": "m", "created_at": "3", "settings": {"backend": "unsloth"}, "final_score": 1.0},
        {"task": "t", "model": "m2", "created_at": "4", "settings": {"backend": "unsloth"}, "final_score": 1.0},
    ]

    summary = _backend_summary(rows, "t", "m")

    assert [(r["settings"]["backend"], r["final_score"]) for r in summary] == [
        ("lm-studio", 0.8),
        ("unsloth", 0.9),
    ]
    # Older rows without a recorded backend still group together.
    legacy = _backend_summary([{"task": "t", "model": "m", "settings": {}}], "t")
    assert legacy[0]["settings"] == {}
