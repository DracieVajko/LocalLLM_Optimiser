"""Check this computer, install what is missing, download models and search settings for an agent.

Everything that takes long is one job in the same queue as the tests, so it goes
on when the agent is closed and never competes with a running test. Security
assumptions: only the fixed list in ``components`` can be installed, through the
package manager and exact commands given there; a model name is checked and passed
as one argument without a shell; and nothing starts without ``confirm``.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from lm_optimizer.paths import state_root
from lm_optimizer.services import agent_queue, components

MODEL_PROGRAMS = ("lmstudio", "ollama", "llamacpp")
PROFILES = {
    "minimal": ("browser",),
    "recommended": ("browser", "uv"),
    "full": ("browser", "uv", "node", "blender", "blender-mcp", "sculta"),
}
PRESETS = ("quick", "standard", "thorough")
GOALS = ("speed", "balanced", "quality")
MIN_FREE_GB = 10.0
_MODEL = re.compile(r"[A-Za-z0-9][\w./:@-]{0,199}")
#: The only other servers a name may point to; Ollama would take any address.
_MODEL_SITES = ("https://huggingface.co/", "huggingface.co/", "hf.co/")
_CONFIRM = "Nothing was started. Show this to the user, then call again with confirm=true."


def _plan(**facts: Any) -> dict[str, Any]:
    return {"dry_run": True, **facts, "note": _CONFIRM}


def _queued(jobs: list[dict[str, str]]) -> dict[str, Any]:
    batch = agent_queue.add([{"reasoning": "off", **job} for job in jobs])
    return {
        "batch": batch,
        "jobs": len(jobs),
        "note": "Runs in the background after the jobs before it. Follow it with test_progress.",
    }


def free_gb() -> float:
    return round(shutil.disk_usage(state_root()).free / 1e9, 1)


# --- check ------------------------------------------------------------------


async def doctor() -> dict[str, Any]:
    """What works, what does not, and the command that repairs it."""
    import asyncio

    from lm_optimizer.services import agent_tools

    state, listed = await asyncio.gather(
        agent_tools.status(), asyncio.to_thread(components.list_components)
    )
    here = {row["id"]: row for row in listed["components"]}
    problems: list[dict[str, str]] = []

    def problem(name: str, text: str, *fix: str, by_user: str = "") -> None:
        repair = agent_tools.user_command(*fix) if fix else by_user
        problems.append({"id": name, "problem": text, "fix": repair})

    online = [row for row in state["engines"] if row["online"]]
    if not online and not any(here[name]["installed"] for name in MODEL_PROGRAMS):
        problem("no-model-program", "No program that runs models is installed.",
                "agent", "setup", "--profile", "minimal", "--yes")  # fmt: skip
    elif not online:
        problem("no-model-program-running", "No program that runs models answers.",
                by_user="Start the server in LM Studio, Ollama, Unsloth or llama.cpp.")  # fmt: skip
    elif not any(row["models"] for row in online):
        problem("no-models", "The running programs have no model.",
                "agent", "download", online[0]["engine"], "<model>", "--yes")  # fmt: skip
    if not here["browser"]["installed"]:
        problem("no-browser", "Tests of web pages need Chrome, Edge or Chromium.",
                by_user=here["browser"]["url"])  # fmt: skip
    for row in here.values():
        if row.get("damaged"):
            problem(f"damaged-{row['id']}", f"{row['name']} does not start.",
                    "agent", "component", row["id"], "update", "--yes")  # fmt: skip
    for item in state["api_connections"]:
        if not item["key_set"] and not item["on_this_computer"]:
            problem(f"no-key-{item['name']}", f"The connection {item['name']} has no key.",
                    "agent", "providers", "set", item["name"])  # fmt: skip
    if free_gb() < MIN_FREE_GB:
        problem("disk", f"Only {free_gb()} GB are free.", by_user="Free some disk space.")
    shown = ("id", "name", "purpose", "installed", "version", "can_install", "manual")
    return {
        "ok": not problems,
        "problems": problems,
        **state,
        "free_disk_gb": free_gb(),
        "components": [{key: row.get(key) for key in shown} for row in here.values()],
    }


# --- install ----------------------------------------------------------------


def setup_plan(profile: str) -> dict[str, list[Any]]:
    """Missing components of a profile: what can be installed here, and what the user must do."""
    if profile not in PROFILES:
        raise ValueError(f"profile must be one of {', '.join(PROFILES)}")
    here = {row["id"]: row for row in components.list_components()["components"]}
    wanted = list(PROFILES[profile])
    if not any(here[name]["installed"] for name in MODEL_PROGRAMS):
        wanted.insert(0, "ollama")  # the only one that is ready without opening a window
    install, by_hand = [], []
    for name in wanted:
        row = here[name]
        if row["installed"]:
            continue
        # uv and Node.js come earlier in the same plan, so what needs them can wait for them.
        needs = {"blender-mcp": "uv", "sculta": "node"}.get(name)
        if row["can_install"] or needs in install:
            install.append(name)
        else:
            by_hand.append({"name": row["name"], "how": row["manual"], "url": row["url"]})
    return {"install": install, "by_hand": by_hand}


def install(names: list[str], action: str = "install", confirm: bool = False) -> dict[str, Any]:
    if action not in ("install", "update"):
        raise ValueError("action must be install or update")
    chosen = [components.get_component(name) for name in dict.fromkeys(names)]
    if not chosen or any(item.id == components.SELF_ID for item in chosen):
        raise ValueError("Choose components from doctor. The user updates LLMOptimiser itself.")
    if not confirm:
        return _plan(
            components=[
                {
                    "id": item.id,
                    "name": item.name,
                    "source": item.url,
                    "command": components.build_command(item, action),
                }
                for item in chosen
            ],
            free_disk_gb=free_gb(),
            licence="Installing accepts the licence of each publisher.",
        )
    return _queued([{"engine": "component", "model": item.id, "task": action} for item in chosen])


def download_model(engine: str, model: str, confirm: bool = False) -> dict[str, Any]:
    if engine not in ("ollama", "lm-studio"):
        raise ValueError(
            "Models can be downloaded with ollama or lm-studio. In Unsloth and llama.cpp the "
            "user downloads them in the program."
        )
    site = next((site for site in _MODEL_SITES if model.startswith(site)), "")
    name = model.removeprefix(site)
    host = "" if site or "/" not in name else name.partition("/")[0]
    elsewhere = "." in host or ":" in host
    if not _MODEL.fullmatch(name) or ".." in name or "://" in name or elsewhere:
        raise ValueError("That is not a model name.")
    if free_gb() < MIN_FREE_GB:
        raise ValueError(f"Only {free_gb()} GB are free; keep at least {MIN_FREE_GB:.0f} GB.")
    if not confirm:
        return _plan(engine=engine, model=model, free_disk_gb=free_gb(),
                     size="Not known here; models usually take 2 to 40 GB.")  # fmt: skip
    return _queued([{"engine": engine, "model": model, "task": "download"}])


async def find_best_settings(
    engine: str, model: str, preset: str = "quick", goal: str = "balanced", confirm: bool = False
) -> dict[str, Any]:
    from lm_optimizer.services import agent_tools

    if engine not in agent_queue.ENGINES:
        raise ValueError(f"engine must be one of {', '.join(agent_queue.ENGINES)}")
    if preset not in PRESETS or goal not in GOALS:
        raise ValueError(f"preset: {', '.join(PRESETS)}; goal: {', '.join(GOALS)}")
    offered = await agent_tools.list_models(engine, limit=500)
    if model not in {row["id"] for row in offered["models"]}:
        raise ValueError(f"{engine} does not offer {model}. Call list_models.")
    if not confirm:
        return _plan(engine=engine, model=model, preset=preset, goal=goal,
                     time="From several minutes to several hours, with the graphics card fully "
                     "used. The model is loaded and unloaded many times.")  # fmt: skip
    return _queued(
        [{"engine": engine, "model": model, "task": "best-settings", "preset": preset, "goal": goal}]
    )


def list_best_settings(model: str = "", limit: int = 20) -> dict[str, Any]:
    """Finished and unfinished searches, newest first."""
    from fastapi.encoders import jsonable_encoder

    from lm_optimizer.api.routes import list_runs

    rows = [
        row for row in jsonable_encoder(list_runs(limit=500)["runs"])
        if model.lower() in json.dumps(row.get("model") or "").lower()
    ]  # fmt: skip
    return {"total": len(rows), "searches": rows[: max(1, min(limit, 100))]}


# --- worker side ------------------------------------------------------------


def run_job(item: dict[str, Any], environment: dict[str, str]) -> dict[str, Any]:
    if item["engine"] == "component":
        components.start_job(item["model"], item["task"])
        while (job := components.current_job()) and job["status"] == "running":
            time.sleep(1)
        if not job or job["status"] != "completed":
            raise RuntimeError(job["message"] if job else "The installer was lost.")
        return {"message": job["message"]}
    if item["task"] == "download":
        name = {"ollama": "ollama", "lm-studio": "lms"}[item["engine"]]
        found = components.get_component("ollama" if name == "ollama" else "lmstudio").find
        from lm_optimizer.paths import which

        tool = which(name) or (found() if found and name == "ollama" else None)
        if not tool:
            raise RuntimeError(f"The command {name} was not found.")
        verb = ["pull", item["model"]] if name == "ollama" else ["get", item["model"], "--yes"]
        if name == "ollama":
            environment = {**environment, "OLLAMA_HOST": agent_queue.engine_url("ollama")}
        command = [tool, *verb]
    else:
        command = agent_queue.program(
            "--backend", item["engine"], "optimize", item["model"], "--profile", item["goal"],
            "--preset", item["preset"], "--yes", "--non-interactive",
        )  # fmt: skip
    done = subprocess.run(  # noqa: S603 - fixed program, checked arguments, no shell
        command, cwd=str(state_root()), env=environment, stdin=subprocess.DEVNULL,
        capture_output=True, encoding="utf-8", errors="replace", timeout=12 * 3600,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False,
    )  # fmt: skip
    text = (done.stdout + "\n" + done.stderr).strip()
    if done.returncode:
        raise RuntimeError(text[-600:] or f"It ended with code {done.returncode}.")
    if item["task"] == "download":
        return {"message": f"{item['model']} is downloaded."}
    return {"message": "The search is finished. Call list_best_settings.", "end": text[-600:]}


# --- record of changes ------------------------------------------------------


def _clean(value: Any) -> Any:
    """An address without user, password and parameters: a key pasted there must not be kept."""
    if not isinstance(value, str) or "://" not in value:
        return value
    try:
        parts = urlsplit(value)
        return urlunsplit((parts.scheme, parts.netloc.rpartition("@")[2], parts.path, "", ""))
    except ValueError:
        return "(not a valid address)"


def audit(tool: str, arguments: dict[str, Any], result: str) -> None:
    """One line for every change an agent asked for, in ``data/agent-audit.log``."""
    path = state_root() / "data" / "agent-audit.log"
    line = {
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "tool": tool,
        "arguments": {name: _clean(value) for name, value in arguments.items()},
        "result": result[:300],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
