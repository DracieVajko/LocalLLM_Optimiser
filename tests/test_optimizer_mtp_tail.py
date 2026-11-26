"""Post-winner MTP A/B tail: additive, never changes the run outcome."""
import asyncio

import pytest
from unittest.mock import MagicMock

from lm_optimizer.domain.configuration import LoadConfiguration
from lm_optimizer.domain.enums import ConfigurationStatus
from lm_optimizer.domain.model import ModelIdentity
from lm_optimizer.domain.run import ConfigurationResult, OptimizationRun
from lm_optimizer.services.mtp_ab import MtpAbReport, MtpProbe
from lm_optimizer.services.orchestration.optimizer import (
    AdaptiveOptimizer,
    OptimizationState,
)


@pytest.fixture(autouse=True)
def _no_db_writes(monkeypatch):
    monkeypatch.setattr(
        "lm_optimizer.services.orchestration.optimizer.run_repo.save",
        lambda run: str(run.id),
    )


def _optimizer():
    run = OptimizationRun(
        model=ModelIdentity(id="ternary-bonsai-2.5-27b", name="Bonsai")
    )
    run.benchmark_params = {"mtp_ab": True}
    opt = AdaptiveOptimizer.__new__(AdaptiveOptimizer)
    opt.client = MagicMock()
    opt.state = OptimizationState(run=run, search_space=MagicMock())
    opt._log_event = lambda *a, **k: None
    opt._checkpoint = lambda *a, **k: None
    return opt


def _winner():
    return ConfigurationResult(
        config=LoadConfiguration(context_length=8192, flash_attention=True),
        context_length=8192,
        status=ConfigurationStatus.PASSED,
        score=0.9,
    )


def test_tail_persists_report_and_artifact(monkeypatch, tmp_path):
    report = MtpAbReport(
        model="ternary-bonsai-2.5-27b",
        baseline=MtpProbe("baseline", True, False),
        mtp=MtpProbe("mtp", True, True),
        speedup=1.2,
        comparison_valid=True,
    )

    async def fake_run(*a, **k):
        return report

    monkeypatch.setattr("lm_optimizer.services.mtp_ab.run_mtp_ab", fake_run)
    opt = _optimizer()
    asyncio.run(opt._run_mtp_ab(_winner(), results_dir=tmp_path))
    assert opt.state.run.benchmark_params["mtp_ab"]["speedup"] == 1.2
    assert list(tmp_path.glob("mtp-ab-*.json"))


def test_tail_failure_does_not_change_status(monkeypatch, tmp_path):
    async def boom(*a, **k):
        raise RuntimeError("load exploded")

    monkeypatch.setattr("lm_optimizer.services.mtp_ab.run_mtp_ab", boom)
    opt = _optimizer()
    before = opt.state.run.status
    asyncio.run(opt._run_mtp_ab(_winner(), results_dir=tmp_path))
    assert opt.state.run.status == before
    assert "load exploded" in opt.state.run.benchmark_params["mtp_ab"]["error"]


def test_advanced_settings_mtp_ab_property():
    from lm_optimizer.services.advanced_settings import AdvancedSettings

    assert AdvancedSettings({"mtp_ab": True}).mtp_ab is True
    assert AdvancedSettings({}).mtp_ab is False
