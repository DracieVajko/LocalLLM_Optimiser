"""CLI command `lab mtp-models` (Task 2)."""
import json

from typer.testing import CliRunner

from lm_optimizer.cli import lab


def _patch_service(monkeypatch, models, support=None, reports=None):
    monkeypatch.setattr(lab.mtp_models_svc, "list_lms_models", lambda: models)
    monkeypatch.setattr(lab.mtp_models_svc, "load_mtp_support", lambda: support or {})
    monkeypatch.setattr(lab.mtp_models_svc, "collect_reports", lambda: reports or {})


def test_lists_on_disk_models(monkeypatch):
    _patch_service(
        monkeypatch,
        [{"modelKey": "qwen3.8-9b-distill", "path": "p", "sizeBytes": 5_780_000_000}],
        {"p": True},
    )
    result = CliRunner().invoke(lab.app, ["mtp-models"])
    assert result.exit_code == 0, result.output
    assert "MTP capability" in result.output
    data = json.loads(CliRunner().invoke(lab.app, ["mtp-models", "--json"]).output)
    assert data[0]["model"] == "qwen3.8-9b-distill"
    assert data[0]["mtp"] == "yes"


def test_off_disk_model_only_with_all(monkeypatch):
    seen = {}

    def fake_build(models, support, reports, *, include_all=False):
        seen["all"] = include_all
        return [{
            "model": "historical-model",
            "on_disk": False,
            "size_gb": 1.0,
            "mtp": "yes",
            "tested": "no",
            "speedup": None,
            "recommendation": "not tested",
            "command": "",
        }]

    _patch_service(monkeypatch, [])
    monkeypatch.setattr(lab.mtp_models_svc, "build_rows", fake_build)
    default = CliRunner().invoke(lab.app, ["mtp-models", "--json"])
    assert default.exit_code == 0 and seen["all"] is False
    assert json.loads(default.output) == []
    all_mode = CliRunner().invoke(lab.app, ["mtp-models", "--all", "--json"])
    assert all_mode.exit_code == 0 and seen["all"] is True
    assert json.loads(all_mode.output)[0]["model"] == "historical-model"


def test_json_output(monkeypatch):
    _patch_service(monkeypatch, [])
    result = CliRunner().invoke(lab.app, ["mtp-models", "--json"])
    assert result.exit_code == 0
    assert result.output.strip().startswith("[")
