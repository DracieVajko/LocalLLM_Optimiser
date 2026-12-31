"""Parity tests for the working LensWright CAD/Blender integration.

Covers the Blender bridge transport (against a fake add-on socket), the CAD
script extraction/runner contract, the bridge API routes and the Blender
locator used by .blend inspection.
"""
from __future__ import annotations

import json
import socket
import threading

import pytest


class FakeBlender:
    """Minimal stand-in for the MCP-for-Blender add-on (one JSON per socket)."""

    def __init__(self, handler):
        self.handler = handler
        self.commands = []
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self.sock.close()
        self.thread.join(timeout=3)

    def _serve(self):
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                data = b""
                while True:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                    try:
                        command = json.loads(data.decode("utf-8"))
                        break
                    except json.JSONDecodeError:
                        continue
                if not data:
                    continue
                self.commands.append(command)
                reply = self.handler(command)
                if reply is not None:
                    conn.sendall(json.dumps(reply).encode("utf-8"))


def _ok(result):
    return {"status": "success", "result": result}


def test_blender_bridge_status_and_commands():
    from lm_optimizer.services import blender_bridge as bb

    def handler(cmd):
        if cmd["type"] == "ping":
            return _ok({"pong": True})
        if cmd["type"] == "get_addon_info":
            return _ok({"blender_version": "5.3.1", "protocol_version": 19})
        if cmd["type"] == "execute_code":
            return _ok({"executed": True, "result": cmd["params"]["code"]})
        return _ok({})

    with FakeBlender(handler) as fake:
        bridge = bb.BlenderBridge(port=fake.port)
        status = bridge.status()
        result = bridge.execute_code("print(1)")
    assert status["connected"] is True
    assert status["addon"]["protocol_version"] == 19
    assert result["executed"] is True
    assert fake.commands[-1]["type"] == "execute_code"


def test_blender_bridge_is_honest_when_blender_is_offline():
    from lm_optimizer.services import blender_bridge as bb

    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    status = bb.BlenderBridge(port=port, timeout=0.4).status()
    assert status["connected"] is False
    assert "cannot reach Blender" in status["reason"]


def test_blender_bridge_validates_paths_and_overwrite(tmp_path):
    from lm_optimizer.services import blender_bridge as bb

    with FakeBlender(lambda _cmd: _ok({"executed": True, "result": "imported"})) as fake:
        bridge = bb.BlenderBridge(port=fake.port)
        with pytest.raises(ValueError, match="absolute"):
            bridge.import_file("relative.stl")
        with pytest.raises(ValueError, match="file not found"):
            bridge.import_file(str(tmp_path / "missing.stl"))
        bad = tmp_path / "model.xyz"
        bad.write_text("x")
        with pytest.raises(ValueError, match="unsupported import format"):
            bridge.import_file(str(bad))
        good = tmp_path / "model.stl"
        good.write_text("solid")
        result = bridge.import_file(str(good))
    assert result["executed"] is True
    assert "import bpy" in fake.commands[-1]["params"]["code"]

    target = tmp_path / "scene.glb"
    target.write_text("old")
    with pytest.raises(ValueError, match="refusing to overwrite"):
        bb.BlenderBridge().export_file(str(target))


def test_cad_tools_extract_code_and_runtime_error():
    from lm_optimizer.services import cad_tools

    script = "import build123d as bd\npart = bd.Box(10, 10, 10)\n"
    assert "part" in cad_tools.extract_code(f"```python\n{script}```")
    assert "part" in cad_tools.extract_code(script)
    assert cad_tools.extract_code("no code here") is None
    assert cad_tools.extract_code("```python\nprint('hi')\n```") is None
    err = cad_tools.runtime_error()
    assert err is None or "Settings > Components" in err


def test_cad_wrapper_exports_part_even_without_explicit_export(monkeypatch, tmp_path):
    from lm_optimizer.services import cad_tools

    calls = {}

    def fake_process(command, workdir, timeout, started, runner):
        calls["command"] = command
        calls["runner"] = runner
        (workdir / "part.stl").write_bytes(b"stl-fake")
        return cad_tools.CadRunResult(True, 0, "OK", "", 0.01, "", runner)

    monkeypatch.setattr(cad_tools, "_run_process", fake_process)
    monkeypatch.setattr(cad_tools, "_has_build123d", lambda: False)
    monkeypatch.setattr(cad_tools, "_uv_python", lambda: ["uv", "run", "python"])
    result = cad_tools.run_script_detailed("part = Box(1,1,1)", tmp_path / "part.stl")
    assert result.ok is True
    assert calls["runner"] == "uv"
    assert (tmp_path / "part.stl").read_bytes() == b"stl-fake"


def test_blender_and_3d_routes_answer_honestly(monkeypatch):
    from fastapi.testclient import TestClient

    from lm_optimizer.api.main import app

    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    unused = probe.getsockname()[1]
    probe.close()
    monkeypatch.setenv("BLENDER_MCP_PORT", str(unused))
    client = TestClient(app)

    status = client.get("/api/blender/status")
    assert status.status_code == 200
    assert status.json()["connected"] is False

    scene = client.get("/api/blender/scene")
    assert scene.status_code == 503
    assert "Blender" in scene.json()["error"]

    no_confirm = client.post("/api/blender/execute", json={"code": "print(1)"})
    assert no_confirm.status_code == 400

    formats = client.get("/api/3d/formats")
    assert formats.status_code == 200
    body = formats.json()
    assert "blender" in body["engines"]
    assert ".step" in body["engines"]["blender"]["formats_in"]
    assert "cad" in body["engines"]


def test_blend_inspect_uses_the_shared_blender_locator(monkeypatch):
    from lm_optimizer.services import blend_inspect

    monkeypatch.setattr(
        "lm_optimizer.services.blender_locate.find_blender",
        lambda _explicit="": r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe",
    )
    assert blend_inspect._blender_exe().endswith("blender.exe")
