"""Every program that runs models takes the request of a sandbox test and shows
its answer while it is written. A missing option once stopped every test in
llama.cpp and Ollama, so all of them are asked here with the same request."""

from __future__ import annotations

import inspect
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from lm_optimizer.backends.llamacpp.client import LlamaCppClient
from lm_optimizer.backends.ollama.client import OllamaClient
from lm_optimizer.backends.openai_compat.client import OpenAICompatClient
from lm_optimizer.domain.models import LoadConfiguration
from lm_optimizer.services import live_output
from lm_optimizer.services.host.lm_studio import LMStudioClient
from lm_optimizer.services.host.unsloth import UnslothClient

#: What ``/api/lab/sandbox-run`` sends.
REQUEST = {
    "input_text": "Say hi",
    "images": ["data:image/png;base64,QUJD"],
    "temperature": 0.0,
    "max_output_tokens": 50,
    "reasoning": "on",
    "timeout_cap_s": 20.0,
    "retry": False,
}


@pytest.mark.parametrize(
    "client", [LMStudioClient, UnslothClient, LlamaCppClient, OllamaClient, OpenAICompatClient]
)
def test_every_program_takes_the_request_of_a_test(client):
    inspect.signature(client.chat_completion).bind(None, model="m", **REQUEST)


class _Server(BaseHTTPRequestHandler):
    seen: list[dict] = []

    def _send(self, body: bytes, kind: str = "application/json", status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        answer = {"status": "ok"} if self.path == "/health" else {"data": [{"id": "m"}]}
        self._send(json.dumps(answer).encode())

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append(body)
        if body["model"] == "broken":
            return self._send(b'{"error": "no"}', status=500)
        if self.path == "/api/generate":
            lines = [
                {"thinking": "hm"}, {"response": "Hel"}, {"response": "lo"},
                {"done": True, "eval_count": 4, "eval_duration": 2_000_000_000, "prompt_eval_count": 7},
            ]
            return self._send("\n".join(map(json.dumps, lines)).encode())
        delta = [{"reasoning_content": "hm"}, {"content": "Hel"}, {"content": "lo"}]
        lines = [{"choices": [{"delta": piece}]} for piece in delta]
        lines.append({"choices": [{"delta": {}, "finish_reason": "stop"}]})
        lines.append({
            "choices": [], "usage": {"prompt_tokens": 7, "completion_tokens": 4},
            "timings": {"predicted_per_second": 2.0},
        })
        text = "".join(f"data: {json.dumps(line)}\n\n" for line in lines) + "data: [DONE]\n\n"
        return self._send(text.encode(), "text/event-stream")

    def log_message(self, *_args) -> None:
        pass


@pytest.fixture
def address():
    _Server.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("make", [LlamaCppClient, OllamaClient])
async def test_the_answer_is_shown_while_it_is_written(address, make):
    client = make(address)
    pieces: list[tuple[str, str]] = []
    with live_output.listen(lambda text, thinking: pieces.append((text, thinking))):
        answer = await client.chat_completion(model="m", **REQUEST)
    await client.close()

    assert pieces == [("", "hm"), ("Hel", ""), ("lo", "")]
    assert answer["choices"][0]["message"]["content"] == "Hello"
    assert answer["thinking_text"] == "hm"
    stats = answer["_stats"]
    assert (stats["tokens_per_second"], stats["input_tokens"], stats["total_output_tokens"]) == (2.0, 7, 4)
    assert stats["time_to_first_token_seconds"] > 0


@pytest.mark.parametrize("make", [LlamaCppClient, OllamaClient])
async def test_a_refusal_of_the_program_is_an_error(address, make):
    client = make(address)
    with live_output.listen(lambda *_: None), pytest.raises(Exception, match="500"):
        await client.chat_completion(model="broken", **REQUEST)
    await client.close()


async def test_ollama_gets_the_bare_picture(address):
    client = OllamaClient(address)
    with live_output.listen(lambda *_: None):
        await client.chat_completion(model="m", **REQUEST)
    await client.close()
    assert _Server.seen[0]["images"] == ["QUJD"]


async def test_a_running_llama_server_is_used_and_not_started_again(address, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("a second llama-server was started")

    monkeypatch.setattr("lm_optimizer.backends.llamacpp.client.subprocess.Popen", refuse)
    client = LlamaCppClient(address)
    loaded = await client.load_model("m", LoadConfiguration(context_length=8192))
    assert loaded == {"success": True, "loaded_config": None}
    with pytest.raises(RuntimeError, match="another model"):
        await client.load_model("other", LoadConfiguration(context_length=8192))
