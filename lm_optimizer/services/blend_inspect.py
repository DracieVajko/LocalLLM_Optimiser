"""Inspect a saved .blend file without rendering it.

The city benchmark only produces ``scene.blend`` (no images). To score density
and structure we open the file in background Blender and print one JSON line
with object counts and the world-space bounding box.

The inspection script runs from a temporary directory, never from the sandbox
workdir, so it cannot pollute the text checks.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from lm_optimizer.services.temp_files import temp_folder

INSPECT_SCRIPT = r'''
import json
import sys

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector

meshes = [o for o in bpy.data.objects if o.type == "MESH"]
cameras = [o for o in bpy.data.objects if o.type == "CAMERA"]
lights = [o for o in bpy.data.objects if o.type == "LIGHT"]
vertices = sum(len(o.data.vertices) for o in meshes if o.data)

mins = [1e18, 1e18, 1e18]
maxs = [-1e18, -1e18, -1e18]
for obj in meshes:
    for corner in obj.bound_box:
        world = obj.matrix_world @ Vector(corner)
        for axis in range(3):
            mins[axis] = min(mins[axis], world[axis])
            maxs[axis] = max(maxs[axis], world[axis])

heights = [float(o.dimensions.z) for o in meshes]
wide = max(mins[0], mins[1])
size = [maxs[0] - mins[0], maxs[1] - mins[1], maxs[2] - mins[2]] if meshes else [0, 0, 0]

modifier_types = {}
for obj in bpy.data.objects:
    for mod in obj.modifiers:
        modifier_types[mod.type] = modifier_types.get(mod.type, 0) + 1
actions = list(bpy.data.actions)
keyframes = sum(len(fc.keyframe_points) for a in actions for fc in a.fcurves)
scene = bpy.context.scene

# How much of the scene the active camera actually sees. A structurally valid
# file whose camera points away renders an empty frame; projecting the mesh
# bounding boxes is deterministic and needs no render.
camera = scene.camera
meshes_in_view = 0
if camera is not None:
    for obj in meshes:
        try:
            corners = [obj.matrix_world @ Vector(corner) for corner in obj.bound_box]
            for corner in corners:
                projected = world_to_camera_view(scene, camera, corner)
                if (
                    projected.z > 0.0
                    and 0.0 <= projected.x <= 1.0
                    and 0.0 <= projected.y <= 1.0
                ):
                    meshes_in_view += 1
                    break
        except (TypeError, ValueError, AttributeError):
            continue
mesh_visible_ratio = (meshes_in_view / len(meshes)) if meshes else 0.0

payload = {
    "objects": len(bpy.data.objects),
    "meshes": len(meshes),
    "cameras": len(cameras),
    # A camera object that is not the scene camera cannot render anything.
    "camera_active": camera is not None,
    "lights": len(lights),
    "vertices": vertices,
    "size": [round(value, 2) for value in size],
    "height_max": round(max(heights), 2) if heights else 0.0,
    "height_min": round(min(heights), 2) if heights else 0.0,
    "tall_objects": sum(1 for h in heights if h >= 15.0),
    "materials": len(bpy.data.materials),
    "images": len(bpy.data.images),
    "modifiers": sum(modifier_types.values()),
    "modifier_types": modifier_types,
    "collections": [c.name for c in bpy.data.collections],
    "actions": len(actions),
    "keyframes": keyframes,
    "frame_start": int(scene.frame_start),
    "frame_end": int(scene.frame_end),
    "fps": int(scene.render.fps),
    "armatures": sum(1 for o in bpy.data.objects if o.type == "ARMATURE"),
    "meshes_in_view": meshes_in_view,
    "mesh_visible_ratio": round(mesh_visible_ratio, 3),
}
print("BLEND_JSON " + json.dumps(payload))
'''


@dataclass
class BlendStats:
    objects: int = 0
    meshes: int = 0
    cameras: int = 0
    #: Whether ``scene.camera`` is set (an unset camera cannot render).
    camera_active: bool = False
    lights: int = 0
    vertices: int = 0
    size: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])
    height_max: float = 0.0
    height_min: float = 0.0
    tall_objects: int = 0
    # Scene architecture and animation, for the Blender benchmark validators.
    materials: int = 0
    images: int = 0
    modifiers: int = 0
    modifier_types: dict[str, int] = field(default_factory=dict)
    collections: list[str] = field(default_factory=list)
    actions: int = 0
    keyframes: int = 0
    frame_start: int = 0
    frame_end: int = 0
    fps: int = 0
    armatures: int = 0
    #: Meshes whose bounding box projects inside the active camera frame.
    meshes_in_view: int = 0
    mesh_visible_ratio: float = 0.0
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error and self.meshes > 0

    def as_dict(self) -> dict[str, object]:
        return {
            "objects": self.objects,
            "meshes": self.meshes,
            "cameras": self.cameras,
            "lights": self.lights,
            "vertices": self.vertices,
            "size": self.size,
            "height_max": self.height_max,
            "height_min": self.height_min,
            "tall_objects": self.tall_objects,
            "materials": self.materials,
            "images": self.images,
            "modifiers": self.modifiers,
            "modifier_types": self.modifier_types,
            "collections": self.collections,
            "actions": self.actions,
            "keyframes": self.keyframes,
            "frame_start": self.frame_start,
            "frame_end": self.frame_end,
            "fps": self.fps,
            "armatures": self.armatures,
            "meshes_in_view": self.meshes_in_view,
            "mesh_visible_ratio": self.mesh_visible_ratio,
            "error": self.error,
        }


def _blender_exe() -> str | None:
    # Use the shared locator: Blender is rarely on PATH on Windows (Program
    # Files / registry installs), and render_blend already resolves it there.
    from lm_optimizer.services.blender_locate import find_blender

    return find_blender()


def inspect_blend(blend_path: Path, *, timeout_s: float = 120.0) -> BlendStats:
    """Open *blend_path* in background Blender and return its statistics."""
    blender = _blender_exe()
    if blender is None:
        return BlendStats(error="blender not on PATH")
    if not blend_path.exists() or blend_path.stat().st_size == 0:
        return BlendStats(error="scene.blend missing")

    with temp_folder("inspect") as tmp:
        script = Path(tmp) / "inspect.py"
        script.write_text(INSPECT_SCRIPT, encoding="utf-8")
        env = dict(os.environ)
        try:
            proc = subprocess.run(
                [
                    blender,
                    "--background",
                    # Deterministic inspect: ignore the user's add-ons/prefs.
                    "--factory-startup",
                    # Never run Python embedded in a model-generated .blend.
                    "--disable-autoexec",
                    str(blend_path.resolve()),
                    "--python",
                    str(script),
                ],
                capture_output=True,
                text=True,
                timeout=timeout_s,
                encoding="utf-8",
                errors="replace",
                env=env,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return BlendStats(error=f"{type(exc).__name__}: {exc}"[:200])

    for line in (proc.stdout or "").splitlines():
        if line.startswith("BLEND_JSON "):
            try:
                payload = json.loads(line[len("BLEND_JSON ") :])
            except json.JSONDecodeError:
                continue
            return BlendStats(**payload)
    detail = (proc.stderr or proc.stdout or "no output").strip().splitlines()
    return BlendStats(error=(detail[-1] if detail else "inspection produced no data")[:200])
