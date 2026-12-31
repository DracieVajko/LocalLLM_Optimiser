"""Connect Blender with one click: start it with its bridge and wait for it.

Security: the bridge has no password and runs any Python sent to it from this
computer. It listens on loopback only and is started only on request.
"""

from __future__ import annotations

import subprocess
import threading
import time
from typing import Any

import psutil

from lm_optimizer.services.blender_bridge import BlenderBridge
from lm_optimizer.services.blender_locate import find_blender

WAIT_S = 60
#: Turns the add-on on for this session; the saved preferences stay as they are.
_ENABLE = """
import addon_utils
for module in addon_utils.modules():
    name = module.__name__
    if name == "blender_mcp" or name.endswith(".blender_mcp"):
        addon_utils.enable(name, default_set=False)
"""
_lock = threading.Lock()
_job: dict[str, str] = {}


def _answer(state: str, message: str) -> dict[str, str]:
    return {"id": "blender", "name": "Blender", "state": state, "message": message}


def _running() -> bool:
    for process in psutil.process_iter(["name"]):
        if (process.info["name"] or "").lower() in {"blender.exe", "blender"}:
            return True
    return False


def status() -> dict[str, Any]:
    """Whether Blender can be used now. Changes nothing."""
    bridge = BlenderBridge().status()
    if bridge["connected"]:
        _job.clear()
        addon = bridge.get("addon")
        version = addon.get("blender_version", "") if isinstance(addon, dict) else ""
        return _answer("connected", f"Blender {version} is connected.".replace("  ", " "))
    if _job:
        return dict(_job)
    if not find_blender():
        return _answer("missing", "Blender is not installed.")
    if _running():
        return _answer(
            "restart",
            "Blender is open but not connected. Save your work, close Blender and click Connect.",
        )
    return _answer("not_connected", "Click Connect to open Blender.")


def connect() -> dict[str, Any]:
    """Start Blender when needed. The state is then read with :func:`status`."""
    with _lock:
        if _job.get("state") == "failed":
            _job.clear()
        now = status()
        if now["state"] != "not_connected":
            return now
        _job.update(_answer("starting", "Starting Blender…"))
    threading.Thread(target=_start, daemon=True).start()
    return dict(_job)


def _install_addon() -> str:
    """Put the add-on into Blender when it is missing. Returns a reason on failure."""
    from lm_optimizer.services.blender_mcp import _addon_installed
    from lm_optimizer.services.blender_mcp_stdio import find_mcp_blender_executable

    if _addon_installed():
        return ""
    tool = find_mcp_blender_executable()
    if not tool:
        return "Install MCP for Blender below first."
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        done = subprocess.run(
            [tool, "install-addon"], capture_output=True, text=True, timeout=120, creationflags=flags
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"The add-on could not be installed: {type(exc).__name__}"
    if done.returncode == 0:
        return ""
    return "MCP for Blender is damaged. Close the AI programs that use it and install it again below."


def _start() -> None:
    try:
        reason = _install_addon()
        if reason:
            _job.update(_answer("failed", reason))
            return
        subprocess.Popen(  # noqa: S603 - the program found above, no shell
            [str(find_blender()), "--python-expr", _ENABLE],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )  # fmt: skip
        end = time.monotonic() + WAIT_S
        while time.monotonic() < end:
            time.sleep(1)
            if BlenderBridge().status()["connected"]:
                _job.clear()
                return
        _job.update(
            _answer("failed", "Blender started but its add-on did not answer in 60 seconds.")
        )
    except Exception as exc:
        _job.update(_answer("failed", f"Blender could not be started: {type(exc).__name__}"))
