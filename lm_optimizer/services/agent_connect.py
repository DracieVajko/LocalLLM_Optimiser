"""Register the MCP server in the AI programs on this computer.

A program with its own command for this is asked to do it itself, because its
settings format is its own business. Claude Desktop has no such command, so its
JSON file is extended: a copy is kept and everything else in it stays.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from lm_optimizer.paths import HOME_ENV, custom_home, is_frozen, state_root, which

NAME = "llmoptimiser"
PROGRAMS = {
    "claude-desktop": "Claude Desktop",
    "claude-code": "Claude Code",
    "opencode": "OpenCode",
    "codex": "Codex",
    "cursor": "Cursor",
    "windsurf": "Windsurf",
}
_COMMANDS = {"claude-code": "claude", "opencode": "opencode", "codex": "codex"}


class ConnectError(RuntimeError):
    """The text is safe to show."""


def server_command() -> list[str]:
    start = [sys.executable] if is_frozen() else [sys.executable, "-m", "lm_optimizer"]
    return [*start, "agent", "mcp"]


def server_environment() -> dict[str, str]:
    """The agent starts the server in its own folder, so the data folder must be explicit."""
    if is_frozen() and not custom_home():
        return {}
    return {HOME_ENV: str(state_root())}


def json_entry() -> dict[str, Any]:
    command, *arguments = server_command()
    entry: dict[str, Any] = {"command": command, "args": arguments}
    if server_environment():
        entry["env"] = server_environment()
    return entry


def claude_desktop_file() -> Path:
    if sys.platform == "win32":
        name = Path("Claude") / "claude_desktop_config.json"
        packages = Path(os.environ.get("LOCALAPPDATA", "")) / "Packages"
        # The Store edition reads its private copy first, when it has one.
        private = sorted(packages.glob("Claude_*/LocalCache/Roaming/" + name.as_posix()))
        return private[0] if private else Path(os.environ.get("APPDATA", "")) / name
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path.home() / ".config"
    return base / "Claude" / "claude_desktop_config.json"


def _claude_desktop_installed() -> bool:
    if claude_desktop_file().parent.is_dir():
        return True
    packages = Path(os.environ.get("LOCALAPPDATA", "")) / "Packages"
    return sys.platform == "win32" and any(packages.glob("Claude_*"))


def settings_file(program: str) -> Path | None:
    """The JSON file of a program that has no command of its own for this."""
    if program == "claude-desktop":
        return claude_desktop_file()
    name = {"cursor": ".cursor/mcp.json", "windsurf": ".codeium/windsurf/mcp_config.json"}
    return Path.home() / name[program] if program in name else None


def found() -> dict[str, bool]:
    return {
        "claude-desktop": _claude_desktop_installed(),
        "cursor": (Path.home() / ".cursor").is_dir(),
        "windsurf": (Path.home() / ".codeium" / "windsurf").is_dir(),
        **{program: which(command) is not None for program, command in _COMMANDS.items()},
    }


def add_command(program: str) -> list[str]:
    """The program's own command that registers the server for this user."""
    pairs = [f"{key}={value}" for key, value in server_environment().items()]
    environment = [part for pair in pairs for part in ("--env", pair)]
    options = {
        "claude-code": ["mcp", "add", "--scope", "user", *environment, NAME],
        "opencode": ["mcp", "add", "--global", *environment, NAME],
        "codex": ["mcp", "add", NAME, *environment],
    }[program]
    return [_COMMANDS[program], *options, "--", *server_command()]


def plan(program: str) -> str:
    """What ``connect`` will do, for the question before it."""
    if path := settings_file(program):
        return f"Add '{NAME}' to {path} (a copy of the file is kept)."
    return "Run: " + subprocess.list2cmdline(add_command(program))


def connect(program: str) -> str:
    if path := settings_file(program):
        _change_json(path, "mcpServers", json_entry())
        return f"{PROGRAMS[program]} now knows LLMOptimiser. Quit it completely and start it again."
    _ask_program(program, add_command(program))
    return f"{PROGRAMS[program]} now knows LLMOptimiser. Start it again to use it."


def disconnect(program: str) -> str:
    """Undo ``connect``. Other entries stay."""
    path, key = settings_file(program), "mcpServers"
    if program == "opencode":  # it has no command for this
        path, key = Path.home() / ".config" / "opencode" / "opencode.json", "mcp"
    if path:
        _change_json(path, key, None)
    else:
        scope = ["--scope", "user"] if program == "claude-code" else []
        _ask_program(program, [_COMMANDS[program], "mcp", "remove", *scope, NAME])
    return f"LLMOptimiser was removed from {PROGRAMS[program]}."


def _ask_program(program: str, command: list[str]) -> None:
    tool = which(command[0])
    if tool is None:
        raise ConnectError(f"{PROGRAMS[program]} was not found on this computer.")
    try:
        done = subprocess.run(  # noqa: S603 - the program found above, fixed arguments, no shell
            [tool, *command[1:]], capture_output=True, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL, timeout=60, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ConnectError(f"{PROGRAMS[program]} did not answer: {exc}") from exc
    if done.returncode:
        reason = (done.stderr or done.stdout).strip()[-400:]
        raise ConnectError(f"{PROGRAMS[program]} refused: {reason}")


def _change_json(path: Path, key: str, entry: dict[str, Any] | None) -> None:
    """Set or (with None) remove our entry. The rest stays and a copy is kept."""
    settings: Any = {}
    if path.exists():
        try:
            settings = json.loads(path.read_text(encoding="utf-8-sig") or "{}")
        except ValueError as exc:
            raise ConnectError(f"{path} is not valid JSON, so it was left as it is.") from exc
    servers = settings.setdefault(key, {}) if isinstance(settings, dict) else None
    if not isinstance(servers, dict):
        raise ConnectError(f"{path} has an unexpected form, so it was left as it is.")
    if entry is None:
        if servers.pop(NAME, None) is None:
            return
    else:
        servers[NAME] = entry
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copy2(path, path.with_name(f"{path.name}.bak-{NAME}-{time.time_ns()}"))
    draft = path.with_name(path.name + ".part")
    draft.write_text(json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8")
    draft.replace(path)
