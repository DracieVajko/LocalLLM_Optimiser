"""Standalone `lab mtp` command (Task 5)."""
import json
from types import SimpleNamespace

from typer.testing import CliRunner

from lm_optimizer.cli import lab
from lm_optimizer.domain.configuration import LoadConfiguration
from lm_optimizer.services.mtp_ab import MtpAbReport, MtpProbe


class _FakeClient:
    async def connect(self):
        return None

    async def close(self):
        return None


def _report(valid=True):
    return MtpAbReport(
        model="ternary-bonsai-2.5-27b",
        baseline=MtpProbe("baseline", True, False),
        mtp=MtpProbe("mtp", True, True),
        speedup=1.2,
        comparison_valid=valid,
    )


def _patch_winner(monkeypatch):
    winner = SimpleNamespace(
        config=LoadConfiguration(context_length=8192), context_length=8192
    )
    run = SimpleNamespace(
        model=SimpleNamespace(id="ternary-bonsai-2.5-27b"),
        get_best_config=lambda: winner,
    )
    monkeypatch.setattr(lab, "run_repo", SimpleNamespace(get=lambda rid: run))
    monkeypatch.setattr(lab, "_client", lambda: _FakeClient())
    return run


def test_lab_mtp_requires_run_id_or_config():
    result = CliRunner().invoke(lab.app, ["mtp"])
    assert result.exit_code == 2
    assert "--run-id" in result.output and "--config" in result.output


def test_lab_mtp_run_id_resolves_winner(monkeypatch, tmp_path):
    _patch_winner(monkeypatch)

    async def fake_run(*a, **k):
        assert k.get("context") == 8192
        return _report(True)

    monkeypatch.setattr(lab, "run_mtp_ab", fake_run)
    out = tmp_path / "out.json"
    result = CliRunner().invoke(
        lab.app, ["mtp", "--run-id", "r", "--output", str(out)]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(out.read_text(encoding="utf-8"))["model"] == "ternary-bonsai-2.5-27b"


def test_lab_mtp_invalid_comparison_exits_1(monkeypatch, tmp_path):
    _patch_winner(monkeypatch)

    async def fake_run(*a, **k):
        return _report(False)

    monkeypatch.setattr(lab, "run_mtp_ab", fake_run)
    result = CliRunner().invoke(
        lab.app, ["mtp", "--run-id", "r", "--output", str(tmp_path / "out.json")]
    )
    assert result.exit_code == 1


def test_lab_mtp_config_requires_model(tmp_path):
    cfg = tmp_path / "cfg.json"
    cfg.write_text('{"context_length": 4096}', encoding="utf-8")
    result = CliRunner().invoke(lab.app, ["mtp", "--config", str(cfg)])
    assert result.exit_code == 2
    assert "--model" in result.output
