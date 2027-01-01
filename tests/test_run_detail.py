"""What the window shows about a run: detail, live text, preview and addresses."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from lm_optimizer.backends.base import server_root
from lm_optimizer.scoring.version import SCORING_VERSION
from lm_optimizer.services import live_output, run_detail, run_preview
from lm_optimizer.services.host.lm_studio import LMStudioClient


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "results" / "sandbox" / "email_write" / "one"
    folder.mkdir(parents=True)
    (folder / "email.txt").write_text("Dear Alice", encoding="utf-8")
    (folder / "model_output.txt").write_text(
        "===== attempt 0 =====\nfirst\n===== attempt 1 =====\nsecond\n", encoding="utf-8"
    )
    (folder / "thinking.log").write_text("===== attempt 1 =====\nhmm\n", encoding="utf-8")
    attempts = [{"attempt": 0, "failing_checks": ["a", "b"]}, {"attempt": 1, "failing_checks": ["b"]}]
    (folder / "debug.json").write_text(json.dumps({"final": {"attempts": attempts}}), encoding="utf-8")
    return {
        "task": "email_write", "status": "measured", "workdir": "results\\sandbox\\email_write\\one",
        "scoring_version": 0, "critical_failures": ["b"], "final_success": False,
    }  # fmt: skip


def test_detail_has_reply_thinking_attempts_and_files(run) -> None:
    detail = run_detail.run_detail(run)
    assert [part["text"] for part in detail["output"]] == ["first", "second"]
    assert detail["thinking"] == [{"attempt": 1, "check": 0, "done": False, "text": "hmm"}]
    assert len(detail["attempts"]) == 2
    assert "email_write/one/email.txt" in [item["path"] for item in detail["files"]]


def test_passed_checks_are_listed_only_for_the_current_scoring(run) -> None:
    check = run_detail.run_detail(run)["checks"][0]
    assert (check["name"], check["passed"], check["critical"]) == ("b", False, True)
    checks = run_detail.run_detail({**run, "scoring_version": SCORING_VERSION})["checks"]
    assert any(check["passed"] for check in checks)
    assert checks[0]["name"] == "b"


@pytest.mark.parametrize("workdir", ["", "results/sandbox", "results/sandbox/../..", "C:/Windows", "/etc"])
def test_a_folder_outside_the_results_is_never_read(run, workdir) -> None:
    detail = run_detail.run_detail({**run, "workdir": workdir})
    assert not detail["files_kept"]
    assert detail["files"] == [] and detail["output"] == []


def test_preview_refuses_other_files_and_places(run) -> None:
    with pytest.raises(FileNotFoundError):
        run_preview.preview_png("../../secret.html")
    with pytest.raises(ValueError):
        run_preview.preview_png("email_write/one/email.txt")


def test_live_run_shows_the_current_attempt() -> None:
    live = live_output.LiveRun("job", "task", "model")
    live.begin_attempt(0)
    with live_output.listen(live.add):
        live_output.emit(thinking="so ")
        live_output.emit(text="Hel")
        live_output.emit(text="lo")
    live_output.emit(text="nobody listens")
    shown = live.as_dict()
    assert (shown["output"], shown["thinking"], shown["phase"]) == ("Hello", "so ", "generating")
    live.begin_attempt(1)
    assert live.as_dict()["output"] == ""


@pytest.mark.parametrize("given", ["http://h:1", "http://h:1/", "http://h:1/v1", " http://h:1/v1/ "])
def test_a_copied_address_with_v1_works(given) -> None:
    assert server_root(given) == "http://h:1"


def _client(handler) -> LMStudioClient:
    client = LMStudioClient("http://test")
    client._client = httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(handler))
    return client


RESULT = {"output": [{"type": "reasoning", "content": "why"}, {"type": "message", "content": "Hello"}],
          "stats": {"input_tokens": 3, "total_output_tokens": 2, "tokens_per_second": 50.0}}  # fmt: skip


def test_lm_studio_streams_only_when_somebody_watches() -> None:
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        if not body.get("stream"):
            return httpx.Response(200, json=RESULT)
        events = [
            {"type": "reasoning.delta", "content": "why"}, {"type": "message.delta", "content": "Hel"},
            {"type": "message.delta", "content": "lo"}, {"type": "chat.end", "result": RESULT},
        ]  # fmt: skip
        return httpx.Response(200, text="".join(f"event: x\ndata: {json.dumps(e)}\n\n" for e in events))

    seen: list[tuple[str, str]] = []

    async def both() -> tuple[dict, dict]:
        client = _client(handler)
        plain = await client.chat_completion("m", "hi")
        with live_output.listen(lambda text, thinking: seen.append((text, thinking))):
            streamed = await client.chat_completion("m", "hi")
        return plain, streamed

    plain, streamed = asyncio.run(both())
    assert ["stream" in body for body in bodies] == [False, True]
    assert seen == [("", "why"), ("Hel", ""), ("lo", "")]
    for key in ("choices", "thinking_text", "_stats"):
        assert plain[key] == streamed[key]


def test_a_server_that_does_not_stream_still_answers() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=RESULT)

    async def ask() -> dict:
        with live_output.listen(lambda *_: None):
            return await _client(handler).chat_completion("m", "hi")

    assert asyncio.run(ask())["choices"][0]["message"]["content"] == "Hello"


def test_a_cut_stream_is_an_error_not_a_short_answer() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text='data: {"type": "message.delta", "content": "Hel"}\n\n')

    async def ask() -> None:
        with live_output.listen(lambda *_: None):
            await _client(handler).chat_completion("m", "hi")

    with pytest.raises(httpx.RemoteProtocolError):
        asyncio.run(ask())
