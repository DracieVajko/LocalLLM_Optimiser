"""Text-to-CAD and build123d script execution helpers.

Ported from LensWright's working ``cad_tools.py``: one prompt -> build123d
script -> mesh artifact (GLB/STL/STEP/OBJ), with the model script executed in
its own process and the finished ``part`` exported by the harness.

Two runtimes are supported, in this order:

1. the ``cad`` CLI (``uv tool install cad --python 3.13`` / text-to-cad) which
   ships build123d in its own environment - it runs locally without a server;
2. a direct ``build123d`` import in the current Python interpreter, when
   installed (``requirements-cad.txt``).

Without either runtime the caller gets an honest unavailable reason instead of
a scored zero.
"""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from lm_optimizer.paths import which

# build123d exporters we can write, mapped to file extensions.
FORMATS = {
    "glb": ".glb",
    "stl": ".stl",
    "step": ".step",
    "obj": ".obj",
}

SCRIPT_PROMPT = """You write build123d (Python CAD) scripts.

Rules:
- Use millimetres.
- Define the final result in a variable named `part` (a build123d Shape).
- Only import from build123d and the standard library (math).
- Never write files or run commands; the caller exports the model.
- Keep it parametric with named dimensions at the top.

User request: {prompt}

Return ONLY the Python script, no explanation."""


def find_cad_cli() -> str | None:
    """Locate the text-to-cad ``cad`` CLI without starting its server."""
    from lm_optimizer.services.component_paths import configured_path

    explicit = configured_path("cad") or os.environ.get("CAD_CLI", "").strip()
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    for name in ("cad", "cad.exe"):
        found = which(name)
        if found:
            candidates.append(found)
    home = Path.home()
    candidates.extend(
        [
            str(home / ".local" / "bin" / "cad"),
            str(home / ".local" / "bin" / "cad.exe"),
        ]
    )
    for raw in candidates:
        path = Path(raw).expanduser()
        if path.is_file():
            return str(path)
    return None


def _has_build123d() -> bool:
    try:
        return importlib.util.find_spec("build123d") is not None
    except (ImportError, ValueError):
        return False


def runtime_error() -> str | None:
    """None when the CAD stack is usable, otherwise a user-facing reason."""
    if find_cad_cli() or _has_build123d():
        return None
    return (
        "CAD runtime unavailable: install the text-to-cad CLI "
        "(`uv tool install cad --python 3.13`) or the optional build123d stack "
        "(`pip install -r requirements-cad.txt`)."
    )


def build_prompt(user_prompt: str) -> str:
    return SCRIPT_PROMPT.format(prompt=user_prompt.strip())


_FENCE = re.compile(r"```(?:python)?\s*(.*?)```", re.DOTALL)


def extract_code(reply: str) -> str | None:
    """Pull a build123d script out of an LLM reply; None when it is not one."""
    match = _FENCE.search(reply or "")
    code = (match.group(1) if match else (reply or "")).strip()
    if not code or "part" not in code:
        return None
    return code


_WRAPPER = """
import os, sys
model_path = {model_path!r}
ns = {{"__name__": "__main__", "__file__": model_path}}
source = {code!r}
exec(compile(source, model_path or "<model>", "exec"), ns)
part = ns.get("part")
out, fmt = {out!r}, {fmt!r}
if part is None:
    if os.path.isfile(out) and os.path.getsize(out) > 0:
        print("OK (script exported the artifact itself)")
        raise SystemExit(0)
    raise SystemExit("the script did not define `part` and wrote no output")
from build123d import export_gltf, export_obj, export_step, export_stl
if fmt == "glb":
    export_gltf(part, out)
elif fmt == "stl":
    export_stl(part, out)
elif fmt == "step":
    export_step(part, out)
elif fmt == "obj":
    export_obj(part, out)
else:
    raise SystemExit("unsupported format: " + fmt)
if not os.path.isfile(out) or os.path.getsize(out) <= 0:
    raise SystemExit("export produced no file: " + out)
print("OK")
"""

_PEP723_HEADER = (
    "# /// script\n"
    '# dependencies = ["cad[build123d]"]\n'
    "# ///\n"
)


@dataclass
class CadRunResult:
    ok: bool
    exit_code: int | None
    stdout: str
    stderr: str
    duration_s: float
    error: str
    runner: str


def _wrapper_source(code: str, out: Path, fmt: str, model_path: str = "") -> str:
    return _WRAPPER.format(
        code=code,
        out=str(out),
        fmt=fmt,
        model_path=model_path or "<model>",
    )


def _tail(value: str, limit: int = 4000) -> str:
    value = value or ""
    return value[-limit:]


def run_script_detailed(
    code: str,
    out: Path,
    fmt: str = "stl",
    timeout: int = 300,
    *,
    cwd: Path | None = None,
    model_path: str = "",
) -> CadRunResult:
    """Execute one build123d script in its own process and export ``out``.

    Prefers the ``cad`` CLI when present (so build123d lives in the CLI's own
    environment, exactly like LensWright), falling back to the current
    interpreter when build123d is importable there.
    """
    started = time.perf_counter()
    out = Path(out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    workdir = Path(cwd).resolve() if cwd else out.parent
    workdir.mkdir(parents=True, exist_ok=True)
    fmt = (fmt or "stl").strip().lower().lstrip(".")
    if fmt not in FORMATS:
        return CadRunResult(
            False,
            None,
            "",
            "",
            0.0,
            f"unsupported CAD format: {fmt}; supported: {', '.join(sorted(FORMATS))}",
            "",
        )
    wrapper = _wrapper_source(code, out, fmt, model_path=model_path)
    cad_cli = find_cad_cli()
    if cad_cli:
        command = [cad_cli, "run"]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            script_path = Path(tmp) / "cad_model.py"
            script_path.write_text(_PEP723_HEADER + wrapper, encoding="utf-8")
            command.append(str(script_path))
            runner = "cad-cli"
            return _run_process(command, workdir, timeout, started, runner)
    if _has_build123d():
        command = [sys.executable, "-c", wrapper]
        return _run_process(command, workdir, timeout, started, "build123d")
    reason = runtime_error() or "CAD runtime unavailable"
    return CadRunResult(False, None, "", "", 0.0, reason, "")


def _run_process(
    command: list[str],
    workdir: Path,
    timeout: int,
    started: float,
    runner: str,
) -> CadRunResult:
    try:
        proc = subprocess.run(
            command,
            cwd=str(workdir),
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            encoding="utf-8",
        )
    except subprocess.TimeoutExpired:
        return CadRunResult(
            False,
            None,
            "",
            "",
            round(time.perf_counter() - started, 3),
            f"CAD script timed out after {timeout}s",
            runner,
        )
    except OSError as exc:
        return CadRunResult(
            False,
            None,
            "",
            "",
            round(time.perf_counter() - started, 3),
            f"CAD runner failed: {type(exc).__name__}: {exc}"[:300],
            runner,
        )
    duration = round(time.perf_counter() - started, 3)
    stdout = _tail(proc.stdout or "")
    stderr = _tail(proc.stderr or "")
    ok = proc.returncode == 0
    error = ""
    if not ok:
        detail = (stderr or stdout or "").strip().splitlines()
        error = (detail[-1] if detail else f"CAD script exited with code {proc.returncode}")[:400]
    return CadRunResult(ok, proc.returncode, stdout, stderr, duration, error, runner)


def run_script(
    code: str,
    out: Path,
    fmt: str = "stl",
    timeout: int = 300,
) -> tuple[bool, str]:
    """Execute the model script in a separate process and export ``out``."""
    result = run_script_detailed(code, out, fmt=fmt, timeout=timeout)
    detail = ((result.stdout or "") + (result.stderr or "")).strip()[-1500:]
    if result.error and result.error not in detail:
        detail = (detail + "\n" + result.error).strip()[-1500:]
    if result.ok and (not Path(out).is_file() or Path(out).stat().st_size == 0):
        return False, f"export produced no file: {out}"
    return result.ok, detail


def run_model_script(
    model_path: Path,
    workdir: Path,
    *,
    out_name: str = "part.stl",
    fmt: str = "stl",
    timeout: int = 300,
) -> CadRunResult:
    """Run a generated ``model.py`` and export its ``part`` to the workdir."""
    path = Path(model_path)
    try:
        code = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return CadRunResult(
            False,
            None,
            "",
            "",
            0.0,
            f"could not read model script: {exc}"[:300],
            "",
        )
    return run_script_detailed(
        code,
        Path(workdir) / out_name,
        fmt=fmt,
        timeout=timeout,
        cwd=Path(workdir),
        model_path=str(path.resolve()),
    )
