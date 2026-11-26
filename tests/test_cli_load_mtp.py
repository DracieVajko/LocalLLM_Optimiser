"""CLI load channel must carry built-in MTP flags (Task 1)."""
import asyncio

from lm_optimizer.domain.configuration import LoadConfiguration
from lm_optimizer.services.host import lms_cli


def _capture(monkeypatch):
    seen = {}

    def fake_run(*args, **kwargs):
        seen["args"] = list(args)
        return 0, 'Model loaded successfully. identifier "m"'

    monkeypatch.setattr(lms_cli, "run_lms", fake_run)
    monkeypatch.setattr(lms_cli, "lms_available", lambda: True)
    return seen


def test_cli_load_baseline_disables_mtp(monkeypatch):
    seen = _capture(monkeypatch)
    cfg = LoadConfiguration(
        context_length=8192, parallel=2, speculative_draft_mtp=False
    )
    ident, err = lms_cli.cli_load("m", "0.5", 8192, load_config=cfg)
    args = seen["args"]
    assert err == ""
    assert ident == "m"
    assert "--gpu" in args and "0.5" in args
    assert "--context-length" in args and "8192" in args
    assert "--parallel" in args and "2" in args
    assert "--no-speculative-draft-mtp" in args
    assert "--speculative-draft-mtp" not in args


def test_cli_load_mtp_variant_flags(monkeypatch):
    seen = _capture(monkeypatch)
    cfg = LoadConfiguration(
        context_length=8192,
        speculative_draft_mtp=True,
        speculative_draft_max_tokens=3,
        speculative_draft_min_tokens=1,
        speculative_draft_min_continue_probability=0.5,
    )
    lms_cli.cli_load("m", "max", 8192, load_config=cfg)
    args = seen["args"]
    assert "--speculative-draft-mtp" in args
    assert "--speculative-draft-max-tokens" in args and "3" in args
    assert "--speculative-draft-min-tokens" in args and "1" in args
    assert "--speculative-draft-min-continue-probability" in args and "0.5" in args
    assert "--no-speculative-draft-mtp" not in args


def test_control_adapter_forwards_config(monkeypatch):
    from lm_optimizer.services import control_adapter

    seen = {}

    def fake_cli(model_id, gpu, ctx, load_config=None):
        seen["cfg"] = load_config
        return "m", ""

    monkeypatch.setattr(control_adapter.lms_cli, "cli_load", fake_cli)
    monkeypatch.setattr(control_adapter.lms_cli, "lms_available", lambda: True)
    cfg = LoadConfiguration(gpu_ratio=0.5, context_length=8192)
    _, channel, _ = asyncio.run(
        control_adapter.load_with_channel(None, "m", cfg, gpu_via_cli=True)
    )
    assert channel == "CLI"
    assert seen["cfg"].gpu_ratio == 0.5
