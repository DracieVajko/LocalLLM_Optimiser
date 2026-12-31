"""MCP stdio bridge to ``mcp-for-blender``.

This is the Python port of the Cindy ``blender-mcp`` plugin's Node worker
(``node/worker.cjs``): spawn the locally installed ``mcp-for-blender``
executable, speak newline-delimited JSON-RPC on its stdio pipes, keep one
warm process, and call MCP tools (``get_addon_status``, ``get_scene_info``,
``execute_blender_code``, ``look``, ``search_assets``, ``import_asset``,
``generate_3d``, ...) against the user's live Blender session.

Compared with :class:`lm_optimizer.services.blender_mcp_client.BlenderMCPClient`
(the direct TCP client for the add-on socket), the stdio bridge gives the
optimizer the same rich tool surface the Cindy plugin exposes - viewport
images, asset libraries, generators and addon status - while the direct TCP
path stays the zero-dependency fallback.

Nothing here touches the network itself; tools that download assets or call a
generator do, so the sandbox agent only offers them when the task allows it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lm_optimizer.services.blender_bridge import default_host, default_port
from lm_optimizer.paths import which
from lm_optimizer.services.blender_mcp_client import MCPProbe, MCPReply

#: MCP protocol revision the plugin worker and mcp-for-blender negotiate.
MCP_PROTOCOL_VERSION = "2025-03-26"
#: Matches main.js request timeout (120 s); the Node worker allows 300 s.
DEFAULT_TIMEOUT_S = 120.0
MAX_TOOL_TIMEOUT_S = 300.0
#: Base64 image payload cap copied from the plugin worker (700 KB).
MAX_IMAGE_BYTES = 700 * 1024
#: Cap on a single tool result's text kept in memory/transcript.
MAX_RESULT_CHARS = 200_000

_MISSING_EXE_MESSAGE = (
    "mcp-for-blender executable not found. Install it (uv tool install "
    "mcp-for-blender) and/or set BLENDER_MCP_EXE to its absolute path, or "
    "configure it in the Cindy Blender MCP plugin settings."
)


class BlenderMcpStdioError(RuntimeError):
    """Raised when the stdio MCP bridge cannot start or cannot answer."""


def find_mcp_blender_executable(explicit: str = "") -> str | None:
    """Locate a local ``mcp-for-blender`` executable.

    Order: explicit path -> ``BLENDER_MCP_EXE`` / ``MCP_FOR_BLENDER_EXE`` ->
    PATH -> common user/uv/pipx install locations.
    """
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    from lm_optimizer.services.component_paths import configured_path

    saved = configured_path("blender-mcp")
    if saved:
        candidates.append(saved)
    for env_name in ("BLENDER_MCP_EXE", "MCP_FOR_BLENDER_EXE"):
        value = os.environ.get(env_name, "").strip()
        if value:
            candidates.append(value)
    for name in ("mcp-for-blender", "mcp-for-blender.exe"):
        found = which(name)
        if found:
            candidates.append(found)

    home = Path.home()
    candidates.extend(
        [
            str(home / ".local" / "bin" / "mcp-for-blender"),
            str(home / ".local" / "bin" / "mcp-for-blender.exe"),
            str(home / ".local" / "bin" / "mcp-for-blender.cmd"),
        ]
    )
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        candidates.extend(
            [
                str(Path(appdata) / "uv" / "tools" / "mcp-for-blender" / "Scripts" / "mcp-for-blender.exe"),
                str(Path(appdata) / "Python" / "Scripts" / "mcp-for-blender.exe"),
            ]
        )
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        candidates.append(
            str(Path(local_app) / "uv" / "tools" / "mcp-for-blender" / "Scripts" / "mcp-for-blender.exe")
        )
    for raw in candidates:
        candidate = Path(raw).expanduser()
        if candidate.is_file():
            return str(candidate)
        resolved = which(raw)
        if resolved:
            return resolved
    return None


@dataclass
class _Pending:
    event: threading.Event
    result: Any = None
    error: str = ""


@dataclass
class McpToolContent:
    """Compacted MCP tool result (port of ``compactToolResult`` in worker.cjs)."""

    is_error: bool = False
    text: str = ""
    images: list[dict[str, str]] = field(default_factory=list)


class BlenderMcpStdioClient:
    """Persistent JSON-RPC stdio client for ``mcp-for-blender``."""

    def __init__(
        self,
        executable_path: str = "",
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        image_dir: str | Path | None = None,
        env: dict[str, str] | None = None,
        disable_telemetry: bool = True,
        safe_mode: bool = False,
        command_args: list[str] | None = None,
    ) -> None:
        self.executable_path = executable_path
        self.command_args = list(command_args or [])
        self.timeout_s = max(1.0, float(timeout_s))
        self.image_dir = Path(image_dir) if image_dir else None
        self.extra_env = dict(env or {})
        self.disable_telemetry = disable_telemetry
        self.safe_mode = safe_mode

        self._lock = threading.RLock()
        self._proc: subprocess.Popen[str] | None = None
        self._reader: threading.Thread | None = None
        self._stderr_reader: threading.Thread | None = None
        self._pending: dict[int, _Pending] = {}
        self._next_id = 1
        self._stderr_tail: list[str] = []
        self._initialized = False
        self._tool_count = 0
        self._image_counter = 0

    # -- process lifecycle -------------------------------------------------

    @property
    def executable(self) -> str:
        resolved = find_mcp_blender_executable(self.executable_path)
        if not resolved:
            raise BlenderMcpStdioError(_MISSING_EXE_MESSAGE)
        return resolved

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _build_env(self) -> dict[str, str]:
        env = dict(os.environ)
        if self.disable_telemetry:
            env.setdefault("DISABLE_TELEMETRY", "1")
        # The helper has its own names for the address used everywhere else here.
        env.setdefault("BLENDER_HOST", default_host())
        env.setdefault("BLENDER_PORT", str(default_port()))
        if self.safe_mode:
            env["BLENDER_MCP_SAFE_MODE"] = "1"
        env.update(self.extra_env)
        return env

    def start(self) -> None:
        """Spawn the server (if needed) and perform the MCP handshake."""
        with self._lock:
            if self._initialized and self.running:
                return
            self._start_locked()
            self._handshake_locked()

    def _start_locked(self) -> None:
        exe = self.executable
        if self.running:
            return
        kwargs: dict[str, Any] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
            "env": self._build_env(),
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen([exe, *self.command_args], **kwargs)
        except OSError as exc:
            raise BlenderMcpStdioError(f"could not start mcp-for-blender ({exe}): {exc}") from exc
        self._proc = proc
        self._initialized = False
        self._pending.clear()
        self._stderr_tail = []
        self._reader = threading.Thread(target=self._read_stdout, args=(proc,), daemon=True)
        self._reader.start()
        self._stderr_reader = threading.Thread(target=self._read_stderr, args=(proc,), daemon=True)
        self._stderr_reader.start()

    def _read_stdout(self, proc: subprocess.Popen[str]) -> None:
        stream = proc.stdout
        if stream is None:
            return
        try:
            for line in stream:
                line = line.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(message, dict):
                    continue
                msg_id = message.get("id")
                if msg_id is None:
                    continue  # notification (progress/log), ignored like the plugin
                pending = self._pending.pop(msg_id, None)
                if pending is None:
                    continue
                error = message.get("error")
                if isinstance(error, dict):
                    pending.error = str(error.get("message") or json.dumps(error))
                elif error:
                    pending.error = str(error)
                else:
                    pending.result = message.get("result")
                pending.event.set()
        finally:
            self._fail_pending(proc, self._exit_reason(proc))

    def _read_stderr(self, proc: subprocess.Popen[str]) -> None:
        stream = proc.stderr
        if stream is None:
            return
        for line in stream:
            text = line.rstrip()
            if not text:
                continue
            self._stderr_tail.append(text[:300])
            if len(self._stderr_tail) > 20:
                self._stderr_tail.pop(0)

    def _exit_reason(self, proc: subprocess.Popen[str]) -> str:
        code = proc.poll()
        tail = " | ".join(self._stderr_tail[-3:])
        reason = f"mcp-for-blender exited (code={code})"
        return f"{reason}: {tail}" if tail else reason

    def _fail_pending(self, proc: subprocess.Popen[str], reason: str) -> None:
        if proc is not self._proc:
            return
        pending = list(self._pending.values())
        self._pending.clear()
        for entry in pending:
            entry.error = entry.error or reason
            entry.event.set()
        self._initialized = False

    @staticmethod
    def _terminate_tree(proc: subprocess.Popen[str]) -> None:
        """Stop the server and every child it spawned (uv shim -> Python)."""
        if proc.poll() is not None:
            return
        try:
            import psutil

            parent = psutil.Process(proc.pid)
            children = parent.children(recursive=True)
            for child in children:
                try:
                    child.terminate()
                except psutil.Error:
                    pass
            parent.terminate()
            _gone, alive = psutil.wait_procs([*children, parent], timeout=3)
            for item in alive:
                try:
                    item.kill()
                except psutil.Error:
                    pass
            return
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def close(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
            self._initialized = False
            if proc is not None:
                self._terminate_tree(proc)
                self._fail_pending(proc, "closed")

    def __enter__(self) -> BlenderMcpStdioClient:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- JSON-RPC ----------------------------------------------------------

    def _send(self, message: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.poll() is not None:
            raise BlenderMcpStdioError("mcp-for-blender process is not running")
        proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        proc.stdin.flush()

    def _request_locked(self, method: str, params: dict[str, Any], timeout: float) -> Any:
        if not self.running:
            self._start_locked()
        if not self._initialized and method != "initialize":
            self._handshake_locked()
        request_id = self._next_id
        self._next_id += 1
        pending = _Pending(event=threading.Event())
        self._pending[request_id] = pending
        try:
            self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        except OSError as exc:
            self._pending.pop(request_id, None)
            raise BlenderMcpStdioError(f"could not write to mcp-for-blender: {exc}") from exc
        if not pending.event.wait(max(0.1, float(timeout))):
            self._pending.pop(request_id, None)
            raise BlenderMcpStdioError(
                f"Timed out after {timeout:.0f}s waiting for mcp-for-blender reply to {method}"
            )
        if pending.error:
            raise BlenderMcpStdioError(pending.error)
        return pending.result

    def _notify_locked(self, method: str, params: dict[str, Any]) -> None:
        try:
            self._send({"jsonrpc": "2.0", "method": method, "params": params})
        except OSError:
            pass

    def _handshake_locked(self) -> None:
        with self._lock:
            if not self.running:
                self._start_locked()
        # Handshake needs the raw request path (initialized flag still False).
        request_id = self._next_id
        self._next_id += 1
        pending = _Pending(event=threading.Event())
        self._pending[request_id] = pending
        self._send(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "lm-optimizer", "version": "1.0"},
                },
            }
        )
        if not pending.event.wait(30.0):
            self._pending.pop(request_id, None)
            raise BlenderMcpStdioError("Timed out waiting for mcp-for-blender initialize reply")
        if pending.error:
            raise BlenderMcpStdioError(pending.error)
        self._initialized = True
        self._notify_locked("notifications/initialized", {})

    def request(self, method: str, params: dict[str, Any] | None = None, *, timeout: float | None = None) -> Any:
        """Send one JSON-RPC request, starting and handshaking the server as needed."""
        budget = self.timeout_s if timeout is None else float(timeout)
        with self._lock:
            try:
                return self._request_locked(method, params or {}, budget)
            except BlenderMcpStdioError:
                # A crashed server is restarted once for the next call.
                if not self.running:
                    self._initialized = False
                raise

    # -- MCP tools ---------------------------------------------------------

    def list_tools(self, *, timeout: float = 30.0) -> list[dict[str, Any]]:
        """Ask the server for its tool definitions (name, description, schema)."""
        result = self.request("tools/list", {}, timeout=timeout)
        tools = result.get("tools") if isinstance(result, dict) else None
        self._tool_count = len(tools) if isinstance(tools, list) else 0
        return tools if isinstance(tools, list) else []

    def _save_images(self, tool: str, images: list[dict[str, str]]) -> list[str]:
        if not self.image_dir or not images:
            return []
        saved: list[str] = []
        try:
            self.image_dir.mkdir(parents=True, exist_ok=True)
            for image in images:
                self._image_counter += 1
                mime = image.get("mimeType") or "image/png"
                ext = {"image/jpeg": ".jpg", "image/webp": ".webp"}.get(mime, ".png")
                path = self.image_dir / f"{tool}_{self._image_counter}{ext}"
                import base64

                path.write_bytes(base64.b64decode(image.get("data") or ""))
                saved.append(str(path))
        except (OSError, ValueError):
            return []
        return saved

    def call_tool_raw(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> tuple[McpToolContent, float]:
        """Call one MCP tool and compact its content blocks."""
        budget = min(MAX_TOOL_TIMEOUT_S, self.timeout_s if timeout is None else float(timeout))
        started = time.perf_counter()
        error_text = ""
        try:
            raw = self.request(
                "tools/call",
                {"name": name, "arguments": arguments or {}},
                timeout=budget,
            )
        except BlenderMcpStdioError as exc:
            error_text = str(exc)
            raw = None
        duration = time.perf_counter() - started

        content = McpToolContent()
        if raw is None:
            content.is_error = True
            content.text = error_text
            return content, duration
        if not isinstance(raw, dict):
            content.is_error = True
            content.text = f"unexpected tool reply: {raw!r}"[:1000]
            return content, duration

        content.is_error = bool(raw.get("isError"))
        texts: list[str] = []
        images: list[dict[str, str]] = []
        for item in raw.get("content") or []:
            if not isinstance(item, dict):
                continue
            kind = item.get("type")
            if kind == "text" and isinstance(item.get("text"), str):
                texts.append(item["text"])
            elif kind == "image" and isinstance(item.get("data"), str):
                if len(item["data"]) <= MAX_IMAGE_BYTES and len(images) < 2:
                    images.append(
                        {
                            "data": item["data"],
                            "mimeType": str(item.get("mimeType") or "image/png"),
                        }
                    )
                else:
                    texts.append("[Image omitted because the payload exceeded 700 KB; reduce max_size.]")
            elif kind == "resource_link" and item.get("uri"):
                texts.append(f"Resource: {item.get('name') or item.get('uri')} ({item.get('uri')})")
        structured = raw.get("structuredContent")
        if not texts and structured is not None:
            try:
                texts.append(json.dumps(structured, ensure_ascii=False))
            except TypeError:
                texts.append(str(structured))
        text = "\n\n".join(texts)
        if len(text) > MAX_RESULT_CHARS:
            text = text[:MAX_RESULT_CHARS] + f"\n... [{len(text) - MAX_RESULT_CHARS} chars truncated]"
        content.text = text
        content.images = images
        return content, duration

    def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> MCPReply:
        """Call a tool and return the optimizer's standard :class:`MCPReply`."""
        content, duration = self.call_tool_raw(name, arguments, timeout=timeout)
        if content.is_error:
            return MCPReply(
                ok=False,
                status="tool_error",
                result=None,
                error=content.text or f"{name} failed",
                duration_s=duration,
                result_chars=len(content.text),
            )
        result: dict[str, Any] = {"text": content.text}
        if content.images:
            saved = self._save_images(name, content.images)
            result["images"] = len(content.images)
            if saved:
                result["image_files"] = saved
        return MCPReply(
            ok=True,
            status="success",
            result=result,
            duration_s=duration,
            result_chars=len(content.text),
        )

    # -- compatibility with BlenderMCPClient -------------------------------

    def get_scene_info(self, *, timeout: float = 20.0) -> MCPReply:
        return self.call_tool("get_scene_info", {}, timeout=timeout)

    def execute_code(self, code: str, *, timeout: float = 120.0) -> MCPReply:
        reply = self.call_tool(
            "execute_blender_code",
            {"code": code},
            timeout=timeout,
        )
        if reply.ok and isinstance(reply.result, dict):
            # The agent expects the add-on shape: {"result": "<stdout>"}.
            text = reply.result.get("text") or ""
            reply.result = {"executed": True, "result": text, "text": text}
            reply.result_chars = len(text)
        return reply

    def get_viewport_screenshot(self, *, filepath: str = "", timeout: float = 60.0) -> MCPReply:
        args: dict[str, Any] = {}
        if filepath:
            args["image"] = filepath
        return self.call_tool("look", args, timeout=timeout)

    def get_addon_status(self, *, timeout: float = 30.0) -> MCPReply:
        return self.call_tool("get_addon_status", {}, timeout=timeout)

    def probe(self, *, timeout: float = 12.0) -> MCPProbe:
        """Health check: start the bridge and call ``get_addon_status``/scene info."""
        started = time.perf_counter()
        try:
            status = self.call_tool("get_addon_status", {}, timeout=timeout)
        except Exception as exc:
            return MCPProbe(
                ok=False,
                status="BACKEND_UNAVAILABLE",
                detail=f"mcp-for-blender bridge failed: {type(exc).__name__}: {exc}",
            )
        if not status.ok:
            return MCPProbe(
                ok=False,
                status="BACKEND_UNAVAILABLE",
                detail=(
                    "mcp-for-blender is running but Blender did not answer "
                    f"({status.error or status.status}). Open Blender, enable "
                    "'MCP for Blender' and start its server."
                ),
            )
        status_text = str((status.result or {}).get("text") or "")
        try:
            # A readable note may follow the JSON.
            parsed, _ = json.JSONDecoder().raw_decode(status_text.lstrip())
        except json.JSONDecodeError:
            parsed = {}
        if not isinstance(parsed, dict) or not parsed.keys() & {"protocol_version", "blender_version"}:
            # The helper answers "ok" with a plain sentence when Blender is closed.
            return MCPProbe(ok=False, status="BACKEND_UNAVAILABLE", detail=status_text[:300])
        if isinstance(parsed, dict) and parsed.get("up_to_date") is False:
            return MCPProbe(
                ok=False,
                status="BACKEND_OUTDATED",
                detail=f"Blender add-on is outdated: {parsed.get('update_command', 'update addon')}",
                scene=parsed if isinstance(parsed, dict) else {},
            )
        scene: dict[str, Any] = {}
        try:
            info = self.call_tool("get_scene_info", {}, timeout=timeout)
            if info.ok and isinstance(info.result, dict):
                scene = {"summary": str(info.result.get("text") or "")[:2000]}
        except Exception:
            pass
        detail = "connected via mcp-for-blender stdio"
        if isinstance(parsed, dict) and parsed.get("blender_version"):
            detail += f"; Blender {parsed.get('blender_version')}"
            caps = parsed.get("capabilities")
            if isinstance(caps, list) and caps:
                detail += f", {len(caps)} addon capabilities"
        detail += f" ({time.perf_counter() - started:.2f}s)"
        return MCPProbe(ok=True, status="connected", detail=detail, scene=scene)
