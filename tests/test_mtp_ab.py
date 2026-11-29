"""Built-in MTP A/B engine — core and edge-case tests."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from lm_optimizer.domain.configuration import LoadConfiguration
from lm_optimizer.services import mtp_ab
from lm_optimizer.services.host.lm_studio import LoadModelResult
from lm_optimizer.services.mtp_ab import run_mtp_ab


class FakeClient:
    def __init__(self, speeds, loaded=None):
        self.speeds = list(speeds)
        self.loaded = loaded or []
        self.unloads = 0

    async def ensure_unloaded(self, model_id):
        self.unloads += 1
        return True

    async def get_loaded_instances(self):
        return list(self.loaded)

    async def chat_completion(self, **kwargs):
        return {
            "_stats": {
                "tokens_per_second": self.speeds.pop(0),
                "estimated_ttft_ms": 1000.0,
            }
        }


def _fake_loader(monkeypatch, echoes):
    calls = []

    async def fake(client, model_id, cfg, gpu_via_cli=False):
        calls.append((cfg, gpu_via_cli))
        applied = {
            "context_length": cfg.context_length,
            "speculative_draft_mtp": echoes[len(calls) - 1],
        }
        result = LoadModelResult(
            success=True, loaded_config=LoadConfiguration(**applied)
        )
        return result, "REST", applied

    monkeypatch.setattr(mtp_ab, "load_with_channel", fake)
    return calls


def test_measures_baseline_and_mtp(monkeypatch):
    calls = _fake_loader(monkeypatch, [False, True])
    client = FakeClient([2.0, 2.0, 2.0, 3.0, 3.0, 3.0])
    report = asyncio.run(
        run_mtp_ab(
            client,
            "ternary-bonsai-2.5-27b",
            LoadConfiguration(context_length=8192, flash_attention=True),
        )
    )
    assert report.baseline.ok is True
    assert report.baseline.echo_mtp is False
    assert report.baseline.tok_s_median == pytest.approx(2.0)
    assert report.mtp.ok is True
    assert report.mtp.echo_mtp is True
    assert report.mtp.tok_s_median == pytest.approx(3.0)
    assert report.speedup == pytest.approx(1.5)
    assert report.comparison_valid is True
    assert calls[0][0].speculative_draft_mtp is False
    assert calls[1][0].speculative_draft_mtp is True
    assert "quality not measured" in report.notes


def test_baseline_echo_keeps_mtp_is_invalid(monkeypatch):
    _fake_loader(monkeypatch, [True, True])
    client = FakeClient([2.0, 2.0, 2.0])
    report = asyncio.run(
        run_mtp_ab(client, "m", LoadConfiguration(context_length=4096))
    )
    assert report.comparison_valid is False
    assert report.speedup is None
    assert any("baseline" in note.lower() for note in report.notes)


def _failing_loader(monkeypatch, echoes, fail_call):
    calls = []

    async def fake(client, model_id, cfg, gpu_via_cli=False):
        calls.append(cfg)
        idx = len(calls) - 1
        if idx == fail_call:
            return LoadModelResult(success=False, error="boom"), "REST", {}
        applied = {
            "context_length": cfg.context_length,
            "speculative_draft_mtp": echoes[idx],
        }
        result = LoadModelResult(
            success=True, loaded_config=LoadConfiguration(**applied)
        )
        return result, "REST", applied

    monkeypatch.setattr(mtp_ab, "load_with_channel", fake)
    return calls


class _UnloadFailClient(FakeClient):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.unload_calls = 0

    async def ensure_unloaded(self, model_id):
        self.unload_calls += 1
        return self.unload_calls == 1


def test_mtp_load_failure_records_error(monkeypatch):
    _failing_loader(monkeypatch, [False, True], fail_call=1)
    client = FakeClient([2.0, 2.0, 2.0])
    report = asyncio.run(
        run_mtp_ab(client, "m", LoadConfiguration(context_length=4096))
    )
    assert report.baseline.ok is True
    assert report.mtp.ok is False
    assert report.mtp.error == "boom"
    assert report.speedup is None
    assert report.comparison_valid is False


def test_unload_failure_stops_before_next_load(monkeypatch):
    calls = _fake_loader(monkeypatch, [False, True])
    client = _UnloadFailClient([2.0, 2.0, 2.0])
    report = asyncio.run(
        run_mtp_ab(client, "m", LoadConfiguration(context_length=4096))
    )
    assert len(calls) == 1
    assert report.mtp is None or report.mtp.ok is False
    assert any("unload" in note.lower() for note in report.notes)


def test_max_token_variants_add_probes(monkeypatch):
    calls = _fake_loader(monkeypatch, [False, True, True, True])
    client = FakeClient([2.0, 2.0, 2.0, 3.0, 3.0, 3.0, 3.2, 3.2, 3.2, 3.3, 3.3, 3.3])
    report = asyncio.run(
        run_mtp_ab(
            client,
            "m",
            LoadConfiguration(context_length=4096),
            max_tokens_variants=(3, 8),
        )
    )
    assert [p.label for p in report.max_tokens] == ["mtp_max_3", "mtp_max_8"]
    assert [p.echo_mtp for p in report.max_tokens] == [True, True]
    assert calls[2][0].speculative_draft_max_tokens == 3
    assert calls[3][0].speculative_draft_max_tokens == 8


def test_echo_without_mtp_field_is_invalid(monkeypatch):
    _fake_loader(monkeypatch, [None, None])
    client = FakeClient([2.0, 2.0, 2.0])
    report = asyncio.run(
        run_mtp_ab(client, "m", LoadConfiguration(context_length=4096))
    )
    assert report.comparison_valid is False
    assert report.speedup is None
    assert any("echo" in note.lower() for note in report.notes)


def test_report_round_trips_through_json(monkeypatch):
    _fake_loader(monkeypatch, [False, True])
    client = FakeClient([2.0, 2.0, 2.0, 3.0, 3.0, 3.0])
    report = asyncio.run(
        run_mtp_ab(client, "m", LoadConfiguration(context_length=4096))
    )
    payload = json.loads(json.dumps(report.to_dict()))
    assert payload["schema"] == 1
    assert payload["comparison_valid"] is True
    assert payload["baseline"]["tok_s_median"] == 2.0
    assert payload["mtp"]["tok_s_median"] == 3.0


def test_gpu_ratio_not_applied_is_invalid(monkeypatch):
    calls = []

    async def fake(client, model_id, cfg, gpu_via_cli=False):
        calls.append(cfg)
        applied = {
            "context_length": cfg.context_length,
            "speculative_draft_mtp": [False, True][len(calls) - 1],
        }
        result = LoadModelResult(
            success=True, loaded_config=LoadConfiguration(**applied)
        )
        return result, "REST", applied

    monkeypatch.setattr(mtp_ab, "load_with_channel", fake)
    client = FakeClient([2.0, 2.0, 2.0, 3.0, 3.0, 3.0])
    report = asyncio.run(
        run_mtp_ab(
            client, "m", LoadConfiguration(context_length=4096, gpu_ratio=0.5)
        )
    )
    assert report.comparison_valid is False
    assert report.speedup is None
    assert any("gpu_ratio" in note for note in report.notes)


def test_foreign_model_aborts_without_load(monkeypatch):
    calls = _fake_loader(monkeypatch, [False, True])
    client = FakeClient([2.0], loaded=[{"model": "someone-elses-model"}])
    report = asyncio.run(
        run_mtp_ab(client, "m", LoadConfiguration(context_length=4096))
    )
    assert calls == []
    assert report.comparison_valid is False
    assert any(
        "foreign" in note.lower() or "loaded" in note.lower()
        for note in report.notes
    )


def test_chat_errors_are_recorded(monkeypatch):
    _fake_loader(monkeypatch, [False, True])

    class FailClient(FakeClient):
        async def chat_completion(self, **kwargs):
            raise RuntimeError("HTTP 500: Model is unloaded")

    report = asyncio.run(
        run_mtp_ab(FailClient([]), "m", LoadConfiguration(context_length=4096))
    )
    assert report.baseline.ok is False
    assert "HTTP 500" in (report.baseline.error or "")


def test_echo_probe_model_is_not_foreign(monkeypatch):
    class ProbeClient(FakeClient):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._models_cache = [
                SimpleNamespace(id="qwen3.8-9b-distill", size_bytes=100)
            ]

    calls = _fake_loader(monkeypatch, [False, True])
    client = ProbeClient(
        [2.0, 2.0, 2.0, 3.0, 3.0, 3.0],
        loaded=[{"model": "qwen3.8-9b-distill"}],
    )
    report = asyncio.run(
        run_mtp_ab(
            client, "ternary-bonsai-2.5-27b",
            LoadConfiguration(context_length=8192),
        )
    )
    assert calls != []
    assert report.baseline.ok is True
