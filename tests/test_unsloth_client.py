"""UnslothClient contract tests over httpx.MockTransport (no live server)."""

import asyncio
import json

import httpx
import pytest

from lm_optimizer.domain.models import LoadConfiguration
from lm_optimizer.services.host.unsloth import UnslothClient


def _client(handler):
    transport = httpx.MockTransport(handler)
    return UnslothClient(
        base_url="http://unsloth.test", api_key="sk-unsloth-test", transport=transport
    )


def test_wrong_key_is_a_clear_auth_error():
    def handler(request):
        return httpx.Response(401, json={"error": {"message": "Unauthorized"}})

    client = _client(handler)
    with pytest.raises(ConnectionError) as err:
        asyncio.run(client.connect())
    assert "Settings" in str(err.value) and "API" in str(err.value)


def test_connect_accepts_a_valid_key():
    seen = []

    def handler(request):
        seen.append((request.url.path, request.headers["Authorization"]))
        return httpx.Response(200, json={"data": [{"id": "qwen4", "loaded": True}]})

    client = _client(handler)
    asyncio.run(client.connect())
    assert seen == [("/v1/models", "Bearer sk-unsloth-test")]


def test_key_is_not_in_repr_or_models():
    def handler(request):
        assert request.headers["Authorization"] == "Bearer sk-unsloth-test"
        return httpx.Response(200, json={"data": [{"id": "qwen4", "loaded": True}]})

    client = _client(handler)
    assert "sk-unsloth-test" not in repr(client)
    models = asyncio.run(client.list_models())
    assert [m.id for m in models] == ["qwen4"]
    assert "sk-unsloth-test" not in json.dumps([m.__dict__ for m in models], default=str)


def test_load_model_requires_loaded_model():
    def handler(request):
        return httpx.Response(200, json={"data": [{"id": "qwen4", "loaded": False}]})

    client = _client(handler)
    result = asyncio.run(client.load_model("qwen4", LoadConfiguration(context_length=8192)))
    assert result.success is False
    assert "Unsloth" in (result.error or "")
    assert result.loaded_config is None


def test_load_model_succeeds_when_loaded_but_reports_unknown_config():
    def handler(request):
        return httpx.Response(200, json={"data": [{"id": "qwen4", "loaded": True}]})

    client = _client(handler)
    result = asyncio.run(client.load_model("qwen4", LoadConfiguration(context_length=8192)))
    assert result.success is True
    assert result.identifier == "qwen4"
    assert result.loaded_config is None


def test_unload_is_refused_and_never_removes_model():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200, json={"data": [{"id": "qwen4", "loaded": True}]})

    client = _client(handler)
    assert asyncio.run(client.unload_model("qwen4")) is False
    assert asyncio.run(client.ensure_unloaded("qwen4")) is False
    assert not any("unload" in path for path in calls)


def test_ensure_unloaded_is_true_when_nothing_is_loaded():
    def handler(request):
        return httpx.Response(200, json={"data": [{"id": "qwen4", "loaded": False}]})

    client = _client(handler)
    assert asyncio.run(client.ensure_unloaded("qwen4")) is True


def test_models_without_loaded_key_are_treated_as_loaded():
    """A listed model is loaded when the server omits ``loaded`` entirely."""

    def handler(request):
        return httpx.Response(200, json={"data": [{"id": "qwen4"}]})

    client = _client(handler)
    assert [i["model"] for i in asyncio.run(client.get_loaded_instances())] == ["qwen4"]
    result = asyncio.run(client.load_model("qwen4", LoadConfiguration(context_length=8192)))
    assert result.success is True


def test_explicit_loaded_false_is_not_loaded():
    """Only an explicit ``false`` means not loaded."""

    def handler(request):
        return httpx.Response(
            200, json={"data": [{"id": "qwen4", "loaded": False}]}
        )

    client = _client(handler)
    assert asyncio.run(client.get_loaded_instances()) == []


def test_chat_without_timings_keeps_metrics_null():
    def handler(request):
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "hi"}}], "usage": {}}
        )

    client = _client(handler)
    response = asyncio.run(client.chat_completion("qwen4", "hello", max_output_tokens=8))
    assert response["choices"][0]["message"]["content"] == "hi"
    assert response["_stats"] == {}


def test_chat_maps_llama_server_timings():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "hi"}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 40, "total_tokens": 60},
                "timings": {
                    "prompt_n": 20,
                    "prompt_ms": 100,
                    "prompt_per_second": 200,
                    "predicted_n": 40,
                    "predicted_ms": 500,
                    "predicted_per_second": 80,
                },
            },
        )

    client = _client(handler)
    response = asyncio.run(client.chat_completion("qwen4", "hello", max_output_tokens=8))
    assert response["_stats"] == {
        "tokens_per_second": 80.0,
        "time_to_first_token_seconds": 0.1,
        "input_tokens": 20,
        "total_output_tokens": 40,
    }


def _sse(*chunks: dict) -> bytes:
    lines = [f"data: {json.dumps(chunk)}" for chunk in chunks]
    lines.append("data: [DONE]")
    return ("\n\n".join(lines) + "\n\n").encode()


def test_stream_measures_ttft_and_decode_speed():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(
            200,
            content=_sse(
                {"choices": [{"delta": {"role": "assistant"}}]},
                {"choices": [{"delta": {"content": "Hel"}}]},
                {"choices": [{"delta": {"content": "lo"}}]},
                {
                    "choices": [{"delta": {"content": "!"}}],
                    "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15},
                },
            ),
            headers={"content-type": "text/event-stream"},
        )

    client = _client(handler)
    response = asyncio.run(client.chat_completion("qwen4", "hello", max_output_tokens=16))
    assert seen["stream"] is True
    assert seen["stream_options"] == {"include_usage": True}
    assert response["choices"][0]["message"]["content"] == "Hello!"
    stats = response["_stats"]
    assert stats["input_tokens"] == 12
    assert stats["total_output_tokens"] == 3
    assert stats["time_to_first_token_seconds"] >= 0
    assert stats["tokens_per_second"] > 0


def test_stream_without_usage_counts_chunks():
    def handler(request):
        return httpx.Response(
            200,
            content=_sse(
                {"choices": [{"delta": {"content": "a"}}]},
                {"choices": [{"delta": {"content": "b"}}]},
            ),
        )

    client = _client(handler)
    stats = asyncio.run(client.chat_completion("qwen4", "hello"))["_stats"]
    assert stats["total_output_tokens"] == 2
    assert "input_tokens" not in stats


def test_stream_carries_reasoning_channel():
    def handler(request):
        return httpx.Response(
            200,
            content=_sse(
                {"choices": [{"delta": {"reasoning_content": "think "}}]},
                {"choices": [{"delta": {"content": "4"}}]},
            ),
        )

    client = _client(handler)
    response = asyncio.run(client.chat_completion("qwen4", "2+2?"))
    assert response["thinking_text"] == "think "
    assert response["choices"][0]["message"]["content"] == "4"


def test_stream_unsupported_falls_back_to_plain_request():
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(bool(body.get("stream")))
        if body.get("stream"):
            return httpx.Response(400, json={"error": {"message": "stream not supported"}})
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "plain"}}], "usage": {}}
        )

    client = _client(handler)
    response = asyncio.run(client.chat_completion("qwen4", "hello", retry=False))
    assert response["choices"][0]["message"]["content"] == "plain"
    assert calls[0] is True and calls[-1] is False


def test_cap_hit_with_thinking_triggers_answer_handoff():
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        if len(requests) == 1:
            return httpx.Response(
                200,
                content=_sse(
                    {"choices": [{"delta": {"reasoning_content": "long analysis"}}]},
                    {
                        "choices": [{"delta": {}, "finish_reason": "length"}],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 16, "total_tokens": 26},
                    },
                ),
            )
        return httpx.Response(
            200,
            content=_sse(
                {"choices": [{"delta": {"content": "final answer"}}]},
                {
                    "choices": [],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 2, "total_tokens": 32},
                },
            ),
        )

    client = _client(handler)
    response = asyncio.run(client.chat_completion("qwen4", "hello", max_output_tokens=16))
    assert response["choices"][0]["message"]["content"] == "final answer"
    assert "long analysis" in response["thinking_text"]
    assert requests[1]["messages"][-2] == {"role": "assistant", "content": "long analysis"}
    assert "Stop reasoning now" in requests[1]["messages"][-1]["content"]
    assert response["_stats"]["total_output_tokens"] == 18


def test_looping_thinking_is_cut_and_answered():
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        if len(requests) == 1:
            loop = "Step: re-check the same wall coordinates. " * 8
            return httpx.Response(
                200,
                content=_sse(
                    {"choices": [{"delta": {"reasoning_content": loop * 5}}]},
                    {"choices": [{"delta": {"reasoning_content": loop * 5}}]},
                    {"choices": [{"delta": {"reasoning_content": loop * 5}}]},
                    {"choices": [{"delta": {"reasoning_content": loop * 5}}]},
                ),
            )
        return httpx.Response(
            200,
            content=_sse(
                {"choices": [{"delta": {"content": "final answer"}}]},
                {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 2}},
            ),
        )

    client = _client(handler)
    response = asyncio.run(client.chat_completion("qwen4", "build it", max_output_tokens=4096))
    assert response["choices"][0]["message"]["content"] == "final answer"
    # The cut happened before the stream ended, and the handoff carried the
    # reasoning back as an assistant turn.
    assert len(requests) == 2
    assert requests[1]["messages"][-2]["role"] == "assistant"
    assert "Stop reasoning now" in requests[1]["messages"][-1]["content"]


def test_short_repetition_does_not_cut():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(
            200,
            content=_sse(
                {"choices": [{"delta": {"reasoning_content": "check wall. " * 12}}]},
                {"choices": [{"delta": {"content": "ok"}}]},
            ),
        )

    client = _client(handler)
    response = asyncio.run(client.chat_completion("qwen4", "hello", max_output_tokens=4096))
    assert response["choices"][0]["message"]["content"] == "ok"
    assert len(calls) == 1


def test_no_handoff_when_content_present():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(
            200,
            content=_sse(
                {"choices": [{"delta": {"reasoning_content": "think"}}]},
                {
                    "choices": [{"delta": {"content": "answer"}, "finish_reason": "length"}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 8, "total_tokens": 13},
                },
            ),
        )

    client = _client(handler)
    response = asyncio.run(client.chat_completion("qwen4", "hello", max_output_tokens=8))
    assert response["choices"][0]["message"]["content"] == "answer"
    assert len(calls) == 1


def test_no_handoff_when_budget_not_spent():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(
            200,
            content=_sse(
                {"choices": [{"delta": {"reasoning_content": "think"}}]},
                {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            ),
        )

    client = _client(handler)
    asyncio.run(client.chat_completion("qwen4", "hello", max_output_tokens=64))
    assert len(calls) == 1


def test_thinking_channel_is_carried():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": "4", "reasoning_content": "2 + 2 = 4"}}
                ]
            },
        )

    client = _client(handler)
    response = asyncio.run(client.chat_completion("qwen4", "2+2?"))
    assert response["thinking_text"] == "2 + 2 = 4"
