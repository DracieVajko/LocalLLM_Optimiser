"""Tests for the Blender MCP client and the MCP execution loop."""

from __future__ import annotations

import ast
import asyncio
import json
import re
import socket
import threading
from pathlib import Path

import pytest

from lm_optimizer.services.blender_mcp_agent import (
    mass_deletion_reason,
    parse_action,
    run_mcp_session,
)
from lm_optimizer.services.blender_mcp_client import (
    BlenderMCPClient,
    MCPProbe,
    MCPReply,
)


class _FakeServer:
    """One-shot TCP server that replies with a fixed JSON object."""

    def __init__(self, reply: dict) -> None:
        self.reply = reply
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self.received: list[dict] = []
        self.thread = threading.Thread(target=self._serve, daemon=True)

    def _serve(self) -> None:
        try:
            conn, _ = self.sock.accept()
        except OSError:
            return
        with conn:
            raw = conn.recv(65536)
            try:
                self.received.append(json.loads(raw.decode("utf-8")))
            except json.JSONDecodeError:
                self.received.append({})
            conn.sendall(json.dumps(self.reply).encode("utf-8"))

    def __enter__(self) -> _FakeServer:
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.sock.close()
        self.thread.join(timeout=5)


def test_client_round_trip_and_probe():
    reply = {
        "status": "success",
        "result": {
            "name": "Scene",
            "objects": [{"name": "Cube", "type": "MESH"}],
        },
    }
    with _FakeServer(reply) as server:
        client = BlenderMCPClient(port=server.port)
        probe = client.probe()
    assert probe.ok is True
    assert probe.status == "connected"
    assert "1 object" in probe.detail
    assert server.received[0]["type"] == "get_scene_info"


def test_client_probe_reports_backend_unavailable_when_nothing_is_listening():
    # Bind then close to get a port that is almost certainly closed.
    probe_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe_sock.bind(("127.0.0.1", 0))
    port = probe_sock.getsockname()[1]
    probe_sock.close()

    client = BlenderMCPClient(port=port)
    probe = client.probe(timeout=1.0)
    assert probe.ok is False
    assert probe.status == "BACKEND_UNAVAILABLE"
    assert "not reachable" in probe.detail


def test_parse_action_accepts_json_code_and_fences():
    assert parse_action('{"tool": "get_scene_info"}') == {
        "tool": "get_scene_info"
    }
    code_action = parse_action(
        '{"tool": "execute_code", "code": "import bpy\\nprint(1)"}'
    )
    assert code_action["tool"] == "execute_code"
    assert "import bpy" in code_action["code"]
    fenced = parse_action(
        'Here you go:\n```python\nimport bpy\nbpy.ops.mesh.primitive_cube_add()\n```'
    )
    assert fenced["tool"] == "execute_code"
    assert "primitive_cube_add" in fenced["code"]
    # Raw newlines inside the JSON string are invalid JSON but recoverable.
    broken = '{"tool": "execute_code", "code": "import bpy\nprint(2)"}'
    assert "import bpy" in parse_action(broken)["code"]
    assert parse_action('{"tool": "finish", "summary": "done"}')["tool"] == "finish"


class _FakeMCPClient:
    def __init__(
        self,
        *,
        connected: bool,
        workdir: Path | None = None,
        scene: dict | None = None,
        scene_sequence: list[dict] | None = None,
        code_error: str = "",
    ) -> None:
        self.connected = connected
        self.workdir = workdir
        self.scene_sequence = list(scene_sequence or [])
        #: When set, every model code block fails with this error.
        self.code_error = code_error
        self.scene = scene if scene is not None else {
            "objects": {"MESH": 3, "CAMERA": 1, "LIGHT": 1},
            "meshes": 3,
            "empty_meshes": 0,
            "cameras": 1,
            "lights": 1,
            "bbox_size": [20.0, 20.0, 10.0],
            "camera_visible": 3,
            "empty_collections": [],
            "materials": 2,
        }
        self.calls: list[tuple[str, str]] = []

    def probe(self, *, timeout: float = 8.0) -> MCPProbe:
        if not self.connected:
            return MCPProbe(
                ok=False,
                status="BACKEND_UNAVAILABLE",
                detail="bridge missing",
            )
        return MCPProbe(ok=True, status="connected", detail="ok", scene={"objects": []})

    def get_scene_info(self, *, timeout: float = 15.0) -> MCPReply:
        self.calls.append(("get_scene_info", ""))
        return MCPReply(ok=True, status="success", result={"objects": []})

    def execute_code(self, code: str, *, timeout: float = 120.0) -> MCPReply:
        self.calls.append(("execute_code", code))
        if "SCENE_JSON" in code:
            scene = (
                self.scene_sequence.pop(0) if self.scene_sequence else self.scene
            )
            return MCPReply(
                ok=True,
                status="success",
                result={
                    "executed": True,
                    "result": f"SCENE_JSON{json.dumps(scene)}\n",
                },
            )
        if self.workdir is not None and "MCP_SAVED" in code:
            scene = re.search(r"target = '(.+?)'", code)
            preview = re.search(r"scene\.render\.filepath = '(.+?)'", code)
            if scene:
                Path(scene.group(1)).write_bytes(b"BLENDER-fake")
            if preview:
                Path(preview.group(1)).write_bytes(b"\x89PNG\r\n\x1a\nfake")
            return MCPReply(
                ok=True,
                status="success",
                result={"executed": True, "result": "MCP_SAVED\nMCP_RENDERED\n"},
            )
        if self.code_error and "MCP_BACKUP" not in code:
            return MCPReply(ok=False, status="error", error=self.code_error)
        return MCPReply(
            ok=True,
            status="success",
            result={"executed": True, "result": ""},
        )


def test_mcp_session_runs_model_tool_calls_and_finalizes(tmp_path: Path):
    client = _FakeMCPClient(connected=True, workdir=tmp_path)
    replies = [
        '{"tool": "get_scene_info"}',
        '{"tool": "execute_code", "code": "import bpy\\nbpy.ops.mesh.primitive_cube_add()"}',
        '{"tool": "finish", "summary": "cube added"}',
    ]
    seen_feedback: list[str] = []

    def generate(feedback: str) -> str:
        seen_feedback.append(feedback)
        return replies.pop(0) if replies else '{"tool": "finish"}'

    result = asyncio.run(
        run_mcp_session(
            generate=generate,
            workdir=tmp_path,
            max_turns=6,
            timeout_s=60,
            client=client,
        )
    )

    assert result.connected is True
    assert result.connection_status == "connected"
    assert result.turns == 3
    assert result.tool_call_count == 2  # harness snapshot is excluded
    assert result.tool_call_errors == 0
    assert result.save_ok is True
    assert result.render_ok is True
    assert (tmp_path / "scene.blend").read_bytes().startswith(b"BLENDER")
    # The second turn must have received the first tool result as feedback.
    assert "TOOL RESULT" in seen_feedback[1]
    assert any("MCP_SAVED" in call[1] for call in client.calls)
    # Harness setup points the live session at the run directory first.
    first_tool, first_code = client.calls[0]
    assert first_tool == "execute_code"
    chdir_target = re.search(r"os\.chdir\((.+?)\)\n", first_code)
    assert chdir_target
    assert Path(ast.literal_eval(chdir_target.group(1))).resolve() == tmp_path.resolve()
    # Snapshot and render use absolute paths: the session's own cwd is
    # Blender's installation directory, where ``results`` is not writable.
    finalize = next(code for _tool, code in client.calls if "MCP_SAVED" in code)
    save_target = re.search(r"target = (.+?)\n", finalize)
    assert save_target
    assert Path(ast.literal_eval(save_target.group(1))).parent.resolve() == tmp_path.resolve()
    assert Path(ast.literal_eval(save_target.group(1))).is_absolute()
    assert "os.makedirs(os.path.dirname(target), exist_ok=True)" in finalize


def test_mcp_session_never_calls_the_model_when_backend_is_unavailable(tmp_path: Path):
    def generate(feedback: str) -> str:  # pragma: no cover - must not run
        raise AssertionError("the model must not be called without a bridge")

    result = asyncio.run(
        run_mcp_session(
            generate=generate,
            workdir=tmp_path,
            max_turns=3,
            timeout_s=10,
            client=_FakeMCPClient(connected=False),
        )
    )
    assert result.connected is False
    assert result.connection_status == "BACKEND_UNAVAILABLE"
    assert "bridge missing" in result.error
    assert result.tool_call_count == 0


def test_repeated_code_block_is_not_executed_twice(tmp_path: Path):
    """A model stuck in a loop must be told, not given more turns to repeat."""
    client = _FakeMCPClient(connected=True, workdir=tmp_path)
    block = '{"tool": "execute_code", "code": "import bpy\\nprint(1)"}'
    replies = [block, block, '{"tool": "finish"}']
    seen: list[str] = []

    def generate(feedback: str) -> str:
        seen.append(feedback)
        return replies.pop(0) if replies else '{"tool": "finish"}'

    asyncio.run(
        run_mcp_session(
            generate=generate,
            workdir=tmp_path,
            max_turns=6,
            timeout_s=30,
            client=client,
        )
    )

    executed = [code for tool, code in client.calls if tool == "execute_code" and "print(1)" in code]
    assert len(executed) == 1
    assert any("already ran this exact code block" in text for text in seen)


def test_mcp_session_counts_invalid_replies_as_errors(tmp_path: Path):
    client = _FakeMCPClient(connected=True, workdir=tmp_path)
    replies = [
        "I will build a city now.",
        '{"tool": "execute_code", "code": "import bpy"}',
        '{"tool": "finish"}',
    ]

    def generate(feedback: str) -> str:
        return replies.pop(0) if replies else '{"tool": "finish"}'

    result = asyncio.run(
        run_mcp_session(
            generate=generate,
            workdir=tmp_path,
            max_turns=5,
            timeout_s=60,
            client=client,
        )
    )
    assert result.tool_call_errors == 1
    assert result.tool_call_count == 1


def test_finish_is_refused_while_the_scene_is_empty(tmp_path: Path):
    """A model that believes it is done on an empty scene gets reminders."""
    client = _FakeMCPClient(
        connected=True,
        workdir=tmp_path,
        scene={
            "objects": {"MESH": 1},
            "meshes": 1,
            "cameras": 0,
            "lights": 0,
            "empty_collections": ["Buildings"],
            "materials": 1,
        },
    )
    seen: list[str] = []

    def generate(feedback: str) -> str:
        seen.append(feedback)
        return '{"tool": "finish"}'

    result = asyncio.run(
        run_mcp_session(
            generate=generate,
            workdir=tmp_path,
            max_turns=10,
            timeout_s=60,
            client=client,
        )
    )
    refusals = [text for text in seen if "Finish refused" in text]
    assert len(refusals) == 2  # two reminders, then the session ends honestly
    assert "no camera" in refusals[0] and "no light" in refusals[0]
    assert result.turns == 3


def test_finish_is_refused_when_the_camera_sees_nothing(tmp_path: Path):
    """Geometry that no camera frames is not a finished deliverable."""
    client = _FakeMCPClient(
        connected=True,
        workdir=tmp_path,
        scene={
            "objects": {"MESH": 4, "CAMERA": 1, "LIGHT": 1},
            "meshes": 4,
            "cameras": 1,
            "lights": 1,
            "camera_visible": 0,
            "empty_collections": [],
            "materials": 2,
        },
    )
    seen: list[str] = []

    def generate(feedback: str) -> str:
        seen.append(feedback)
        return '{"tool": "finish"}'

    asyncio.run(
        run_mcp_session(
            generate=generate,
            workdir=tmp_path,
            max_turns=10,
            timeout_s=60,
            client=client,
        )
    )
    refusals = [text for text in seen if "Finish refused" in text]
    assert refusals
    assert "the camera sees none of the meshes" in refusals[0]


@pytest.mark.parametrize(
    "text",
    [
        '{"tool": "scene_info"}',
        '{"tool": "execute_blender_code", "code": "import bpy"}',
        "done",
    ],
)
def test_parse_action_aliases(text: str):
    action = parse_action(text)
    assert action is not None
    assert action["tool"]


def test_main_guarded_code_is_run_as_a_program():
    """execute_code is not __main__; a main guard would silently do nothing."""
    from lm_optimizer.services.blender_mcp_agent import _as_main_program

    guarded = (
        "import bpy\n"
        "def build():\n"
        "    bpy.ops.mesh.primitive_cube_add()\n"
        "if __name__ == '__main__':\n"
        "    build()\n"
    )

    wrapped = _as_main_program(guarded)

    assert wrapped.startswith("exec(compile(")
    assert "{'__name__': '__main__'}" in wrapped
    # The original source is untouched inside the wrapper.
    assert "def build():" in wrapped


def test_plain_code_is_sent_unchanged():
    from lm_optimizer.services.blender_mcp_agent import _as_main_program

    plain = "import bpy\nbpy.ops.mesh.primitive_cube_add()"
    assert _as_main_program(plain) == plain


def test_repeated_identical_error_escalates(tmp_path: Path):
    """A model stuck on one wrong API call is told to change approach."""
    client = _FakeMCPClient(
        connected=True, workdir=tmp_path, code_error="'Mesh' object has no attribute 'scale'"
    )
    replies = [
        '{"tool": "execute_code", "code": "import bpy\\nstep_one()"}',
        '{"tool": "execute_code", "code": "import bpy\\nstep_two()"}',
        '{"tool": "execute_code", "code": "import bpy\\nstep_three()"}',
        '{"tool": "finish"}',
    ]
    seen: list[str] = []

    def generate(feedback: str) -> str:
        seen.append(feedback)
        return replies.pop(0) if replies else '{"tool": "finish"}'

    asyncio.run(
        run_mcp_session(
            generate=generate,
            workdir=tmp_path,
            max_turns=8,
            timeout_s=30,
            client=client,
        )
    )

    escalations = [text for text in seen if "same error 3 times in a row" in text]
    assert escalations, "no escalation after three identical errors"
    # The first two failures are reported normally, without the escalation.
    assert "same error" not in seen[2]


def test_mass_deletion_reason_flags_scene_wipes_but_not_single_objects():
    assert mass_deletion_reason(
        "for obj in list(bpy.data.objects):\n    bpy.data.objects.remove(obj)"
    )
    assert mass_deletion_reason(
        "bpy.ops.object.select_all(action='SELECT')\nbpy.ops.object.delete()"
    )
    assert mass_deletion_reason("bpy.ops.wm.read_factory_settings(use_empty=True)")
    assert mass_deletion_reason("bpy.data.batch_remove([obj])")
    assert mass_deletion_reason(
        "for o in bpy.context.selected_objects:\n"
        "    bpy.data.objects.remove(o)"
    )
    # A failed element can be replaced by name.
    assert (
        mass_deletion_reason(
            "obj = bpy.data.objects.get('Camera')\n"
            "if obj:\n    bpy.data.objects.remove(obj)"
        )
        == ""
    )
    assert mass_deletion_reason("bpy.ops.mesh.primitive_cube_add()") == ""


def test_scene_wide_deletion_is_blocked_after_geometry_exists(tmp_path: Path):
    """The model must not throw away a scene it already built.

    Reproduces the Qwen4 windmill run: a finished windmill was deleted by the
    model's own reset block at turn 16 and only the ground was rebuilt.
    """
    scene = lambda meshes: {
        "objects": {"MESH": meshes, "CAMERA": 1, "LIGHT": 1},
        "meshes": meshes,
        "cameras": 1,
        "lights": 1,
        "camera_visible": meshes,
        "empty_collections": [],
        "materials": 3,
    }
    client = _FakeMCPClient(
        connected=True,
        workdir=tmp_path,
        scene_sequence=[scene(6), scene(6)],
    )
    wipe = (
        "import bpy\n"
        "for obj in list(bpy.data.objects):\n"
        "    bpy.data.objects.remove(obj)\n"
        "for mesh in list(bpy.data.meshes):\n"
        "    bpy.data.meshes.remove(mesh)"
    )
    replies = [
        '{"tool": "execute_code", "code": "import bpy\\nbuild_windmill()"}',
        json.dumps({"tool": "execute_code", "code": wipe}),
        '{"tool": "finish"}',
    ]
    seen: list[str] = []

    def generate(feedback: str) -> str:
        seen.append(feedback)
        return replies.pop(0) if replies else '{"tool": "finish"}'

    result = asyncio.run(
        run_mcp_session(
            generate=generate,
            workdir=tmp_path,
            max_turns=6,
            timeout_s=30,
            client=client,
        )
    )

    executed = [code for tool, code in client.calls if tool == "execute_code"]
    assert not any("bpy.data.objects.remove" in code for code in executed)
    assert any("Blocked: this block deletes every object/mesh" in text for text in seen)
    assert result.tool_call_errors >= 1
    blocked = [call for call in result.tool_calls if "blocked: scene-wide" in call.error]
    assert blocked and blocked[0].code_chars > 0


def test_mesh_drop_is_reported_to_the_model(tmp_path: Path):
    """A block that deletes earlier geometry is called out, not silently kept."""
    scene = lambda meshes: {
        "objects": {"MESH": meshes, "CAMERA": 1, "LIGHT": 1},
        "meshes": meshes,
        "cameras": 1,
        "lights": 1,
        "camera_visible": meshes,
        "empty_collections": [],
        "materials": 2,
    }
    client = _FakeMCPClient(
        connected=True,
        workdir=tmp_path,
        scene_sequence=[scene(5), scene(2)],
    )
    replies = [
        '{"tool": "execute_code", "code": "import bpy\\nmake_five()"}',
        '{"tool": "execute_code", "code": "import bpy\\nkeep_only_two()"}',
        '{"tool": "finish"}',
    ]
    seen: list[str] = []

    def generate(feedback: str) -> str:
        seen.append(feedback)
        return replies.pop(0) if replies else '{"tool": "finish"}'

    asyncio.run(
        run_mcp_session(
            generate=generate,
            workdir=tmp_path,
            max_turns=6,
            timeout_s=30,
            client=client,
        )
    )

    assert any("mesh count dropped from 5 to 2" in text for text in seen)

def test_viewport_screenshot_round_trip():
    reply = {"status": "success", "result": {"image": "iVBORw0KGgo="}}
    with _FakeServer(reply) as server:
        client = BlenderMCPClient(port=server.port)
        result = client.get_viewport_screenshot(filepath="C:/run/viewport.png")
    assert result.ok is True
    assert result.result == {"image": "iVBORw0KGgo="}
    assert server.received[0]["type"] == "get_viewport_screenshot"
    assert server.received[0]["params"] == {"filepath": "C:/run/viewport.png"}


def test_next_turn_sees_the_models_own_code(tmp_path: Path):
    """Without an echo the model cannot remember what it already ran."""
    client = _FakeMCPClient(connected=True, workdir=tmp_path)
    replies = [
        '{"tool": "execute_code", "code": "import bpy\\nmake_tower()"}',
        '{"tool": "execute_code", "code": "import bpy\\nmake_blades()"}',
        '{"tool": "finish"}',
    ]
    seen: list[str] = []

    def generate(feedback: str) -> str:
        seen.append(feedback)
        return replies.pop(0) if replies else '{"tool": "finish"}'

    asyncio.run(
        run_mcp_session(
            generate=generate,
            workdir=tmp_path,
            max_turns=6,
            timeout_s=30,
            client=client,
        )
    )

    assert "make_tower()" in seen[1]
    assert "make_blades()" in seen[2]


def test_a_scene_that_cannot_be_saved_is_never_cleared(tmp_path: Path):
    client = _FakeMCPClient(connected=True, workdir=tmp_path)
    ran: list[str] = []
    run_code = client.execute_code

    def execute_code(code: str, **options):
        ran.append(code)
        reply = run_code(code, **options)
        if "MCP_BACKUP" in code:
            reply.ok = False
        return reply

    client.execute_code = execute_code
    result = asyncio.run(
        run_mcp_session(generate=lambda _: "{}", workdir=tmp_path, max_turns=2, timeout_s=30, client=client)
    )
    assert result.connected is False
    assert result.connection_status == "SCENE_NOT_SAVED"
    assert "MCP_BACKUP" in ran[-1]


def test_the_status_check_uses_the_chosen_port(monkeypatch):
    from lm_optimizer.services import blender_mcp

    asked = []

    class Socket:
        def __init__(self, *_args):
            pass

        def settimeout(self, _seconds):
            pass

        def connect(self, address):
            asked.append(address)
            raise ConnectionRefusedError

        def close(self):
            pass

    monkeypatch.setenv("BLENDER_MCP_PORT", "9877")
    monkeypatch.setattr(blender_mcp.socket, "socket", Socket)
    blender_mcp._send({"type": "get_scene_info"})
    assert asked == [("127.0.0.1", 9877)]
