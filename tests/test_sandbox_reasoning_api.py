"""Sandbox API: reasoning level is passed through and recorded, never dropped."""

import asyncio
from types import SimpleNamespace

from lm_optimizer.api import routes
from lm_optimizer.services import model_gate, sandbox_history, sandbox_runner


class FakeBackground:
    def __init__(self):
        self.calls = []

    def add_task(self, func, *args):
        self.calls.append((func, args))


def test_endpoint_passes_reasoning_to_worker():
    background = FakeBackground()
    response = routes.lab_sandbox_run(
        {
            "task": "email_write",
            "model": "m",
            "reasoning": "xhigh",
            # Explicit 0 keeps the assertion independent of the saved setting.
            "max_output_tokens": 0,
        },
        background,
    )
    assert response["status"] == "pending"
    _, args = background.calls[0]
    # job id, task, model, reasoning, min speed, output cap, cad engine, retakes
    assert args[1:] == ("email_write", "m", "xhigh", 1.0, 0, "", "improve")


def test_worker_sends_reasoning_to_backend(monkeypatch):
    captured = {}

    class FakeClient:
        async def chat_completion(self, **kwargs):
            captured.update(kwargs)
            return {"choices": [{"message": {"content": "done"}}]}

        async def close(self):
            return None

    async def fake_client(*args, **kwargs):
        return FakeClient()

    monkeypatch.setattr(routes, "get_lm_client", fake_client)

    lease = SimpleNamespace(
        load_s=0.0, load_measured=True, reused=False, fallback=False, model="m"
    )

    class FakeGate:
        def __init__(self, client):
            pass

        async def acquire(self, *args, **kwargs):
            return lease

        async def release(self, *args, **kwargs):
            return True

    monkeypatch.setattr(model_gate, "ModelGate", FakeGate)
    fake_result = SimpleNamespace(as_dict=lambda: {"final_score": 1.0})

    async def fake_run(self, generate):
        await generate("")
        return fake_result

    monkeypatch.setattr(sandbox_runner.SandboxRunner, "run_async", fake_run)
    monkeypatch.setattr(sandbox_runner, "apply_retention", lambda *a, **k: [])
    monkeypatch.setattr(sandbox_history, "record_run", lambda *a, **k: None)

    routes._sandbox_jobs["reasoning-job"] = {"status": "pending"}
    asyncio.run(routes._run_sandbox_job("reasoning-job", "email_write", "m", "high"))
    assert captured["reasoning"] == "high"
