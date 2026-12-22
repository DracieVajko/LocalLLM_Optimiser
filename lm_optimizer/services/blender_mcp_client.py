"""Observable client for the BlenderMCP add-on socket.

The BlenderMCP add-on opens a small TCP server inside the running Blender
(``127.0.0.1:9876`` by default). Commands are one JSON object per connection:

    {"type": "get_scene_info", "params": {}}
    {"type": "execute_code", "params": {"code": "import bpy\n..."}}

The reply is a single JSON object with ``status`` and ``result``. This module
is a thin, observable client: every call records its duration and error, so the
benchmark can report what the model actually did through MCP.

The older :mod:`lm_optimizer.services.blender_mcp` module keeps the one-shot
helper functions and the setup wizard; this module adds the per-call client
used by the sandbox agent loop.

Set ``BLENDER_MCP_HOST`` / ``BLENDER_MCP_PORT`` to target another install.
"""

from __future__ import annotations

import json
import os
import socket
import time
from dataclasses import dataclass, field
from typing import Any

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 9876

#: Cap on a single reply so a runaway scene info dump cannot exhaust memory.
MAX_REPLY_BYTES = 8 * 1024 * 1024


class BlenderMCPError(RuntimeError):
    """Raised when the MCP bridge cannot be reached or returns garbage."""


@dataclass
class MCPReply:
    """One MCP command and its outcome."""

    ok: bool
    status: str
    result: Any = None
    message: str = ""
    duration_s: float = 0.0
    error: str = ""
    request_chars: int = 0
    result_chars: int = 0


@dataclass
class MCPProbe:
    """Result of a read-only health check against the live session."""

    ok: bool
    status: str
    detail: str = ""
    scene: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "status": self.status,
            "detail": self.detail,
            "scene": self.scene,
        }


def _decode_reply(raw: bytes) -> dict[str, Any] | None:
    """Return the first complete JSON object in *raw*, or None."""
    text = raw.decode("utf-8", "replace").strip()
    if not text:
        return None
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        pass
    # The add-on normally sends exactly one object. Some versions append a
    # newline or extra whitespace; scan for the matching closing brace.
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_string = False
    escape = False
    for index in range(start, len(text)):
        ch = text[index]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    obj = json.loads(text[start : index + 1])
                    return obj if isinstance(obj, dict) else None
                except json.JSONDecodeError:
                    return None
    return None


class BlenderMCPClient:
    """Minimal client for the BlenderMCP add-on socket."""

    def __init__(self, host: str = "", port: int | None = None) -> None:
        self.host = (host or os.environ.get("BLENDER_MCP_HOST") or DEFAULT_HOST).strip()
        env_port = os.environ.get("BLENDER_MCP_PORT")
        try:
            self.port = int(port or env_port or DEFAULT_PORT)
        except (TypeError, ValueError):
            self.port = DEFAULT_PORT

    @property
    def address(self) -> str:
        return f"{self.host}:{self.port}"

    def call(
        self,
        command_type: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = 30.0,
    ) -> MCPReply:
        """Send one command and wait for the JSON reply."""
        payload = json.dumps(
            {"type": command_type, "params": params or {}},
            ensure_ascii=False,
        )
        started = time.perf_counter()
        try:
            with socket.create_connection(
                (self.host, self.port), timeout=max(1.0, float(timeout))
            ) as sock:
                sock.settimeout(max(1.0, float(timeout)))
                sock.sendall(payload.encode("utf-8"))
                chunks: list[bytes] = []
                size = 0
                reply = None
                while True:
                    data = sock.recv(65536)
                    if not data:
                        break
                    chunks.append(data)
                    size += len(data)
                    if size > MAX_REPLY_BYTES:
                        return MCPReply(
                            ok=False,
                            status="reply_too_large",
                            duration_s=time.perf_counter() - started,
                            error=f"reply exceeded {MAX_REPLY_BYTES} bytes",
                            request_chars=len(payload),
                        )
                    reply = _decode_reply(b"".join(chunks))
                    if reply is not None:
                        break
        except socket.timeout:
            return MCPReply(
                ok=False,
                status="timeout",
                duration_s=time.perf_counter() - started,
                error=f"no reply within {timeout:.0f}s from {self.address}",
                request_chars=len(payload),
            )
        except OSError as exc:
            return MCPReply(
                ok=False,
                status="connection_failed",
                duration_s=time.perf_counter() - started,
                error=f"{type(exc).__name__}: {exc}",
                request_chars=len(payload),
            )

        duration = time.perf_counter() - started
        if reply is None:
            return MCPReply(
                ok=False,
                status="bad_reply",
                duration_s=duration,
                error="reply was not valid JSON",
                request_chars=len(payload),
            )
        status = str(reply.get("status") or "").lower()
        message = str(reply.get("message") or "")
        result = reply.get("result")
        ok = status in ("", "success", "ok") and not message
        if status and status not in ("success", "ok"):
            ok = False
        return MCPReply(
            ok=ok,
            status=status or ("success" if ok else "error"),
            result=result,
            message=message,
            duration_s=duration,
            error="" if ok else (message or f"status={status or 'error'}"),
            request_chars=len(payload),
            result_chars=len(json.dumps(result)) if result is not None else 0,
        )

    def get_scene_info(self, *, timeout: float = 15.0) -> MCPReply:
        return self.call("get_scene_info", {}, timeout=timeout)

    def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout: float = 60.0,
    ) -> MCPReply:
        """Adapter for the mcp-for-blender tool names used by the agent.

        The direct add-on socket only implements a subset; the full tool
        surface (assets, generators, rich ``look``) needs the stdio bridge in
        :mod:`lm_optimizer.services.blender_mcp_stdio`.
        """
        args = arguments or {}
        if name in ("execute_blender_code", "execute_code"):
            return self.execute_code(str(args.get("code") or ""), timeout=timeout)
        if name == "get_scene_info":
            return self.get_scene_info(timeout=timeout)
        if name == "get_addon_status":
            reply = self.call("get_addon_info", {}, timeout=timeout)
            if reply.ok and isinstance(reply.result, dict):
                text = json.dumps(reply.result, ensure_ascii=False)
                reply.result = {"text": text}
                reply.result_chars = len(text)
            return reply
        if name == "look":
            reply = self.get_viewport_screenshot(timeout=timeout)
            if reply.ok and isinstance(reply.result, dict):
                text = str(reply.result.get("result") or "viewport captured")
                reply.result = {"text": text[:600]}
                reply.result_chars = len(text[:600])
            return reply
        return MCPReply(
            ok=False,
            status="unsupported",
            error=(
                f"tool {name!r} is not available over the direct add-on socket; "
                "use the mcp-for-blender stdio bridge"
            ),
        )

    def execute_code(self, code: str, *, timeout: float = 120.0) -> MCPReply:
        return self.call("execute_code", {"code": code}, timeout=timeout)

    def get_viewport_screenshot(
        self, *, filepath: str = "", timeout: float = 30.0
    ) -> MCPReply:
        """Capture the Blender viewport as a PNG (base64 in the reply).

        With ``filepath`` the add-on writes the image to that path on the
        Blender machine, which is what lets the agent read it back as an
        image instead of parsing a base64 blob.
        """
        return self.call(
            "get_viewport_screenshot",
            {"filepath": filepath} if filepath else {},
            timeout=timeout,
        )

    def probe(self, *, timeout: float = 8.0) -> MCPProbe:
        """Read-only health check: can we see the live scene?"""
        reply = self.get_scene_info(timeout=timeout)
        if not reply.ok:
            detail = reply.error or reply.status
            return MCPProbe(
                ok=False,
                status="BACKEND_UNAVAILABLE",
                detail=(
                    f"Blender MCP bridge not reachable at {self.address}: "
                    f"{detail}. Start Blender, enable the BlenderMCP add-on "
                    "and connect it, then retry."
                ),
            )
        scene = reply.result if isinstance(reply.result, dict) else {}
        objects = scene.get("objects") or []
        return MCPProbe(
            ok=True,
            status="connected",
            detail=(
                f"connected to {self.address}; "
                f"{len(objects)} object(s) in the live scene"
            ),
            scene=scene,
        )
