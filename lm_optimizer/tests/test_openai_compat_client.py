"""OpenAICompatClient and engine registry tests - mocked transport, no live calls."""

import subprocess

import httpx
import pytest

from lm_optimizer.backends.base import assert_conforms
from lm_optimizer.backends.openai_compat import OpenAICompatClient
from lm_optimizer.engines import (
    ALL_BACKENDS,
    ENGINE_PRESETS,
    OPENAI_COMPAT_ENGINES,
    get_engine_preset,
)

MODELS_PAYLOAD = {
    "object": "list",
    "data": [
        {"id": "gemma-e2b-ik", "object": "model", "owned_by": "llamacpp"},
        {"id": "other-model", "object": "model"},
    ],
}

CHAT_PAYLOAD = {
    "id": "chatcmpl-1",
    "object": "chat.completion",
    "choices": [
        {
            "index": 0,
            "message": {"role": "assistant", "content": "ahoj"},
            "finish_reason": "stop",
        }
    ],
    "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
}


def _handler(request: httpx.Request) -> httpx.Response:
    if request.method == "GET" and request.url.path == "/v1/models":
        return httpx.Response(200, json=MODELS_PAYLOAD)
    if request.method == "GET" and request.url.path == "/health":
        return httpx.Response(200, json={"status": "ok"})
    if request.method == "POST" and request.url.path == "/v1/chat/completions":
        return httpx.Response(200, json=CHAT_PAYLOAD)
    return httpx.Response(404, json={"error": "not found"})


def _client(**kwargs) -> OpenAICompatClient:
    return OpenAICompatClient(
        engine="ik-llama",
        transport=httpx.MockTransport(_handler),
        **kwargs,
    )


# --- registry ---------------------------------------------------------------


def test_registry_keys_match_presets():
    for key, preset in ENGINE_PRESETS.items():
        assert preset.key == key
    assert set(OPENAI_COMPAT_ENGINES) == set(ENGINE_PRESETS)


def test_all_backends_includes_legacy_and_engines():
    for name in ("lm-studio", "ollama", "llama-cpp", "unsloth", "strata", "mote"):
        assert name in ALL_BACKENDS


def test_get_engine_preset_unknown():
    with pytest.raises(ValueError, match="Unknown engine"):
        get_engine_preset("nope")


def test_engine_without_default_endpoint_needs_base_url():
    with pytest.raises(ValueError, match="--base-url"):
        OpenAICompatClient(engine="strata")


# --- client -----------------------------------------------------------------


async def test_openai_compat_conforms():
    assert_conforms(_client())


async def test_connect_and_list_models():
    client = _client()
    try:
        await client.connect()
        models = await client.list_models()
        assert [m.id for m in models] == ["gemma-e2b-ik", "other-model"]
        assert client.capabilities.get_supported_load_params() == []
    finally:
        await client.close()


async def test_generate_merges_extra_body():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/chat/completions":
            import json

            seen.update(json.loads(request.content))
            return httpx.Response(200, json=CHAT_PAYLOAD)
        return httpx.Response(200, json=MODELS_PAYLOAD)

    client = OpenAICompatClient(
        engine="ik-llama",
        transport=httpx.MockTransport(handler),
        extra_body={"chat_template_kwargs": {"enable_thinking": False}},
    )
    try:
        reply = await client.generate("gemma-e2b-ik", "hi", {"max_tokens": 8})
        assert reply["choices"][0]["message"]["content"] == "ahoj"
        assert seen["chat_template_kwargs"] == {"enable_thinking": False}
        assert seen["max_tokens"] == 8
    finally:
        await client.close()


async def test_reasoning_split_is_normalized():
    """A thinking-only reply keeps its text reachable as thinking_text."""
    thinking_reply = {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "reasoning_content": "Thinking Process: 1. ...",
                }
            }
        ],
        "usage": {"prompt_tokens": 5, "completion_tokens": 9},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/chat/completions":
            return httpx.Response(200, json=thinking_reply)
        return httpx.Response(200, json=MODELS_PAYLOAD)

    client = OpenAICompatClient(engine="ik-llama", transport=httpx.MockTransport(handler))
    try:
        reply = await client.generate("gemma-e2b-ik", "hi")
        assert reply["thinking_text"].startswith("Thinking Process")
        assert reply["choices"][0]["message"]["content"] == ""
    finally:
        await client.close()


async def test_server_timings_feed_stats():
    """llama.cpp's own timings win over wall-clock so a remote link doesn't skew tok/s."""
    import json

    timed_reply = {
        **CHAT_PAYLOAD,
        "timings": {
            "prompt_n": 5,
            "prompt_ms": 250.0,
            "predicted_n": 2,
            "predicted_ms": 100.0,
            "predicted_per_second": 20.0,
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/chat/completions":
            assert json.loads(request.content)["messages"]
            return httpx.Response(200, json=timed_reply)
        return httpx.Response(200, json=MODELS_PAYLOAD)

    client = OpenAICompatClient(engine="ik-llama", transport=httpx.MockTransport(handler))
    try:
        reply = await client.generate("gemma-e2b-ik", "hi")
        assert reply["_stats"]["tokens_per_second"] == 20.0
        assert reply["_stats"]["time_to_first_token_seconds"] == 0.25
        assert reply["_stats"]["completion_tokens"] == 2
    finally:
        await client.close()


async def test_timeout_cap_semantics():
    """Cap alone is the budget; it still limits an explicit timeout."""
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/chat/completions":
            seen.update(request.extensions.get("timeout") or {})
            return httpx.Response(200, json=CHAT_PAYLOAD)
        return httpx.Response(200, json=MODELS_PAYLOAD)

    client = OpenAICompatClient(
        engine="ik-llama", transport=httpx.MockTransport(handler), timeout=120.0
    )
    try:
        await client.chat_completion(model="gemma-e2b-ik", input_text="hi", timeout_cap_s=1800.0)
        assert seen["read"] == 1800.0

        seen.clear()
        await client.chat_completion(
            model="gemma-e2b-ik", input_text="hi", timeout_s=3600.0, timeout_cap_s=600.0
        )
        assert seen["read"] == 600.0
    finally:
        await client.close()


async def test_load_model_is_verified_noop():
    client = _client()
    try:
        ok = await client.load_model("gemma-e2b-ik", None)
        assert ok.success is True
        missing = await client.load_model("not-served", None)
        assert missing.success is False
        assert "does not serve" in (missing.error or "")
    finally:
        await client.close()


async def test_unload_refuses_external_server():
    client = _client()
    try:
        assert await client.unload("gemma-e2b-ik") is False
    finally:
        await client.close()


async def test_process_mode_starts_with_extra_args(monkeypatch):
    captured: list[list[str]] = []

    class _FakeProc:
        returncode = 0

        def poll(self):
            return None

        def terminate(self):
            return None

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(
        subprocess, "Popen", lambda cmd, **kw: (captured.append(cmd), _FakeProc())[1]
    )
    client = _client(
        server_command=["engine.exe", "--model", "{model}"],
        extra_args=["--threads", "4"],
    )

    async def _healthy() -> bool:
        return True

    monkeypatch.setattr(client, "health_check", _healthy)
    try:
        result = await client.load_model("m.gguf", None)
        assert result.success is True
        assert captured == [
            [
                "engine.exe",
                "--model",
                "m.gguf",
                "--threads",
                "4",
                "--host",
                "127.0.0.1",
                "--port",
                "8092",
            ]
        ]
        assert await client.unload("m.gguf") is True
    finally:
        await client.close()


async def test_process_mode_reports_missing_executable():
    client = _client(server_command=["definitely-not-an-engine-xyz"])
    try:
        result = await client.load_model("m.gguf", None)
        assert result.success is False
        assert "cannot start" in (result.error or "")
    finally:
        await client.close()
