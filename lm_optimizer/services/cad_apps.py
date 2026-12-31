"""CAD programs that let an AI build in them through their own MCP server.

Each program is one entry in :data:`CAD_APPS`; its connection and its benchmark
tests follow from the entry. A program whose server is not released yet (Shapr3D)
has no address: it is shown as planned and gets its tests with the address. The
tools are not listed here: Autodesk says they are found at connection time and
may change, so the model is given whatever the running program offers.

Security: such a server has no password and can change the open document. Only
loopback addresses are used, and only for a run in which the person chose this
program.
"""

from __future__ import annotations

import inspect
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

PROTOCOL = "2025-06-18"
MAX_TURNS = 24
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


class CadAppError(RuntimeError):
    """The program cannot be used; the text is meant for the person."""


def _find_fusion() -> str | None:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", "")) / "Autodesk" / "webdeploy" / "production"
        found = [path for path in base.glob("*/FusionLauncher.exe") if path.is_file()]
        return str(max(found, key=lambda path: path.stat().st_mtime)) if found else None
    if sys.platform == "darwin":
        app = Path.home() / "Applications" / "Autodesk Fusion.app"
        return str(app) if app.exists() else None
    return None


@dataclass(frozen=True)
class CadApp:
    id: str
    name: str
    url: str
    find: Callable[[], str | None]
    #: What the person has to switch on in the program.
    enable: str
    #: Shown and used in the names of its tests, e.g. ``Fusion``.
    short: str
    website: str

    @property
    def address(self) -> str:
        """The server; ``LM_CAD_<ID>_URL`` changes it when the port is taken."""
        url = os.environ.get(f"LM_CAD_{self.id.upper()}_URL", "").strip() or self.url
        if url and urlsplit(url).hostname not in _LOOPBACK:
            raise CadAppError(f"{self.name} may only be used on this computer.")
        return url


CAD_APPS: dict[str, CadApp] = {
    "fusion": CadApp(
        id="fusion",
        name="Autodesk Fusion",
        url="http://127.0.0.1:27182/mcp",
        find=_find_fusion,
        enable=(
            "In Fusion open Preferences > General > API, turn on Fusion MCP Server "
            "and open a design."
        ),
        short="Fusion",
        website="https://www.autodesk.com/products/fusion-360/overview",
    ),
    "shapr3d": CadApp(
        id="shapr3d",
        name="Shapr3D",
        url="",  # its makers have not released a server yet
        find=lambda: None,
        enable="Open Shapr3D and turn on its MCP server.",
        short="Shapr3D",
        website="https://www.shapr3d.com/",
    ),
}


class McpHttpClient:
    """The small part of MCP over Streamable HTTP that is needed here."""

    def __init__(self, url: str, *, transport: httpx.BaseTransport | None = None) -> None:
        self.url = url
        self._id = 0
        # Never through a proxy: the address is on this computer.
        self._http = httpx.Client(timeout=30, trust_env=False, transport=transport)
        self._headers = {"Accept": "application/json, text/event-stream"}

    def __enter__(self) -> McpHttpClient:
        try:
            answer = self._call(
                "initialize",
                {
                    "protocolVersion": PROTOCOL,
                    "capabilities": {},
                    "clientInfo": {"name": "llmoptimiser", "version": "1"},
                },
                timeout=5,
            )
            self._headers["MCP-Protocol-Version"] = str(answer.get("protocolVersion") or PROTOCOL)
            self._http.post(
                self.url,
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                headers=self._headers,
            )
        except BaseException:
            self._http.close()
            raise
        return self

    def __exit__(self, *_: object) -> None:
        self._http.close()

    def _call(self, method: str, params: dict[str, Any], timeout: float = 30) -> dict[str, Any]:
        self._id += 1
        body = {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}
        with self._http.stream(
            "POST", self.url, json=body, headers=self._headers, timeout=timeout
        ) as response:
            response.raise_for_status()
            if session := response.headers.get("mcp-session-id"):
                self._headers["Mcp-Session-Id"] = session
            if "text/event-stream" in response.headers.get("content-type", ""):
                lines = (line[5:] for line in response.iter_lines() if line.startswith("data:"))
            else:
                lines = iter([response.read().decode("utf-8", "replace")])
            for line in lines:
                if not line.strip():
                    continue
                message = json.loads(line)
                if not isinstance(message, dict) or message.get("id") != self._id:
                    continue  # a progress message
                if "error" in message:
                    detail = message["error"]
                    text = detail.get("message") if isinstance(detail, dict) else detail
                    raise CadAppError(str(text)[:500])
                result = message.get("result")
                return result if isinstance(result, dict) else {}
        raise CadAppError("The program closed the connection without an answer.")

    def tools(self) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        cursor = None
        for _ in range(20):
            page = self._call("tools/list", {"cursor": cursor} if cursor else {})
            found += [tool for tool in page.get("tools") or [] if isinstance(tool, dict)]
            cursor = page.get("nextCursor")
            if not cursor:
                break
        return found

    def call(self, name: str, arguments: dict[str, Any], timeout: float = 120) -> tuple[bool, str]:
        """``(worked, text)``; pictures are only mentioned."""
        result = self._call("tools/call", {"name": name, "arguments": arguments}, timeout)
        parts = [
            str(item.get("text") or "") if item.get("type") == "text" else f"[{item.get('type')}]"
            for item in result.get("content") or []
            if isinstance(item, dict)
        ]
        if not parts and result.get("structuredContent") is not None:
            parts = [json.dumps(result["structuredContent"], ensure_ascii=False)]
        return not result.get("isError"), "\n".join(parts)


def get_app(app_id: str) -> CadApp:
    app = CAD_APPS.get(app_id)
    if app is None:
        raise CadAppError("Unknown CAD program.")
    return app


def connect(app: CadApp) -> tuple[list[dict[str, Any]], str]:
    """``(tools, reason)``: the tools it offers, or why it cannot be used."""
    try:
        if not app.address:
            return [], f"{app.name} has no MCP server yet."
        with McpHttpClient(app.address) as client:
            tools = client.tools()
    except (httpx.ConnectError, httpx.TimeoutException):
        return [], f"{app.name} is not connected. {app.enable}"
    except (httpx.HTTPError, ValueError, CadAppError) as exc:
        return [], f"{app.name} answered, but not as expected: {exc}"[:300]
    return (tools, "") if tools else ([], f"{app.name} is connected but offers no tools.")


def status(app: CadApp) -> dict[str, Any]:
    tools, reason = connect(app)
    path = app.find()
    state = "connected" if tools else "not_connected" if path else "missing"
    if not tools and not app.url:
        state, path = "planned", "-"
    return {
        "id": app.id, "name": app.name, "state": state, "website": app.website,
        "message": f"Connected, {len(tools)} tools." if tools else reason if path else f"{app.name} is not installed.",
    }  # fmt: skip


def open_app(app: CadApp) -> None:
    """Start the program unless it already answers."""
    path = app.find()
    if connect(app)[0]:
        return
    if not path:
        raise CadAppError(f"{app.name} is not installed.")
    command = ["open", path] if sys.platform == "darwin" else [path]
    subprocess.Popen(  # noqa: S603 - the program found above, no shell
        command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )


def _tool_text(tool: dict[str, Any]) -> str:
    schema = json.dumps(tool.get("inputSchema") or {}, ensure_ascii=False)
    return f"- {tool.get('name')}: {str(tool.get('description') or '')[:900]}\n  arguments: {schema[:1500]}"


def app_prompt(app: CadApp, part: str, tools: list[dict[str, Any]]) -> str:
    """The task for a model that works inside the program."""
    return (
        f"You build a real part in {app.name}, which is open on this computer. You work only "
        "through its tools.\n\n"
        "Reply with exactly ONE JSON object and nothing else:\n"
        '{"tool": "<tool name>", "arguments": {...}}\n'
        "You then get the result and send the next one. When the part is finished and exported, "
        'reply {"tool": "finish"}.\n\n'
        "RULES\n"
        "- Work in a new design. Never change, close or delete the designs that are already open.\n"
        "- Units are millimetres.\n"
        "- At the end export the finished solid as an STL to the path given as EXPORT PATH.\n\n"
        "TOOLS\n" + "\n".join(_tool_text(tool) for tool in tools) + "\n\nTHE PART\nThis was written for a Python script. Take only the dimensions and requirements "
        "from it; ignore what it says about model.py and build123d.\n\n" + part
    )


async def run_session(
    app: CadApp, first_reply: str, generate: Any, target: Path, timeout_s: float
) -> tuple[bool, str]:
    """Carry out the model's tool calls until ``target`` is exported.

    ``first_reply`` is the answer to the task itself. Returns ``(exported, log)``.
    """
    from lm_optimizer.services.blender_mcp_agent import parse_action

    deadline = time.monotonic() + timeout_s
    log: list[str] = [f"EXPORT PATH: {target}"]
    reply = first_reply
    with McpHttpClient(app.address) as client:
        names = {str(tool.get("name")) for tool in client.tools()}
        for _ in range(MAX_TURNS):
            action = parse_action(reply)
            name = str((action or {}).get("tool") or "")
            if name == "finish" and target.is_file():
                break
            if name == "finish":
                log.append(f"[HARNESS] There is no file at {target} yet. Export the part first.")
            elif action is None or name not in names:
                log.append('[HARNESS] Reply with one JSON object: {"tool": "<name>", "arguments": {...}}')
            else:
                arguments = action.get("arguments")
                arguments = arguments if isinstance(arguments, dict) else {}
                try:
                    worked, text = client.call(name, arguments)
                except (httpx.HTTPError, ValueError, CadAppError) as exc:
                    worked, text = False, f"{type(exc).__name__}: {exc}"
                log.append(
                    f"[YOU] {reply.strip()[:3000]}\n"
                    f"[{'RESULT' if worked else 'ERROR'}] {text[:3500]}"
                )
            if time.monotonic() > deadline:
                log.append("[HARNESS] The time is over.")
                break
            # The address of the file and the latest steps are enough to go on.
            reply = generate("\n\n".join([log[0], *log[1:][-8:]]))
            reply = str(await reply if inspect.isawaitable(reply) else reply)
    return target.is_file() and target.stat().st_size > 0, "\n\n".join(log)
