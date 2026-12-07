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
import json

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


def _sandbox_payload(tmp_path, monkeypatch, props_response):
    """Run one Unsloth sandbox task with a scripted ``/v1/props`` answer."""
    from lm_optimizer.cli import lab
    from lm_optimizer.services import model_gate, sandbox_context

    monkeypatch.chdir(tmp_path)
    # The caller asks for 8192; Unsloth's own load config decides the rest.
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
            return props_response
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

    history = tmp_path / "results" / "sandbox_runs.jsonl"
    rows = [
        json.loads(line)
        for line in history.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return payload, rows[-1]


def test_benchmark_reports_loaded_context_not_requested(tmp_path, monkeypatch):
    payload, row = _sandbox_payload(
        tmp_path,
        monkeypatch,
        httpx.Response(200, json={"default_generation_settings": {"n_ctx": 23552}}),
    )

    assert payload["context_length"] == 23552
    assert payload["config_verification"]["requested"] == 8192
    assert payload["config_verification"]["verification"] == "UNKNOWN"
    assert "not applied" in payload["config_verification"]["note"]
    assert row["settings"]["context_length"] == 23552


def test_benchmark_reports_unknown_context_when_props_fails(tmp_path, monkeypatch):
    payload, row = _sandbox_payload(
        tmp_path, monkeypatch, httpx.Response(500, json={"error": "boom"})
    )

    # The requested 8192 was never applied, so it must not be presented as
    # the loaded context anywhere: payload, verification or run settings.
    assert payload["context_length"] is None
    assert payload["config_verification"]["requested"] == 8192
    assert payload["config_verification"]["loaded"] is None
    assert payload["config_verification"]["verification"] == "UNKNOWN"
    assert "not applied" in payload["config_verification"]["note"]
    assert row["settings"]["context_length"] is None


def test_benchmark_display_shows_reported_context_and_note(monkeypatch):
    import io

    from rich.console import Console

    from lm_optimizer.cli import main as cli
    from lm_optimizer.domain.run import ConfigurationResult

    buffer = io.StringIO()
    monkeypatch.setattr(cli, "console", Console(file=buffer, width=200))

    result = ConfigurationResult(context_length=8192)
    result.generation = {
        "load_verification": {
            "requested": {"context_length": 8192},
            "actual": None,
            "verification": "UNKNOWN",
        }
    }

    cli._display_benchmark_result(
        result, "qwen4", backend="unsloth", loaded_context=23552
    )

    output = buffer.getvalue()
    assert "23552" in output
    assert "Requested Context" in output and "8192" in output
    assert "UNKNOWN" in output
    assert "Unsloth manages loading; the requested load config was not applied" in output


def test_benchmark_display_labels_unknown_context(monkeypatch):
    import io

    from rich.console import Console

    from lm_optimizer.cli import main as cli
    from lm_optimizer.domain.run import ConfigurationResult

    buffer = io.StringIO()
    monkeypatch.setattr(cli, "console", Console(file=buffer, width=200))

    result = ConfigurationResult(context_length=8192)

    cli._display_benchmark_result(result, "qwen4", backend="unsloth")

    output = buffer.getvalue()
    assert "unknown (requested 8192, unverified)" in output
    assert "Unsloth manages loading; the requested load config was not applied" in output


def test_benchmark_display_unchanged_for_other_backends(monkeypatch):
    import io

    from rich.console import Console

    from lm_optimizer.cli import main as cli
    from lm_optimizer.domain.run import ConfigurationResult

    buffer = io.StringIO()
    monkeypatch.setattr(cli, "console", Console(file=buffer, width=200))

    cli._display_benchmark_result(
        ConfigurationResult(context_length=8192), "qwen4", backend="lm-studio"
    )

    output = buffer.getvalue()
    assert "Context Length" in output and "8192" in output
    assert "Unsloth" not in output
