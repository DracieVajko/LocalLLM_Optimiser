"""Find, install and update the external programs LLMOptimiser can use.

Security model
--------------
* Install and update run fixed argument lists from :data:`COMPONENTS`. Nothing
  supplied by a client ever reaches a command line, and no shell is used.
* Package names were checked against the projects' own repositories. Do not add
  an entry without doing the same: similarly named packages are often unrelated.
* A custom path must be an absolute local file whose name matches the component,
  because its ``--version`` is executed. Network (UNC) paths are refused.
* Nothing contacts the network until the user asks for an update check.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lm_optimizer.paths import which
from lm_optimizer.services.component_paths import configured_path, store_path, stored_path

SELF_ID = "llmoptimiser"
INSTALL_TIMEOUT_S = 1800
VERSION_TIMEOUT_S = 15
LOG_LIMIT = 6000
#: winget's "no applicable upgrade found", signed and unsigned form.
_WINGET_UP_TO_DATE = {-1978335189, 2316632107}


class ComponentError(ValueError):
    """A request the user can correct; the message is shown as is."""


@dataclass(frozen=True)
class Component:
    id: str
    name: str
    purpose: str
    url: str
    #: Accepted file names (without extension) for a custom path.
    binaries: tuple[str, ...] = ()
    find: Callable[[], str | None] | None = None
    version_args: tuple[str, ...] = ("--version",)
    uv_tool: str = ""
    npm: str = ""
    winget: str = ""
    brew: tuple[str, ...] = ()
    #: False when the file is a GUI program or server that must not be started
    #: just to learn its version.
    probe_version: bool = True


def _which(*names: str) -> str | None:
    for name in names:
        found = which(name)
        if found:
            return found
    return None


def _first_file(*candidates: Path) -> str | None:
    return next((str(path) for path in candidates if path.is_file()), None)


def _local(*parts: str) -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local", *parts)


def _find_blender() -> str | None:
    from lm_optimizer.services.blender_locate import find_blender

    return find_blender()


def _find_blender_mcp() -> str | None:
    from lm_optimizer.services.blender_mcp_stdio import find_mcp_blender_executable

    return find_mcp_blender_executable()


def find_sculta() -> str | None:
    """Locate the optional ``sculta`` CAD engine."""
    home = Path.home()
    suffix = ".exe" if sys.platform == "win32" else ""
    npm_dir = Path(os.environ.get("APPDATA", "")) / "npm" if os.environ.get("APPDATA") else home
    return (
        configured_path("sculta")
        or _which("sculta")
        or _first_file(
            home / ".local" / "bin" / f"sculta{suffix}",
            home / ".cargo" / "bin" / f"sculta{suffix}",
            npm_dir / "sculta.cmd",
        )
    )


def _find_browser() -> str | None:
    from lm_optimizer.services.html_shot import find_browser

    found = find_browser()
    return str(found) if found else None


def _find_lmstudio() -> str | None:
    home = Path.home()
    return (
        configured_path("lmstudio")
        or _which("lms")
        or _first_file(
            home / ".lmstudio" / "bin" / ("lms.exe" if sys.platform == "win32" else "lms"),
            _local("Programs", "LM Studio", "LM Studio.exe"),
            Path("/Applications/LM Studio.app/Contents/MacOS/LM Studio"),
        )
    )


def _find_ollama() -> str | None:
    return (
        configured_path("ollama")
        or _which("ollama")
        or _first_file(
            _local("Programs", "Ollama", "ollama.exe"),
            Path("/Applications/Ollama.app/Contents/Resources/ollama"),
        )
    )


def _find_llamacpp() -> str | None:
    return (
        configured_path("llamacpp")
        or _which("llama-server")
        or _first_file(_local("Microsoft", "WinGet", "Links", "llama-server.exe"))
    )


def _uv_copies() -> list[str]:
    """Every uv on this computer, in the order the system would start them."""
    name = "uv.exe" if sys.platform == "win32" else "uv"
    found: list[Path] = []
    first = _which("uv")
    if first:
        found.append(Path(first))
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        if folder and Path(folder).is_absolute():
            found.append(Path(folder) / name)
    found += [_local("Microsoft", "WinGet", "Links", name), Path.home() / ".local" / "bin" / name]
    copies: dict[str, str] = {}
    for path in found:
        if path.is_file():
            copies.setdefault(os.path.normcase(str(path)), str(path))
    return list(copies.values())


def _uv_receipt_folder() -> Path | None:
    """Where uv's own installer put it; only such a copy can update itself."""
    if sys.platform == "win32":
        base = _local("uv")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "uv"
    try:
        receipt = json.loads((base / "uv-receipt.json").read_text(encoding="utf-8-sig"))
        prefix = receipt["install_prefix"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return Path(prefix) if isinstance(prefix, str) and prefix else None


def uv_manager(path: str) -> str:
    """What installed this copy of uv: self, winget, brew, pipx, scoop, pip or ""."""
    folder = Path(path).parent
    receipt = _uv_receipt_folder()
    if receipt and os.path.normcase(folder) in {
        os.path.normcase(receipt), os.path.normcase(receipt / "bin")
    }:
        return "self"
    try:
        real = Path(path).resolve()
    except OSError:
        real = Path(path)
    parts = {part.lower() for part in (*Path(path).parts, *real.parts)}
    for manager, marks in (
        ("winget", {"winget"}), ("brew", {"cellar", "homebrew", "linuxbrew"}),
        ("pipx", {"pipx"}), ("scoop", {"scoop"}),
    ):  # fmt: skip
        if parts & marks:
            return manager
    return "pip" if _python_of(real) else ""


def _python_of(program: Path) -> str | None:
    """The Python whose script folder holds ``program``, if pip put it there."""
    if sys.platform == "win32":
        python = _first_file(program.parent / "python.exe", program.parent.parent / "python.exe")
        site = program.parent.parent / "Lib" / "site-packages"
    else:
        python = _first_file(program.parent / "python3", program.parent / "python")
        site = program.parent.parent / "lib"
    if not python or not (any(site.glob("uv-*.dist-info")) or any(site.glob("*/site-packages/uv-*.dist-info"))):
        return None
    return python


def find_uv() -> str | None:
    chosen = configured_path("uv")
    if chosen:
        return chosen
    copies = _uv_copies()
    # A loose copy nobody manages would stay old forever: prefer one that can
    # be updated, so an update really changes the version that is used.
    return next((path for path in copies if uv_manager(path)), copies[0] if copies else None)


def _uv_update_command(path: str) -> list[str] | None:
    manager = uv_manager(path)
    if manager == "self":
        return [path, "self", "update"]
    if manager == "pip":
        python = _python_of(Path(path).resolve())
        return [python, "-m", "pip", "install", "--upgrade", "uv"] if python else None
    if manager in {"pipx", "scoop", "brew"}:
        exe = _which(manager)
        verb = {"pipx": "upgrade", "scoop": "update", "brew": "upgrade"}[manager]
        return [exe, verb, "uv"] if exe else None
    # winget's own copy is upgraded; next to a loose copy a managed one is
    # installed, and ``find_uv`` uses it from then on.
    return build_command(get_component("uv"), "install") if not manager else None


def _find_node() -> str | None:
    suffix = ".exe" if sys.platform == "win32" else ""
    return configured_path("node") or _which("node") or _first_file(Path.home() / ".local" / "bin" / f"node{suffix}")


COMPONENTS: tuple[Component, ...] = (
    Component(
        SELF_ID,
        "LLMOptimiser",
        "This program",
        "https://github.com/DracieVajko/LocalLLM_Optimiser",
    ),
    Component(
        "blender",
        "Blender",
        "3D sandbox tasks and renders",
        "https://www.blender.org/download/",
        ("blender", "blender-launcher"),
        _find_blender,
        winget="BlenderFoundation.Blender",
        brew=("--cask", "blender"),
    ),
    Component(
        "blender-mcp",
        "MCP for Blender",
        "Lets a model control a running Blender",
        "https://github.com/ahujasid/blender-mcp",
        ("mcp-for-blender",),
        _find_blender_mcp,
        uv_tool="mcp-for-blender",
        probe_version=False,
    ),
    Component(
        "sculta",
        "Sculta",
        "Optional second CAD engine",
        "https://github.com/wrong-nebula/sculta",
        ("sculta",),
        find_sculta,
        npm="sculta-3d",
    ),
    Component(
        "browser",
        "Chrome, Edge or Chromium",
        "Screenshots of HTML sandbox results",
        "https://www.google.com/chrome/",
        ("chrome", "msedge", "chromium", "chromium-browser", "google-chrome", "brave"),
        _find_browser,
        probe_version=False,
    ),
    Component(
        "lmstudio",
        "LM Studio",
        "Model server",
        "https://lmstudio.ai/",
        ("lms", "lm studio"),
        _find_lmstudio,
        winget="ElementLabs.LMStudio",
        brew=("--cask", "lm-studio"),
        probe_version=False,
    ),
    Component(
        "ollama",
        "Ollama",
        "Model server",
        "https://ollama.com/download",
        ("ollama",),
        _find_ollama,
        winget="Ollama.Ollama",
        brew=("ollama",),
    ),
    Component(
        "llamacpp",
        "llama.cpp",
        "Model server",
        "https://github.com/ggml-org/llama.cpp",
        ("llama-server",),
        _find_llamacpp,
        winget="ggml.llamacpp",
        brew=("llama.cpp",),
    ),
    Component(
        "uv",
        "uv",
        "Runs CAD tasks and installs MCP for Blender",
        "https://docs.astral.sh/uv/getting-started/installation/",
        ("uv",),
        find_uv,
        winget="astral-sh.uv",
        brew=("uv",),
    ),
    Component(
        "node",
        "Node.js",
        "Installs Sculta",
        "https://nodejs.org/",
        ("node",),
        _find_node,
        winget="OpenJS.NodeJS.LTS",
        brew=("node",),
    ),
)
_BY_ID = {component.id: component for component in COMPONENTS}


def get_component(component_id: str) -> Component:
    try:
        return _BY_ID[component_id]
    except KeyError:
        raise ComponentError(f"Unknown component: {component_id}") from None


# -- versions ---------------------------------------------------------------
def _version_in(text: str) -> str:
    match = re.search(r"\d+(?:\.\d+)+", text or "") or re.search(r"\bb?\d{3,}\b", text or "")
    return match.group(0).lstrip("b") if match else ""


def _run(command: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        stdin=subprocess.DEVNULL,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _uv_tool_versions() -> dict[str, str]:
    uv = find_uv()
    if not uv:
        return {}
    try:
        output = _run([uv, "tool", "list"], VERSION_TIMEOUT_S).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    return dict(re.findall(r"^(\S+) v(\S+)", output, re.MULTILINE))


#: Good answers of installed programs. Starting Blender only to read its version
#: takes seconds, and Settings asks every time it is opened.
_probes: dict[tuple[str, str, int, int], tuple[float, Any]] = {}
PROBE_TTL_S = 300.0


def _remembered(kind: str, path: str, ask: Callable[[], Any]) -> Any:
    """Ask a program once while its file stays the same; retry a bad answer."""
    try:
        stat = os.stat(path)
    except OSError:
        return ask()
    key = (kind, path, stat.st_mtime_ns, stat.st_size)
    known = _probes.get(key)
    if known and time.monotonic() - known[0] < PROBE_TTL_S:
        return known[1]
    answer = ask()
    if answer:
        _probes[key] = (time.monotonic(), answer)
    return answer


def _installed_version(component: Component, path: str, uv_tools: dict[str, str]) -> str:
    if component.uv_tool:
        return uv_tools.get(component.uv_tool, "")
    if not component.probe_version:
        return ""

    def ask() -> str:
        try:
            result = _run([path, *component.version_args], VERSION_TIMEOUT_S)
        except (OSError, subprocess.SubprocessError):
            return ""
        return _version_in(result.stdout) or _version_in(result.stderr)

    return _remembered("version", path, ask)


def _starts(path: str) -> bool:
    """Whether the program can start at all; an interrupted update breaks it."""

    def ask() -> bool:
        try:
            return _run([path, "--help"], 20).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    return _remembered("starts", path, ask)


def _version_key(value: str) -> tuple[int, ...]:
    numbers = [int(part) for part in re.findall(r"\d+", value)][:4]
    return tuple(numbers + [0] * (4 - len(numbers)))


def is_newer(latest: str, installed: str) -> bool:
    return bool(latest and installed) and _version_key(latest) > _version_key(installed)


def _http_json(url: str) -> Any:
    request = urllib.request.Request(
        url, headers={"Accept": "application/json", "User-Agent": "llmoptimiser"}
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read(8 * 1024 * 1024).decode("utf-8", errors="replace"))


def _latest_version(component: Component) -> str:
    if component.uv_tool:
        return str(_http_json(f"https://pypi.org/pypi/{component.uv_tool}/json")["info"]["version"])
    if component.npm:
        return str(_http_json(f"https://registry.npmjs.org/{component.npm}/latest")["version"])
    manager, command = _package_manager(component)
    if manager == "winget":
        shown = _run(
            [command, "show", "--id", component.winget, "-e", "--source", "winget",
             "--accept-source-agreements", "--disable-interactivity"],
            60,
        ).stdout
        # The label is translated on non-English Windows; the version line is
        # the first "label: value" line whose value starts like a version.
        for line in shown.splitlines():
            match = re.match(r"^\S[^:]*:\s*(b?\d[\w.+-]*)\s*$", line)
            if match:
                return match.group(1).lstrip("b")
    if manager == "brew":
        info = json.loads(_run([command, "info", "--json=v2", component.brew[-1]], 60).stdout)
        if info.get("casks"):
            return str(info["casks"][0]["version"]).split(",")[0]
        if info.get("formulae"):
            return str(info["formulae"][0]["versions"]["stable"])
    return ""


# -- installers -------------------------------------------------------------
def _package_manager(component: Component) -> tuple[str, str]:
    """Return ``(manager, executable)``, or ``("", "")`` when none applies."""
    if component.uv_tool:
        uv = find_uv()
        return ("uv", uv) if uv else ("", "")
    if component.npm:
        npm = _which("npm")
        return ("npm", npm) if npm else ("", "")
    if component.winget and sys.platform == "win32":
        winget = _which("winget")
        return ("winget", winget) if winget else ("", "")
    if component.brew and sys.platform == "darwin":
        brew = _which("brew")
        return ("brew", brew) if brew else ("", "")
    return "", ""


def build_command(component: Component, action: str) -> list[str] | None:
    """The exact argument list for ``install`` or ``update``."""
    if component.id == "uv" and action == "update":
        uv = find_uv()
        if uv and uv_manager(uv) != "winget":
            return _uv_update_command(uv)
    manager, exe = _package_manager(component)
    if manager == "uv":
        # Installing again also repairs a damaged copy; ``upgrade`` does not.
        extra = ["--reinstall", "--upgrade"] if action == "update" else []
        return [exe, "tool", "install", *extra, component.uv_tool]
    if manager == "npm":
        return [exe, "install", "-g", "--ignore-scripts", f"{component.npm}@latest"]
    if manager == "winget":
        return [
            exe, "install" if action == "install" else "upgrade",
            "--id", component.winget, "-e", "--source", "winget",
            "--accept-source-agreements", "--accept-package-agreements",
            "--disable-interactivity",
        ]
    if manager == "brew":
        return [exe, "install" if action == "install" else "upgrade", *component.brew]
    return None


def _manual_reason(component: Component) -> str:
    if component.uv_tool:
        return "Install uv first."
    if component.npm:
        return "Install Node.js first."
    return "Install it from its website, then choose its path if it is not found."


# -- status -----------------------------------------------------------------
@dataclass
class _State:
    lock: threading.Lock = field(default_factory=threading.Lock)
    latest: dict[str, str] = field(default_factory=dict)
    check_errors: dict[str, str] = field(default_factory=dict)
    job: dict[str, Any] | None = None


_state = _State()


def _describe(component: Component, uv_tools: dict[str, str]) -> dict[str, Any]:
    latest = _state.latest.get(component.id, "")
    entry: dict[str, Any] = {
        "id": component.id,
        "name": component.name,
        "purpose": component.purpose,
        "url": component.url,
        "latest": latest,
        "check_error": _state.check_errors.get(component.id, ""),
        "custom_path": "",
        "path_error": "",
        "can_set_path": bool(component.binaries),
    }
    if component.id == SELF_ID:
        from lm_optimizer import __version__

        update = is_newer(latest, __version__)
        return entry | {
            "installed": True, "path": "", "version": __version__, "update_available": update,
            "can_install": False, "can_update": update, "manual": "",
        }
    custom = stored_path(component.id) if component.binaries else ""
    path = component.find() if component.find else None
    version = _installed_version(component, path, uv_tools) if path else ""
    command = build_command(component, "update" if path else "install")
    managed = component.uv_tool in uv_tools if component.uv_tool else True
    return entry | {
        "installed": bool(path),
        "path": path or "",
        "version": version,
        "update_available": is_newer(latest, version),
        "custom_path": custom,
        "path_error": "The chosen file no longer exists." if custom and not Path(custom).is_file() else "",
        "can_install": bool(command) and not path,
        "can_update": bool(command and path and managed),
        "manual": "" if command or path else _manual_reason(component),
        "damaged": bool(path and component.id == "blender-mcp" and not _starts(path)),
    }


def list_components() -> dict[str, Any]:
    """Describe every component. Local only: no network access."""
    uv_tools = _uv_tool_versions()
    with ThreadPoolExecutor(max_workers=4) as pool:
        entries = list(pool.map(lambda item: _describe(item, uv_tools), COMPONENTS))
    return {"components": entries, "job": current_job()}


def check_updates() -> dict[str, Any]:
    """Ask each official source for its newest version, then describe all."""

    def fetch(component: Component) -> None:
        try:
            if component.id == SELF_ID:
                from lm_optimizer.services.updater import check_update

                info = check_update()
                latest, error = info.latest or "", info.error or ""
            else:
                latest, error = _latest_version(component), ""
        except Exception as exc:
            latest, error = "", f"Update check failed: {type(exc).__name__}"
        _state.latest[component.id] = latest
        _state.check_errors[component.id] = error

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(fetch, COMPONENTS))
    return list_components()


def set_custom_path(component_id: str, raw: str) -> None:
    """Save a user-chosen executable; an empty value returns to auto-detection."""
    component = get_component(component_id)
    if not component.binaries:
        raise ComponentError(f"{component.name} does not take a custom path.")
    text = (raw or "").strip().strip('"').strip()
    if not text:
        store_path(component_id, "")
        return
    if text.startswith(("\\\\", "//")):
        raise ComponentError("Network paths are not allowed. Choose a file on this computer.")
    path = Path(text).expanduser()
    if not path.is_absolute():
        raise ComponentError("Enter the full path to the program.")
    if path.suffix.lower() == ".app":
        path = path / "Contents" / "MacOS"
    if path.is_dir():
        names = [f"{name}{ext}" for name in component.binaries for ext in (".exe", ".cmd", "")]
        names += [name.capitalize() for name in component.binaries]
        inside = _first_file(*(path / name for name in names))
        if not inside:
            raise ComponentError(f"{component.name} was not found in that folder.")
        path = Path(inside)
    if not path.is_file():
        raise ComponentError("That file does not exist.")
    allowed = {".exe", ".cmd"} if sys.platform == "win32" else {""}
    stem = path.stem if path.suffix.lower() in {".exe", ".cmd"} else path.name
    if stem.lower() not in component.binaries or path.suffix.lower() not in allowed:
        raise ComponentError(f"That file is not {component.name}.")
    if sys.platform != "win32" and not os.access(path, os.X_OK):
        raise ComponentError("That file is not executable.")
    store_path(component_id, str(path))


# -- jobs -------------------------------------------------------------------
def current_job() -> dict[str, Any] | None:
    job = _state.job
    return dict(job) if job else None


def start_job(component_id: str, action: str) -> dict[str, Any]:
    """Start one install or update in the background; only one runs at a time."""
    if action not in {"install", "update"}:
        raise ComponentError("Unknown action.")
    component = get_component(component_id)
    command = None if component.id == SELF_ID else build_command(component, action)
    if component.id == SELF_ID and action == "install":
        raise ComponentError("LLMOptimiser is already installed.")
    if component.id != SELF_ID and not command:
        raise ComponentError(_manual_reason(component))
    with _state.lock:
        if _state.job and _state.job["status"] == "running":
            raise ComponentError(f"Wait until {_state.job['name']} is finished.")
        job: dict[str, Any] = {
            "component": component.id, "name": component.name, "action": action,
            "status": "running", "message": "", "log": "", "started": time.time(),
        }
        _state.job = job
    threading.Thread(target=_work, args=(job, command), daemon=True).start()
    return dict(job)


def _work(job: dict[str, Any], command: list[str] | None) -> None:
    try:
        if command is None:
            from lm_optimizer.services.updater import apply_update

            result = apply_update()
            ok = bool(result.get("success"))
            message = "Updated. Restart LLMOptimiser." if ok else str(result.get("reason", "Failed"))
        else:
            done = _run(command, INSTALL_TIMEOUT_S)
            job["log"] = (done.stdout + "\n" + done.stderr).strip()[-LOG_LIMIT:]
            up_to_date = "winget" in Path(command[0]).name.lower() and (
                done.returncode in _WINGET_UP_TO_DATE
            )
            ok = done.returncode == 0 or up_to_date
            combined = (done.stdout + "\n" + done.stderr).lower()
            if up_to_date:
                message = f"{job['name']} is already up to date."
            elif ok:
                message = f"{job['name']} is ready."
            elif "os error 32" in combined or "being used by another process" in combined:
                message = (
                    f"{job['name']} could not be updated because its file is in use. "
                    "Close the running program (or stop the MCP server using it) and try Update again."
                )
            else:
                message = f"The installer stopped with code {done.returncode}."
    except subprocess.TimeoutExpired:
        ok, message = False, "The installer took longer than 30 minutes and was stopped."
    except Exception as exc:
        ok, message = False, f"{type(exc).__name__}: {exc}"[:300]
    job["message"] = message
    job["status"] = "completed" if ok else "failed"
