"""CLI commands that let an AI agent use this program. They print JSON."""

from __future__ import annotations

import asyncio
import contextlib
import getpass
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import typer

from lm_optimizer.services import (
    agent_connect,
    agent_queue,
    agent_setup,
    agent_tools,
    api_connections,
)
from lm_optimizer.services.api_connections import DEFAULT_DAILY_LIMIT, ConnectionProblem

app = typer.Typer(help="Let an AI agent (Claude, OpenCode, Codex, ...) use LLMOptimiser.")
providers = typer.Typer(help="Servers with an OpenAI-compatible API, online or on this computer.")
app.add_typer(providers, name="providers")

YES = typer.Option(False, "--yes", help="Do it. Without this only the plan is shown.")


def _fail(text: str) -> None:
    typer.echo(text, err=True)
    raise typer.Exit(1)


def _show(data: Any) -> None:
    typer.echo(json.dumps(data, indent=2, ensure_ascii=False, default=str))


def _do(action: Callable[[], Any]) -> Any:
    """Run it with log lines aside, so that the output is only JSON."""
    try:
        with contextlib.redirect_stdout(sys.stderr):
            return action()
    except (ValueError, OSError, agent_connect.ConnectError) as exc:
        return _fail(str(exc))


def _follow(batch: str) -> dict[str, Any]:
    """Wait for a batch and report each finished job on the error output."""
    seen: set[int] = set()
    while True:
        now = asyncio.run(agent_tools.test_progress(batch, 5))
        for index, row in enumerate(now["tests"]):
            if index not in seen and row["state"] not in agent_queue.ACTIVE:
                seen.add(index)
                text = row.get("message") or row.get("error") or ""
                typer.echo(f"{row['task']} {row['model']}: {row['state']} {text}", err=True)
        if now["finished"]:
            return now


def _start(name: str, arguments: dict[str, Any], started: dict[str, Any], yes: bool) -> None:
    if not yes:
        _show(started)
        return
    agent_setup.audit(name, arguments, "done")
    now = _follow(started["batch"])
    _show(now)
    if set(now["counts"]) != {"done"}:
        raise typer.Exit(1)


@app.command("mcp")
def mcp_command(
    http: bool = typer.Option(False, "--http", help="Listen on this computer, with a token."),
    port: int = typer.Option(8791, min=1024, max=65535, help="Port for --http."),
) -> None:
    """MCP server on standard input and output. The agent's program starts this."""
    from lm_optimizer import mcp_server

    if not http:
        mcp_server.serve()
        return
    mcp_server.http_token()
    typer.echo(f"http://127.0.0.1:{port}/mcp, token in {mcp_server.token_file()}", err=True)
    mcp_server.serve_http(port)


@app.command("doctor")
def doctor_command() -> None:
    """Check this computer: what works, what is missing and how to repair it."""
    data = _do(lambda: asyncio.run(agent_setup.doctor()))
    programs = agent_connect.found()
    data["ai_programs_found"] = [name for name, here in programs.items() if here]
    data["connect_command"] = agent_tools.user_command("agent", "integrate", "all", "--write")
    _show(data)


@app.command("setup")
def setup_command(
    profile: str = typer.Option("recommended", help=", ".join(agent_setup.PROFILES)),
    yes: bool = YES,
) -> None:
    """Install what is missing for a profile, then check again."""
    plan = _do(lambda: agent_setup.setup_plan(profile))
    names = plan["install"]
    if not yes:
        commands = _do(lambda: agent_setup.install(names))["components"] if names else []
        _show({"dry_run": True, "profile": profile, **plan, "commands": commands,
               "free_disk_gb": agent_setup.free_gb(),
               "note": "Nothing was changed. Run it again with --yes to install."})  # fmt: skip
        return
    if names:
        agent_setup.audit("setup", {"profile": profile, "install": names}, "started")
        _follow(_do(lambda: agent_setup.install(names, confirm=True))["batch"])
    data = _do(lambda: asyncio.run(agent_setup.doctor()))
    _show({"by_hand": plan["by_hand"], **data})


@app.command("component")
def component_command(name: str, action: str = "install", yes: bool = YES) -> None:
    """Install or update one component from ``agent doctor``."""
    started = _do(lambda: agent_setup.install([name], action, yes))
    _start("component", {"name": name, "action": action}, started, yes)


@app.command("download")
def download_command(engine: str, model: str, yes: bool = YES) -> None:
    """Download a model with ollama or lm-studio."""
    started = _do(lambda: agent_setup.download_model(engine, model, yes))
    _start("download", {"engine": engine, "model": model}, started, yes)


@app.command("integrate")
def integrate_command(
    target: str = typer.Argument("all", help="all, " + ", ".join(agent_connect.PROGRAMS)),
    write: bool = typer.Option(False, "--write", help="Change the settings; a copy is kept."),
    remove: bool = typer.Option(False, "--remove", help="Take LLMOptimiser out again."),
) -> None:
    """Register LLMOptimiser in AI programs. Without --write it only shows what it would do."""
    if target != "all" and target not in agent_connect.PROGRAMS:
        _fail(f"Unknown program. Use all or one of: {', '.join(agent_connect.PROGRAMS)}")
    here = [name for name, found in agent_connect.found().items() if found]
    chosen = here if target == "all" else [target]
    result: dict[str, Any] = {"dry_run": not write, "programs": {}}
    failed = False
    for name in chosen:
        if not write:
            text = "Remove its entry." if remove else agent_connect.plan(name)
        else:
            try:
                text = (agent_connect.disconnect if remove else agent_connect.connect)(name)
            except agent_connect.ConnectError as exc:
                text, failed = f"Failed: {exc}", True
            agent_setup.audit("integrate", {"program": name, "remove": remove}, text)
        result["programs"][name] = text
    if not write:
        result["for_other_programs"] = {
            "mcpServers": {agent_connect.NAME: agent_connect.json_entry()}
        }
    _show(result)
    if failed:
        raise typer.Exit(1)


@providers.command("list")
def providers_list() -> None:
    """Connections, without their keys."""
    _show([item.public() for item in _do(api_connections.list_all)])


@providers.command("add")
def providers_add(name: str, url: str) -> None:
    """Add a server (the address before /v1), or change its address."""
    item = _do(lambda: agent_tools.add_api_connection(name, url))
    agent_setup.audit("providers add", {"name": name, "url": url}, "done")
    _show(item)


@providers.command("set")
def providers_set(
    name: str,
    key_env: str = typer.Option("", "--key-env", help="Read the key from this variable."),
    key_file: Path | None = typer.Option(None, "--key-file", help="Read the key from this file."),
    ask: bool = typer.Option(False, "--ask", help="Open a window where the user answers."),
) -> None:
    """Enter the key and decide whether agents may run paid tests. Only a person can do this."""
    if ask and not sys.stdin.isatty():
        if sys.platform != "win32":
            _fail("Ask the user to run this command in their own terminal, without --ask.")
        _do(lambda: api_connections.get(name))
        subprocess.Popen(  # noqa: S603 - this program, no shell; the user types in the new window
            agent_queue.program("agent", "providers", "set", name),
            creationflags=subprocess.CREATE_NEW_CONSOLE,
        )
        _show({"opened": True, "note": "The user answers in the new window. Then call providers list."})
        return
    if not sys.stdin.isatty():
        _fail("Only a person can do this: open a terminal and run the command there.")
    try:
        item = api_connections.get(name)
        typer.echo(f"Connection {item.name}: {item.base_url}")
        if key_file:
            key = key_file.read_text(encoding="utf-8-sig").strip()
        elif key_env:
            key = ""
        else:
            key = getpass.getpass("API key (hidden, Enter keeps the stored one): ")
        allowed = typer.confirm("May AI agents run tests with it? They can cost money.")
        limit = item.daily_limit or DEFAULT_DAILY_LIMIT
        if allowed:
            limit = typer.prompt("Most tests in one day", default=limit, type=int)
        item = api_connections.authorize(
            name, key=key, key_env=key_env, tests_allowed=allowed, daily_limit=limit
        )
    except (ConnectionProblem, OSError) as exc:
        _fail(str(exc))
    _show(item.public())


@providers.command("test")
def providers_test(name: str) -> None:
    """Ask the server for its models. This costs nothing."""
    found = _do(lambda: asyncio.run(agent_tools.list_models(f"api:{name}", limit=20)))
    _show({"ok": True, **found})


@providers.command("remove")
def providers_remove(name: str) -> None:
    """Forget a connection and its key. Results stay."""
    _do(lambda: api_connections.remove(name))
    agent_setup.audit("providers remove", {"name": name}, "done")
    _show({"removed": name})


@app.command("worker", hidden=True)
def worker_command() -> None:
    """Run the queued tests, then end."""
    agent_queue.work()
