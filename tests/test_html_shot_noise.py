"""A page that never stops reporting errors must not hold up the tests."""
import asyncio
import base64
import json
import time

import pytest

from lm_optimizer.services import html_shot


class NoisyPage:
    """DevTools of a page that throws in every frame, faster than it is read."""

    def __init__(self) -> None:
        self.answers: list[str] = []

    async def __aenter__(self) -> "NoisyPage":
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def send(self, text: str) -> None:
        message = json.loads(text)
        data = base64.b64encode(b"png").decode()
        self.answers.append(json.dumps({"id": message["id"], "result": {"data": data}}))

    async def recv(self) -> str:
        await asyncio.sleep(0.005)
        if self.answers:
            return self.answers.pop(0)
        details = {"text": "Uncaught", "exception": {"description": "ReferenceError: yaw"}}
        return json.dumps({"method": "Runtime.exceptionThrown", "params": {"exceptionDetails": details}})


def test_errors_in_every_frame_do_not_block(monkeypatch, tmp_path):
    client = pytest.importorskip("websockets.asyncio.client")
    monkeypatch.setattr(client, "connect", lambda *_a, **_k: NoisyPage())

    class Targets:
        @staticmethod
        def json() -> list[dict]:
            return [{"type": "page", "webSocketDebuggerUrl": "ws://test"}]

    monkeypatch.setattr(html_shot.httpx, "get", lambda *_a, **_k: Targets())
    out = tmp_path / "game.png"
    started = time.monotonic()
    shoot = html_shot._shoot(1, "file:///game.html", out, width=10, height=10, wait_s=0, full_page=False)
    asyncio.run(asyncio.wait_for(shoot, timeout=10))
    assert time.monotonic() - started < 5
    assert out.read_bytes() == b"png"
    assert "ReferenceError: yaw" in (tmp_path / "game.png.console.txt").read_text(encoding="utf-8")
