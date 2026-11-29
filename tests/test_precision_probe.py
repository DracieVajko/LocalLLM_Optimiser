"""Benchmark precision probe: three prompts at two temperatures, always unload."""

import asyncio
from types import SimpleNamespace

from lm_optimizer.services.benchmark import BenchmarkService
from lm_optimizer.domain.models import LoadConfiguration


class FakeClient:
    def __init__(self, load_ok=True):
        self.load_ok = load_ok
        self.calls = []
        self.unloaded = []

    async def load_model(self, model_id, config):
        self.calls.append(("load", model_id, config.context_length))
        return SimpleNamespace(success=self.load_ok, error=None if self.load_ok else "no vram")

    async def chat_completion(self, **kwargs):
        self.calls.append(("chat", kwargs["temperature"], kwargs["input_text"][:12]))
        return {
            "choices": [{"message": {"content": "answer"}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 1},
        }

    async def ensure_unloaded(self, model_id):
        self.unloaded.append(model_id)
        return True


def test_precision_probe_load_failure_is_reported_and_unloads():
    client = FakeClient(load_ok=False)
    svc = BenchmarkService(client)
    out = asyncio.run(svc.precision_probe("m", LoadConfiguration(context_length=4096)))
    assert "Model load failed" in out["error"]
    assert client.unloaded == ["m"]


def test_precision_probe_runs_all_prompts_at_both_temperatures():
    client = FakeClient()
    svc = BenchmarkService(client)
    out = asyncio.run(
        svc.precision_probe("m", LoadConfiguration(context_length=4096), low_temp=0.2)
    )
    assert "error" not in out
    assert len(out["tests"]) == 3
    for entry in out["tests"].values():
        assert entry["low_temp"] == 0.2
        assert entry["default_text"] == "answer"
        assert entry["low_text"] == "answer"
    chats = [c for c in client.calls if c[0] == "chat"]
    assert len(chats) == 6
    assert client.unloaded == ["m"]
