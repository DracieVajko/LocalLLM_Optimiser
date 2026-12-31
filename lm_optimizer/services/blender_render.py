"""Deterministic harness render of a saved ``.blend``.

The preview gate compares pixels, so the render itself must not vary between
runs. This module runs Blender headless with a fixed engine, sample count,
resolution, frame and seed, then writes one PNG. It is used for the script
backend; the MCP backend applies the same fixed settings inside the live
session (see ``blender_mcp_agent._finalize_script``).
"""

from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from lm_optimizer.services.temp_files import temp_folder

#: Fixed render settings. Changing these invalidates the calibrated pixel
#: thresholds in ``png_stats``.
RENDER_WIDTH = 1280
RENDER_HEIGHT = 960
RENDER_SAMPLES = 32
RENDER_FRAME = 1

RENDER_SCRIPT = r'''
import sys

import bpy

argv = sys.argv
out = argv[argv.index("--") + 1] if "--" in argv else ""
if not out:
    print("HARNESS_RENDER_FAILED no output path")
    raise SystemExit(1)

scene = bpy.context.scene
available = [item.identifier for item in scene.render.bl_rna.properties["engine"].enum_items]
engine = next(
    (name for name in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE", "CYCLES") if name in available),
    available[0] if available else "",
)
if engine:
    scene.render.engine = engine

scene.render.resolution_x = __WIDTH__
scene.render.resolution_y = __HEIGHT__
scene.render.resolution_percentage = 100
scene.render.film_transparent = False
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGB"
scene.render.image_settings.color_depth = "8"
scene.render.use_file_extension = True
scene.frame_set(min(__FRAME__, int(scene.frame_end) or __FRAME__))

samples = __SAMPLES__
if engine.startswith("BLENDER_EEVEE"):
    try:
        scene.eevee.taa_render_samples = samples
    except AttributeError:
        pass
elif engine == "CYCLES":
    scene.cycles.samples = samples
    scene.cycles.seed = 0
    scene.cycles.use_denoising = True

scene.render.filepath = out
try:
    bpy.ops.render.render(write_still=True)
except Exception as exc:  # noqa: BLE001 - surface the reason to the caller
    print("HARNESS_RENDER_FAILED", repr(exc))
    raise SystemExit(1)
print("HARNESS_RENDER", scene.render.filepath, "engine=" + str(engine))
'''


@dataclass
class RenderOutcome:
    ok: bool
    path: Path
    engine: str
    duration_s: float
    detail: str


def render_blend(
    blend_path: Path,
    out_path: Path,
    *,
    width: int = RENDER_WIDTH,
    height: int = RENDER_HEIGHT,
    samples: int = RENDER_SAMPLES,
    frame: int = RENDER_FRAME,
    timeout_s: float = 240.0,
) -> RenderOutcome:
    """Render *blend_path* to *out_path* with fixed settings.

    The output file is removed first so a stale image can never be mistaken
    for a successful render.
    """
    from lm_optimizer.services.blender_locate import find_blender

    started = time.monotonic()
    out_path = Path(out_path)
    try:
        out_path.unlink(missing_ok=True)
    except OSError:
        pass

    exe = find_blender()
    if not exe:
        return RenderOutcome(False, out_path, "", 0.0, "blender not found")
    if not blend_path.exists() or not blend_path.is_file():
        return RenderOutcome(False, out_path, "", 0.0, "scene.blend missing")

    script_body = (
        RENDER_SCRIPT.replace("__WIDTH__", str(int(width)))
        .replace("__HEIGHT__", str(int(height)))
        .replace("__SAMPLES__", str(int(samples)))
        .replace("__FRAME__", str(int(frame)))
    )
    with temp_folder("render") as tmp:
        script_path = Path(tmp) / "render_preview.py"
        script_path.write_text(script_body, encoding="utf-8")
        try:
            proc = subprocess.run(
                [
                    exe,
                    "--background",
                    "--disable-autoexec",
                    # A harness render must not depend on the user's add-ons or
                    # startup file: one enabled add-on with a broken import
                    # ("No module named 'py_slvs'") used to crash the render.
                    "--factory-startup",
                    str(Path(blend_path).resolve()),
                    "--python",
                    str(script_path),
                    "--",
                    str(out_path.resolve()),
                ],
                capture_output=True,
                text=True,
                timeout=timeout_s,
                encoding="utf-8",
                errors="replace",
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            duration = time.monotonic() - started
            return RenderOutcome(
                False, out_path, "", duration, f"{type(exc).__name__}: {exc}"[:200]
            )

    duration = time.monotonic() - started
    engine = ""
    for line in (proc.stdout or "").splitlines():
        if line.startswith("HARNESS_RENDER "):
            parts = line.split("engine=")
            if len(parts) == 2:
                engine = parts[1].strip()
    ok = out_path.exists() and out_path.is_file() and out_path.stat().st_size > 0
    if ok:
        detail = (
            f"{width}x{height} samples={samples} frame={frame} "
            f"engine={engine or 'unknown'} size={out_path.stat().st_size}"
        )
    else:
        lines = (proc.stderr or proc.stdout or "no output").strip().splitlines()
        detail = (lines[-1] if lines else "render produced no file")[:200]
    return RenderOutcome(ok, out_path, engine, duration, detail)
