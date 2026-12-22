"""Tests for the mcp-for-blender stdio bridge and the extended agent tools."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from lm_optimizer.services.blender_mcp_client import MCPProbe, MCPReply

_FAKE_SERVER = r'''
import base64, json, sys

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        msg = json.loads(line)
    except json.JSONDecodeError:
        continue
    if "id" not in msg:
        continue
    method = msg.get("method")
    req_id = msg.get("id")
    if method == "initialize":
        result = {
            "protocolVersion": "2025-03-26",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "fake-mcp-blender", "version": "0.1"},
        }
    elif method == "tools/list":
        result = {
            "tools": [
                {"name": "get_addon_status", "description": "", "inputSchema": {"type": "object"}},
                {"name": "get_scene_info", "description": "", "inputSchema": {"type": "object"}},
                {"name": "execute_blender_code", "description": "", "inputSchema": {"type": "object"}},
                {"name": "echo", "description": "", "inputSchema": {"type": "object"}},
                {"name": "fail", "description": "", "inputSchema": {"type": "object"}},
            ]
        }
    elif method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name")
        args = params.get("arguments") or {}
        if name == "get_addon_status":
            text = json.dumps(
                {"up_to_date": True, "blender_version": "5.3.1", "capabilities": ["execute_code"]}
            )
            result = {"content": [{"type": "text", "text": text}], "isError": False}
        elif name == "get_scene_info":
            result = {"content": [{"type": "text", "text": "Scene: 2 objects"}], "isError": False}
        elif name == "execute_blender_code":
            result = {
                "content": [{"type": "text", "text": "ran: " + str(args.get("code", ""))}],
                "isError": False,
            }
        elif name == "echo":
            png = base64.b64encode(b"fakepng").decode("ascii")
            result = {
                "content": [
                    {"type": "text", "text": "echo " + str(args.get("value", ""))},
                    {"type": "image", "data": png, "mimeType": "image/png"},
                ],
                "isError": False,
            }
        elif name == "fail":
            result = {"content": [{"type": "text", "text": "boom"}], "isError": True}
        else:
            print(json.dumps({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "no tool"}}), flush=True)
            continue
    else:
        print(json.dumps({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "no method"}}), flush=True)
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": result}), flush=True)
'''


def _fake_server(tmp_path: Path) -> list[str]:
    script = tmp_path / "fake_mcp_server.py"
    script.write_text(_FAKE_SERVER, encoding="utf-8")
    return [str(script)]


def test_stdio_bridge_lists_tools_calls_tools_and_saves_images(tmp_path: Path):
    from lm_optimizer.services.blender_mcp_stdio import BlenderMcpStdioClient

    client = BlenderMcpStdioClient(
        executable_path=sys.executable,
        command_args=_fake_server(tmp_path),
        image_dir=tmp_path / "images",
        timeout_s=20,
    )
    try:
        tools = client.list_tools()
        names = {tool["name"] for tool in tools}
        assert {"get_addon_status", "get_scene_info", "execute_blender_code", "echo"} <= names

        reply = client.call_tool("echo", {"value": "hi"})
        assert reply.ok is True
        assert reply.status == "success"
        assert "echo hi" in reply.result["text"]
        assert reply.result["images"] == 1
        saved = reply.result["image_files"]
        assert len(saved) == 1
        assert Path(saved[0]).read_bytes() == b"fakepng"

        failed = client.call_tool("fail", {})
        assert failed.ok is False
        assert failed.status == "tool_error"
        assert "boom" in failed.error

        code_reply = client.execute_code("import bpy\nprint(1)")
        assert code_reply.ok is True
        assert code_reply.result["result"].startswith("ran: import bpy")

        probe = client.probe()
        assert probe.ok is True
        assert probe.status == "connected"
        assert "Blender 5.3.1" in probe.detail
    finally:
        client.close()


def test_stdio_probe_reports_unavailable_when_executable_missing(monkeypatch):
    from lm_optimizer.services import blender_mcp_stdio

    monkeypatch.setattr(blender_mcp_stdio, "find_mcp_blender_executable", lambda explicit="": None)
    client = blender_mcp_stdio.BlenderMcpStdioClient()
    probe = client.probe(timeout=2)
    assert probe.ok is False
    assert probe.status == "BACKEND_UNAVAILABLE"
    assert "mcp-for-blender executable not found" in probe.detail


def test_stdio_find_executable_respects_explicit_path(tmp_path: Path, monkeypatch):
    from lm_optimizer.services import blender_mcp_stdio

    fake = tmp_path / "mcp-for-blender"
    fake.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.delenv("BLENDER_MCP_EXE", raising=False)
    monkeypatch.delenv("MCP_FOR_BLENDER_EXE", raising=False)
    assert blender_mcp_stdio.find_mcp_blender_executable(str(fake)) == str(fake)


class _ToolBridgeClient:
    """Fake bridge exposing both classic methods and the generic tool call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def probe(self, *, timeout: float = 8.0) -> MCPProbe:
        return MCPProbe(ok=True, status="connected", detail="fake", scene={})

    def call_tool(self, name: str, args: dict, *, timeout: float = 60.0) -> MCPReply:
        self.calls.append((name, dict(args)))
        if name == "look":
            return MCPReply(
                ok=True,
                status="success",
                result={"text": "rendered view", "images": 1, "image_files": ["/tmp/view.png"]},
                result_chars=12,
            )
        if name == "get_addon_status":
            return MCPReply(ok=True, status="success", result={"text": "addon ok"}, result_chars=8)
        return MCPReply(ok=True, status="success", result={"result": "ok"}, result_chars=2)

    def get_scene_info(self, *, timeout: float = 15.0) -> MCPReply:
        return MCPReply(ok=True, status="success", result={"objects": []})

    def execute_code(self, code: str, *, timeout: float = 120.0) -> MCPReply:
        if "SCENE_JSON" in code:
            scene = {
                "objects": {"MESH": 2, "CAMERA": 1, "LIGHT": 1},
                "meshes": 2,
                "empty_meshes": 0,
                "cameras": 1,
                "lights": 1,
                "bbox_size": [4.0, 4.0, 2.0],
                "camera_visible": 2,
                "empty_collections": [],
                "materials": 1,
            }
            return MCPReply(
                ok=True,
                status="success",
                result={"result": f"SCENE_JSON{__import__('json').dumps(scene)}\n"},
            )
        return MCPReply(ok=True, status="success", result={"result": ""})


def test_agent_exposes_look_and_skill_tools(tmp_path: Path):
    from lm_optimizer.services.blender_mcp_agent import run_mcp_session

    client = _ToolBridgeClient()
    replies = [
        '{"tool": "get_addon_status"}',
        '{"tool": "list_skills"}',
        '{"tool": "read_skill", "name": "blender/blender-core"}',
        '{"tool": "look", "shading": "solid", "max_size": 512}',
        '{"tool": "execute_code", "code": "import bpy"}',
        '{"tool": "finish", "summary": "done"}',
    ]
    seen: list[str] = []

    def generate(feedback: str) -> str:
        seen.append(feedback)
        return replies.pop(0) if replies else '{"tool": "finish"}'

    result = asyncio.run(
        run_mcp_session(generate=generate, workdir=tmp_path, max_turns=10, timeout_s=60, client=client)
    )
    tools = [call.tool for call in result.tool_calls if not call.harness]
    assert "get_addon_status" in tools
    assert "list_skills" in tools
    assert "read_skill" in tools
    assert "look" in tools
    look_calls = [args for name, args in client.calls if name == "look"]
    assert look_calls and look_calls[0]["shading"] == "solid"
    assert "blender/blender-core" in seen[2]
    assert "IMAGE returned: 1 image(s)" in seen[4]


def test_agent_refuses_network_tools_in_offline_task(tmp_path: Path):
    from lm_optimizer.services.blender_mcp_agent import run_mcp_session

    client = _ToolBridgeClient()
    replies = [
        '{"tool": "search_assets", "source": "polyhaven", "query": "chair"}',
        '{"tool": "execute_code", "code": "import bpy"}',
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
            max_turns=10,
            timeout_s=60,
            client=client,
        )
    )
    assert not any(name == "search_assets" for name, _ in client.calls)
    assert any("network access" in text for text in seen)
    assert result.tool_call_errors == 1


def test_agent_allows_network_tools_when_enabled(tmp_path: Path):
    from lm_optimizer.services.blender_mcp_agent import run_mcp_session

    client = _ToolBridgeClient()
    replies = [
        '{"tool": "search_assets", "source": "polyhaven", "query": "chair"}',
        '{"tool": "execute_code", "code": "import bpy"}',
        '{"tool": "finish"}',
    ]

    def generate(feedback: str) -> str:
        return replies.pop(0) if replies else '{"tool": "finish"}'

    asyncio.run(
        run_mcp_session(
            generate=generate,
            workdir=tmp_path,
            max_turns=10,
            timeout_s=60,
            client=client,
            allow_network_tools=True,
        )
    )
    assert ("search_assets", {"source": "polyhaven", "query": "chair"}) in client.calls


def test_direct_socket_client_unsupported_tools_explain_the_bridge():
    from lm_optimizer.services.blender_mcp_client import BlenderMCPClient

    client = BlenderMCPClient(port=1)
    reply = client.call_tool("search_assets", {"source": "polyhaven"})
    assert reply.ok is False
    assert reply.status == "unsupported"
    assert "stdio bridge" in reply.error
