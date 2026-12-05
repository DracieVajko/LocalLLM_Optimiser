"""Sandbox chat must cap generation time and not retry a timed-out POST."""

from lm_optimizer.services.host.lm_studio import LMStudioClient


class _Response:
    def json(self):
        return {
            "output": [{"type": "message", "content": "ok"}],
            "stats": {"input_tokens": 1, "total_output_tokens": 1},
        }


async def test_chat_timeout_cap_and_no_retry(monkeypatch):
    client = LMStudioClient(base_url="http://fake")
    captured = []

    async def fake_request(method, path, *, json_data=None, params=None,
                           timeout_s=None, attempts=None):
        captured.append((timeout_s, attempts))
        return _Response()

    monkeypatch.setattr(client, "_request_with_retry", fake_request)

    await client.chat_completion(
        "model", "hello", max_output_tokens=100, timeout_cap_s=42.0, retry=False
    )

    assert captured == [(42.0, 1)]
