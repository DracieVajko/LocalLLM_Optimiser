"""Honesty guards for the inference-only Unsloth backend.

Unsloth Desktop owns model loading in phase A, so:

- optimize must refuse before any load (it would "optimize" load configs the
  app never applies), with exit code 2 and a message naming phase B;
- the ModelGate release path must tolerate ``unload_model -> False``: the
  user's model stays loaded and nothing raises;
- benchmark/sandbox runs must report the context Unsloth actually serves
  (``/v1/props``), not the requested load config, and mark the config
  verification UNKNOWN.
"""

import asyncio

import httpx
from typer.testing import CliRunner

from lm_optimizer.cli.main import app
from lm_optimizer.config import config
from lm_optimizer.domain.models import LoadConfiguration
from lm_optimizer.services.host.unsloth import UnslothClient
from lm_optimizer.services.model_gate import ModelGate, ModelLease


def _client(handler):
    return UnslothClient(
        base_url="http://unsloth.test",
        api_key="sk-unsloth-test",
        transport=httpx.MockTransport(handler),
    )


# --- optimize refuses before touching anything -----------------------------


def test_optimize_refuses_unsloth(monkeypatch):
    monkeypatch.setattr(config, "backend", "unsloth")
    result = CliRunner().invoke(app, ["optimize", "m"])
    assert result.exit_code == 2
    assert "phase B" in result.output


def test_optimize_guard_helper_only_refuses_unsloth():
    from lm_optimizer.services.host.unsloth import refuse_optimize_on_unsloth

    class Other:
        backend_name = "lm-studio"

    assert refuse_optimize_on_unsloth(_client(lambda r: httpx.Response(200))) is not None
    assert refuse_optimize_on_unsloth(Other()) is None


# --- release never unloads the user's model --------------------------------


def test_unsloth_release_keeps_model_loaded():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200, json={"data": [{"id": "qwen4", "loaded": True}]})

    client = _client(handler)
    gate = ModelGate(client)
    lease = ModelLease(model="qwen4", loaded_by_gate=True)

    released = asyncio.run(gate.release(lease))

    assert released is False  # honest: nothing was unloaded
    assert not any("unload" in path for path in calls)
    assert asyncio.run(client.get_loaded_instances())  # still loaded


def test_release_tolerates_unload_false():
    class Refusing:
        backend_name = "unsloth"

        async def unload(self, model_id):
            return False

    gate = ModelGate(Refusing())
    assert asyncio.run(gate.release(ModelLease(model="m", loaded_by_gate=True))) is False


# --- context honesty: report what Unsloth loaded, not what was requested ----


def test_props_context_prefers_default_generation_settings():
    def handler(request):
        assert request.url.path == "/v1/props"
        return httpx.Response(
            200,
            json={"default_generation_settings": {"n_ctx": 23552}, "n_ctx": 4096},
        )

    assert asyncio.run(_client(handler).get_context_length()) == 23552


def test_props_context_falls_back_to_top_level_n_ctx():
    def handler(request):
        return httpx.Response(200, json={"n_ctx": 16384})

    assert asyncio.run(_client(handler).get_context_length()) == 16384


def test_props_failure_reports_no_context_instead_of_raising():
    def handler(request):
        return httpx.Response(500, json={"error": "boom"})

    assert asyncio.run(_client(handler).get_context_length()) is None


def test_props_malformed_body_reports_no_context():
    def handler(request):
        return httpx.Response(200, content=b"not json")

    assert asyncio.run(_client(handler).get_context_length()) is None


def test_benchmark_reports_loaded_context_not_requested(tmp_path, monkeypatch):
    from lm_optimizer.cli import lab
    from lm_optimizer.services import model_gate, sandbox_context

    monkeypatch.chdir(tmp_path)
    # The caller asks for 8192, but Unsloth is already serving 23552.
    monkeypatch.setattr(
        sandbox_context,
        "resolve_sandbox_load",
        lambda model_id, requested=None: (
            LoadConfiguration(context_length=8192),
            8192,
        ),
    )

    async def no_probes(**kwargs):
        return []

    # Never probe the real LM Studio/Ollama/llama.cpp endpoints from a test.
    monkeypatch.setattr(model_gate, "probe_backends", no_probes)

    def handler(request):
        path = request.url.path
        if path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "qwen4", "loaded": True}]})
        if path == "/v1/props":
            return httpx.Response(
                200, json={"default_generation_settings": {"n_ctx": 23552}}
            )
        if path == "/v1/chat/completions":
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": (
                                    "## Summary\n"
                                    "The dashboard is prioritized; the export fix "
                                    "and the timeline are next.\n\n"
                                    "## Email\n"
                                    "Subject: Follow-up on the dashboard\n\n"
                                    "Dear Alice,\n\n"
                                    "The next step is the demo by Friday; the "
                                    "updated timeline follows by Wednesday.\n\n"
                                    "Best regards,\nBob"
                                )
                            }
                        }
                    ]
                },
            )
        return httpx.Response(404)

    monkeypatch.setattr(lab, "_client", lambda: _client(handler))

    payload = lab._run_sandbox_one("email_write", "qwen4", context_length=8192)

    assert payload["context_length"] == 23552
    assert payload["config_verification"]["requested"] == 8192
    assert payload["config_verification"]["verification"] == "UNKNOWN"
    assert "not applied" in payload["config_verification"]["note"]
