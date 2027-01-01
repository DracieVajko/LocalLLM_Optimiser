"""Blender and Fusion connections, against a small MCP server on this computer."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from lm_optimizer.services import blender_connect, cad_apps
from lm_optimizer.services.sandbox_lab import SANDBOX_TASKS, SandboxPolicy, cad_variant
from lm_optimizer.services.sandbox_runner import SandboxRunner, build_command_for

PART = b"solid part\nendsolid part\n"


class _Server(BaseHTTPRequestHandler):
    calls: list[dict] = []

    def do_POST(self) -> None:
        message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        method = message["method"]
        if method.startswith("notifications/"):
            self.send_response(202)
            self.end_headers()
            return
        if method != "initialize":
            assert self.headers["Mcp-Session-Id"] == "s1"
        if method == "initialize":
            result: dict = {"protocolVersion": "2025-06-18", "capabilities": {}}
        elif method == "tools/list":
            result = {"tools": [{"name": "export", "description": "Export a file", "inputSchema": {"type": "object"}}]}
        else:
            type(self).calls.append(message["params"])
            Path(message["params"]["arguments"]["path"]).write_bytes(PART)
            result = {"content": [{"type": "text", "text": "exported"}]}
        answer = {"jsonrpc": "2.0", "id": message["id"], "result": result}
        # As a stream with a progress message first, the way real servers answer.
        progress = {"jsonrpc": "2.0", "method": "notifications/progress", "params": {}}
        body = "".join(f"event: message\ndata: {json.dumps(item)}\n\n" for item in (progress, answer)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Mcp-Session-Id", "s1")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: object) -> None:
        pass


@pytest.fixture
def fusion(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("LM_CAD_FUSION_URL", f"http://127.0.0.1:{server.server_port}/mcp")
    _Server.calls = []
    yield cad_apps.CAD_APPS["fusion"]
    server.shutdown()
    server.server_close()


def test_a_connected_program_offers_its_tools(fusion):
    assert cad_apps.status(fusion)["state"] == "connected"
    task = cad_variant(SANDBOX_TASKS["fusion_mounting_plate"])
    assert "- export: Export a file" in task.prompt
    assert task.cad_engine == "fusion"
    assert "--- SKILL: fusion ---" in task.prompt


def test_an_unreleased_server_is_planned_and_has_no_test_yet():
    assert cad_apps.status(cad_apps.CAD_APPS["shapr3d"])["state"] == "planned"
    assert not [name for name in SANDBOX_TASKS if name.startswith("shapr3d")]


def test_the_program_is_part_of_the_test_not_a_choice():
    """Results from Fusion must never land under the test of another engine."""
    assert cad_variant(SANDBOX_TASKS["cad_mounting_plate"], "fusion").cad_engine == "build123d"


def test_a_closed_program_says_what_to_switch_on(monkeypatch):
    monkeypatch.setenv("LM_CAD_FUSION_URL", "http://127.0.0.1:9/mcp")
    tools, reason = cad_apps.connect(cad_apps.CAD_APPS["fusion"])
    assert tools == []
    assert "Preferences > General > API" in reason


def test_a_program_elsewhere_in_the_network_is_refused(monkeypatch):
    monkeypatch.setenv("LM_CAD_FUSION_URL", "http://example.com/mcp")
    tools, reason = cad_apps.connect(cad_apps.CAD_APPS["fusion"])
    assert tools == [] and "only be used on this computer" in reason


def test_the_model_builds_and_exports_in_the_program(fusion, tmp_path):
    task = cad_variant(SANDBOX_TASKS["fusion_mounting_plate"])
    asked: list[str] = []

    def generate(feedback: str) -> str:
        asked.append(feedback)
        if "part.stl" not in feedback:
            return '{"tool": "finish"}'
        if "exported" in feedback:
            return '{"tool": "finish"}'
        path = feedback.split("EXPORT PATH: ")[1].splitlines()[0]
        return json.dumps({"tool": "export", "arguments": {"path": path}})

    runner = SandboxRunner(
        task=task, policy=SandboxPolicy(workdir=tmp_path), workdir=tmp_path, command=build_command_for(task)
    )
    result = runner.run(generate)
    assert _Server.calls and _Server.calls[0]["name"] == "export"
    assert (tmp_path / "part.stl").read_bytes() == PART
    # An early "finish" without a file was refused, and the empty mesh did not pass.
    assert "There is no file" in asked[1]
    assert result.status != "not_measured"
    assert not result.final_success


def _bridge(connected: bool):
    return lambda: SimpleNamespace(status=lambda: {"connected": connected, "addon": {"blender_version": "5.0"}})


def test_an_open_blender_without_the_bridge_is_never_closed(monkeypatch):
    monkeypatch.setattr(blender_connect, "BlenderBridge", _bridge(False))
    monkeypatch.setattr(blender_connect, "find_blender", lambda: "blender")
    monkeypatch.setattr(blender_connect, "_running", lambda: True)
    monkeypatch.setattr(blender_connect.subprocess, "Popen", lambda *a, **k: pytest.fail("started twice"))
    assert blender_connect.connect()["state"] == "restart"


def test_a_connected_blender_is_reused(monkeypatch):
    monkeypatch.setattr(blender_connect, "BlenderBridge", _bridge(True))
    assert blender_connect.connect()["state"] == "connected"


def test_a_failed_start_is_told_and_can_be_repeated(monkeypatch):
    monkeypatch.setattr(blender_connect, "BlenderBridge", _bridge(False))
    monkeypatch.setattr(blender_connect, "find_blender", lambda: "blender")
    monkeypatch.setattr(blender_connect, "_running", lambda: False)
    monkeypatch.setattr(blender_connect, "_install_addon", lambda: "")
    monkeypatch.setattr(blender_connect, "WAIT_S", 0)
    started = []
    monkeypatch.setattr(blender_connect.subprocess, "Popen", lambda command, **_: started.append(command))
    blender_connect._start()
    assert blender_connect.status()["state"] == "failed"
    assert started[0][0] == "blender"
    blender_connect._job.clear()
