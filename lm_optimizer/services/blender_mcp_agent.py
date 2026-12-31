"""MCP-first Blender execution loop.

The model drives a *live* Blender session through the BlenderMCP add-on: each
turn it answers with one JSON tool call, the harness executes it through MCP
and feeds the result back. No Python script is generated and run by the CLI in
this mode - the tool calls are the execution.

The model gets these tools:

* ``get_scene_info`` - inspect the live scene (objects, types, counts).
* ``execute_code`` - run Python inside the live Blender session (the add-on's
  real MCP operation). This is how it creates geometry, materials, lights,
  cameras, saves and renders.
* ``finish`` - declare the scene complete.

The harness then snapshots the scene (``scene.blend``) and renders a
``preview.png`` through the same MCP connection, so independent validation can
run even when the model forgot to save. The snapshot/validation is logged as a
harness step and is not counted as a model tool call or a capability score.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lm_optimizer.logging_config import get_logger
from lm_optimizer.services.blender_mcp_client import BlenderMCPClient, MCPReply
from lm_optimizer.services.blender_render import (
    RENDER_FRAME,
    RENDER_HEIGHT,
    RENDER_SAMPLES,
    RENDER_WIDTH,
)
from lm_optimizer.services.skills import read_skill, skill_index_text

logger = get_logger(__name__)

#: Upper bound for one turn's tool result kept in the transcript.
RESULT_TRUNCATE = 3500
#: Number of recent exchanges kept in the prompt transcript.
MAX_EXCHANGES = 8

#: Tools offered by mcp-for-blender that work offline against the live session.
LOCAL_MCP_TOOLS = ("get_addon_status", "look")
#: Tools that need network access (asset libraries / generators).
NETWORK_MCP_TOOLS = (
    "search_assets",
    "import_asset",
    "generate_3d",
    "generate_gaussian_world",
    "generate_image",
    "generate_video",
)
#: Harness-local skill tools (they read the bundled skills library).
SKILL_TOOLS = ("list_skills", "read_skill")

#: Arguments copied from a model action for each mcp-for-blender tool.
_TOOL_ARG_KEYS: dict[str, tuple[str, ...]] = {
    "get_scene_info": ("fields", "query", "root", "limit"),
    "look": (
        "mode",
        "shading",
        "target",
        "views",
        "distance",
        "frames",
        "frame_count",
        "view",
        "image",
        "max_size",
    ),
    "search_assets": (
        "source",
        "query",
        "asset_type",
        "category",
        "attributes",
        "min_size_m",
        "licence",
        "animated",
        "limit",
        "previews",
    ),
    "import_asset": (
        "source",
        "id",
        "asset_type",
        "target_size",
        "apply_to",
        "resolution",
        "file_format",
    ),
    "generate_3d": (
        "prompt",
        "image",
        "name",
        "provider",
        "quality",
        "bbox_condition",
        "pose_mode",
        "job",
        "wait_seconds",
    ),
    "generate_gaussian_world": ("prompt", "image", "name", "resolution", "job", "wait_seconds"),
    "generate_image": ("prompt", "images", "frame", "name", "aspect_ratio", "job", "wait_seconds"),
    "generate_video": (
        "prompt",
        "references",
        "frame_start",
        "frame_end",
        "resolution",
        "name",
        "job",
        "wait_seconds",
    ),
}

#: Code that wipes every object/mesh in the scene. Once the model has built
#: something, a "start over" block destroys its own work (Qwen4 windmill run,
#: 2026-12-10: a finished tower, cap, blades, door, camera and light were
#: deleted by the model's own reset block at turn 16). The harness refuses the
#: block instead of executing it and tells the model what is still there.
_MASS_DELETE_PATTERNS = (
    re.compile(
        r"bpy\.ops\.object\.select_all\s*\([^)]*\)[\s\S]{0,300}?"
        r"bpy\.ops\.object\.delete\s*\("
    ),
    re.compile(
        r"for\s+\w+\s+in\s+(?:list\s*\(\s*)?bpy\.data\.objects\b"
        r"[\s\S]{0,300}?bpy\.data\.objects\.remove\s*\("
    ),
    re.compile(
        r"for\s+\w+\s+in\s+(?:list\s*\(\s*)?(?:bpy\.context\.)?scene\.objects\b"
        r"[\s\S]{0,300}?bpy\.data\.objects\.remove\s*\("
    ),
    re.compile(
        r"(?:list\s*\(\s*bpy\.data\.objects\s*\)|scene\.objects)"
        r"[\s\S]{0,200}?bpy\.data\.objects\.remove\s*\("
    ),
    re.compile(
        r"bpy\.data\.objects\.remove\s*\([\s\S]{0,200}?"
        r"(?:list\s*\(\s*bpy\.data\.objects\s*\)|scene\.objects)"
    ),
    re.compile(
        r"bpy\.context\.selected_objects[\s\S]{0,200}?bpy\.data\.objects\.remove\s*\("
    ),
    re.compile(
        r"bpy\.data\.objects\.remove\s*\([\s\S]{0,200}?bpy\.context\.selected_objects"
    ),
    re.compile(
        r"for\s+\w+\s+in\s+(?:list\s*\(\s*)?bpy\.data\.meshes\b"
        r"[\s\S]{0,300}?bpy\.data\.meshes\.remove\s*\("
    ),
    re.compile(
        r"for\s+\w+\s+in\s+(?:list\s*\(\s*)?bpy\.data\.(?:materials|collections)\b"
        r"[\s\S]{0,300}?bpy\.data\.(?:materials|collections)\.remove\s*\("
    ),
    re.compile(r"bpy\.data\.batch_remove\s*\("),
    re.compile(r"bpy\.ops\.wm\.read_(?:factory_settings|homefile)\s*\("),
)


def mass_deletion_reason(code: str) -> str:
    """Return the scene-wide deletion found in *code*, or ``""`` if none.

    Only wipes are flagged: removing one object by name (for example a failed
    camera attempt) stays allowed.
    """
    for pattern in _MASS_DELETE_PATTERNS:
        match = pattern.search(code)
        if match:
            return match.group(0)[:80].replace("\n", " ")
    return ""


def _code_fingerprint(code: str) -> str:
    """Fingerprint ignoring comments, blank lines and whitespace.

    Weak models replay a block with cosmetic edits; the exact-hash guard missed
    four near-identical scene-clearing blocks in the windmill run.
    """
    stripped = re.sub(r"#[^\n]*", "", code)
    stripped = re.sub(r"\s+", "", stripped)
    return hashlib.sha256(stripped.encode("utf-8")).hexdigest()


@dataclass
class MCPCall:
    """One tool call made against the live Blender session."""

    tool: str
    ok: bool
    duration_s: float = 0.0
    error: str = ""
    code_chars: int = 0
    result_chars: int = 0
    harness: bool = False
    #: First characters of the code the model ran, for a post-mortem.
    code_preview: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "ok": self.ok,
            "duration_s": round(self.duration_s, 3),
            "error": self.error,
            "code_chars": self.code_chars,
            "result_chars": self.result_chars,
            "harness": self.harness,
            "code_preview": self.code_preview,
        }


@dataclass
class MCPResult:
    """What happened during one MCP session."""

    connected: bool = False
    connection_status: str = ""
    turns: int = 0
    tool_calls: list[MCPCall] = field(default_factory=list)
    tool_call_errors: int = 0
    output: str = ""
    thinking: str = ""
    stats: dict[str, Any] = field(default_factory=dict)
    #: Token totals summed over every turn (the last turn's throughput is kept
    #: separately in ``stats`` because tok/s is a per-generation measure).
    prompt_tokens_total: int = 0
    completion_tokens_total: int = 0
    generate_s: float = 0.0
    save_ok: bool = False
    render_ok: bool = False
    render_s: float = 0.0
    error: str = ""
    scene_info: dict[str, Any] = field(default_factory=dict)

    @property
    def tool_call_count(self) -> int:
        return sum(1 for call in self.tool_calls if not call.harness)

    def as_dict(self) -> dict[str, Any]:
        return {
            "connected": self.connected,
            "connection_status": self.connection_status,
            "execution_backend": "mcp",
            "turns": self.turns,
            "tool_call_count": self.tool_call_count,
            "tool_call_errors": self.tool_call_errors,
            "prompt_tokens_total": self.prompt_tokens_total,
            "completion_tokens_total": self.completion_tokens_total,
            "generate_s": round(self.generate_s, 2),
            "save_ok": self.save_ok,
            "render_ok": self.render_ok,
            "render_s": round(self.render_s, 2),
            "error": self.error,
            "calls": [call.as_dict() for call in self.tool_calls],
        }


_FENCE_RE = re.compile(r"```(?:json|python)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_PY_FENCE_RE = re.compile(r"```(?:python|py)\s+(.*?)```", re.DOTALL | re.IGNORECASE)
_CODE_FIELD_RE = re.compile(r'"code"\s*:\s*"', re.DOTALL)


def _extract_code_from_bad_json(text: str) -> str:
    """Recover a ``"code"`` string when the model emitted raw newlines.

    Strict JSON forbids literal newlines inside strings, and small models break
    that constantly. The code between ``"code": "`` and the final ``"}`` is
    still useful, so decode what we can instead of dropping the turn.
    """
    match = _CODE_FIELD_RE.search(text)
    if not match:
        return ""
    rest = text[match.end() :]
    end = rest.rfind('"}')
    if end >= 0:
        rest = rest[:end]
    else:
        end = rest.rfind('"')
        if end >= 0:
            rest = rest[:end]
    # Undo the JSON escapes that do survive, leave literal newlines intact.
    return (
        rest.replace("\\n", "\n")
        .replace("\\t", "\t")
        .replace('\\"', '"')
        .replace("\\\\", "\\")
    ).strip()


def parse_action(text: str) -> dict[str, Any] | None:
    """Turn one model reply into a tool action, tolerating small-model noise."""
    raw = (text or "").strip()
    if not raw:
        return None

    candidates: list[str] = [raw]
    for match in _FENCE_RE.finditer(raw):
        candidates.append(match.group(1).strip())

    for candidate in candidates:
        try:
            obj = json.loads(candidate)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(obj, dict):
            return obj

    # Lenient recovery: a tool name plus code.
    lowered = raw.lower()
    code = _extract_code_from_bad_json(raw)
    if not code:
        fence = _PY_FENCE_RE.search(raw)
        if fence:
            code = fence.group(1).strip()
    if code:
        return {"tool": "execute_code", "code": code}
    if "get_scene_info" in lowered or "scene_info" in lowered:
        return {"tool": "get_scene_info"}
    if re.search(r"\b(finish|done|complete)\b", lowered) and len(raw) < 400:
        return {"tool": "finish"}
    return None


def _tool_name(action: dict[str, Any]) -> str:
    name = action.get("tool") or action.get("action") or action.get("name") or ""
    name = str(name).strip().lower().replace("-", "_")
    aliases = {
        "execute_blender_code": "execute_code",
        "execute": "execute_code",
        "run_code": "execute_code",
        "python": "execute_code",
        "scene_info": "get_scene_info",
        "inspect": "get_scene_info",
        "done": "finish",
        "complete": "finish",
        "list_skill": "list_skills",
        "use_skill": "read_skill",
        "load_skill": "read_skill",
        "get_skill": "read_skill",
        "viewport": "look",
        "screenshot": "look",
    }
    return aliases.get(name, name)


def _action_code(action: dict[str, Any]) -> str:
    code = action.get("code") or action.get("python") or ""
    if not code:
        arguments = action.get("arguments") or action.get("params") or {}
        if isinstance(arguments, dict):
            code = arguments.get("code") or arguments.get("python") or ""
    return str(code or "")


def _as_main_program(code: str) -> str:
    """Run main-guarded code as a program inside the MCP exec namespace.

    ``execute_code`` runs the source with ``__name__`` set to something other
    than ``'__main__'``, so a script ending in ``if __name__ == '__main__':``
    would silently do nothing. Wrapping it in an explicit namespace makes that
    guard fire; code without a guard is sent unchanged.
    """
    if "__main__" not in code:
        return code
    return (
        f"exec(compile({code!r}, '<model_output>', 'exec'), "
        "{'__name__': '__main__'})"
    )


def _tool_arguments(action: dict[str, Any], tool: str) -> dict[str, Any]:
    """Collect the arguments for *tool* from a model action."""
    nested = action.get("arguments") or action.get("params")
    args: dict[str, Any] = dict(nested) if isinstance(nested, dict) else {}
    for key in _TOOL_ARG_KEYS.get(tool, ()):
        if key not in args and action.get(key) is not None:
            args[key] = action[key]
    if tool in ("execute_blender_code", "execute_code"):
        args.setdefault("code", _action_code(action))
    return args


def _bridge_call(mcp: Any, tool: str, args: dict[str, Any], timeout: float) -> MCPReply:
    """Call one tool through the bridge, falling back to the classic methods."""
    call_tool = getattr(mcp, "call_tool", None)
    if callable(call_tool):
        reply = call_tool(tool, args, timeout=timeout)
        if isinstance(reply, MCPReply):
            return reply
    if tool in ("execute_blender_code", "execute_code"):
        return mcp.execute_code(str(args.get("code") or ""), timeout=timeout)
    if tool == "get_scene_info":
        return mcp.get_scene_info(timeout=timeout)
    return MCPReply(
        ok=False,
        status="unsupported",
        error=f"tool {tool!r} is not supported by the active Blender bridge",
    )


def _summarise_result(reply: Any, limit: int = RESULT_TRUNCATE) -> str:
    if reply.result is not None:
        result = reply.result
        if isinstance(result, dict) and isinstance(result.get("text"), str) and "result" not in result:
            text = result["text"]
            if result.get("images"):
                files = result.get("image_files") or []
                text += f"\n[IMAGE returned: {result['images']} image(s)" + (
                    f" saved at {', '.join(files)}" if files else ""
                ) + "]"
        else:
            try:
                text = json.dumps(result, ensure_ascii=False)
            except (TypeError, ValueError):
                text = str(result)
    else:
        text = reply.message or reply.error or reply.status
    if len(text) > limit:
        text = text[:limit] + f"\n... [{len(text) - limit} chars truncated]"
    return text


async def _call_generate(generate, feedback: str) -> Any:
    produced = generate(feedback)
    if inspect.isawaitable(produced):
        produced = await produced
    return produced


#: Empty the live scene before a run so it is not scored against leftovers.
_RESET_SCENE_CODE = (
    "import bpy\n"
    "bpy.ops.object.select_all(action='SELECT')\n"
    "bpy.ops.object.delete(use_global=False)\n"
    "for coll in list(bpy.data.collections):\n"
    "    bpy.data.collections.remove(coll)\n"
    "for block in (bpy.data.meshes, bpy.data.materials, bpy.data.cameras, bpy.data.lights):\n"
    "    for item in list(block):\n"
    "        block.remove(item)\n"
    "print('MCP_RESET objects=' + str(len(bpy.data.objects)))\n"
)


#: Compact ground truth appended to every code result. Print one JSON line
#: so the harness can both show it and act on it (the finish guard).
_SCENE_SUMMARY_CODE = (
    "import bpy, json\n"
    "types = {}\n"
    "for o in bpy.data.objects:\n"
    "    types[o.type] = types.get(o.type, 0) + 1\n"
    "from mathutils import Vector\n"
    "from bpy_extras.object_utils import world_to_camera_view\n"
    "meshes = [o for o in bpy.data.objects if o.type == 'MESH']\n"
    "empty_meshes = sum(1 for o in meshes if len(o.data.vertices) == 0)\n"
    "lo = [float('inf')] * 3\n"
    "hi = [float('-inf')] * 3\n"
    "for o in meshes:\n"
    "    for corner in o.bound_box:\n"
    "        w = o.matrix_world @ Vector(corner)\n"
    "        for i in range(3):\n"
    "            lo[i] = min(lo[i], w[i])\n"
    "            hi[i] = max(hi[i], w[i])\n"
    "size = [round(hi[i] - lo[i], 1) if hi[i] > lo[i] else 0.0 for i in range(3)]\n"
    "cam = bpy.context.scene.camera\n"
    "visible = 0\n"
    "if cam:\n"
    "    for o in meshes:\n"
    "        for corner in o.bound_box:\n"
    "            p = world_to_camera_view(bpy.context.scene, cam, o.matrix_world @ Vector(corner))\n"
    "            if p.z > 0 and 0 <= p.x <= 1 and 0 <= p.y <= 1:\n"
    "                visible += 1\n"
    "                break\n"
    "print('SCENE_JSON' + json.dumps({\n"
    "    'objects': dict(sorted(types.items())),\n"
    "    'meshes': len(meshes),\n"
    "    'empty_meshes': empty_meshes,\n"
    "    'cameras': types.get('CAMERA', 0),\n"
    "    'lights': types.get('LIGHT', 0),\n"
    "    'bbox_size': size,\n"
    "    'camera_visible': visible,\n"
    "    'empty_collections': sorted(c.name for c in bpy.data.collections if not c.all_objects),\n"
    "    'materials': len(bpy.data.materials),\n"
    "    'mesh_names': sorted(o.name for o in meshes)[:20],\n"
    "}))\n"
)


def _scene_state(mcp: Any, timeout: float) -> tuple[dict, MCPCall, str]:
    """Ask the live session what exists now; never counts as a model call."""
    reply = mcp.execute_code(_SCENE_SUMMARY_CODE, timeout=timeout)
    call = MCPCall(
        tool="scene_summary",
        ok=reply.ok,
        duration_s=reply.duration_s,
        error=reply.error,
        code_chars=len(_SCENE_SUMMARY_CODE),
        result_chars=reply.result_chars,
        harness=True,
    )
    state: dict = {}
    text = ""
    if isinstance(reply.result, dict):
        text = str(reply.result.get("result") or "")
    for line in text.splitlines():
        if line.startswith("SCENE_JSON"):
            try:
                parsed = json.loads(line[len("SCENE_JSON") :])
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                state = parsed
    summary = (
        f"objects={state.get('objects')} meshes={state.get('meshes')} "
        f"(empty meshes={state.get('empty_meshes')}) "
        f"cameras={state.get('cameras')} lights={state.get('lights')} "
        f"bbox={state.get('bbox_size')} "
        f"camera_sees={state.get('camera_visible')}/{state.get('meshes')} "
        f"empty_collections={state.get('empty_collections')} "
        f"materials={state.get('materials')}"
        if state
        else (reply.error or "scene summary unavailable")
    )
    return state, call, summary


def _finalize_script(scene_path: Path, preview_path: Path) -> str:
    """Python executed through MCP to snapshot the scene and render a preview.

    The render settings match ``blender_render`` exactly, so the calibrated
    pixel gate sees the same frame regardless of the execution backend.
    """
    return (
        "import bpy, os\n"
        f"target = {str(scene_path)!r}\n"
        "os.makedirs(os.path.dirname(target), exist_ok=True)\n"
        "try:\n"
        "    bpy.ops.wm.save_as_mainfile(filepath=target, copy=True)\n"
        "    print('MCP_SAVED', target)\n"
        "except Exception as exc:\n"
        "    print('MCP_SAVE_FAILED', repr(exc))\n"
        "scene = bpy.context.scene\n"
        "available = [i.identifier for i in scene.render.bl_rna.properties['engine'].enum_items]\n"
        "engine = next((n for n in ('BLENDER_EEVEE_NEXT', 'BLENDER_EEVEE', 'CYCLES') if n in available), available[0] if available else '')\n"
        "if engine:\n"
        "    scene.render.engine = engine\n"
        f"scene.render.resolution_x = {RENDER_WIDTH}\n"
        f"scene.render.resolution_y = {RENDER_HEIGHT}\n"
        "scene.render.resolution_percentage = 100\n"
        "scene.render.film_transparent = False\n"
        "scene.render.image_settings.file_format = 'PNG'\n"
        "scene.render.image_settings.color_mode = 'RGB'\n"
        "scene.render.image_settings.color_depth = '8'\n"
        f"scene.frame_set(min({RENDER_FRAME}, int(scene.frame_end) or {RENDER_FRAME}))\n"
        f"if str(engine).startswith('BLENDER_EEVEE'):\n"
        "    try:\n"
        f"        scene.eevee.taa_render_samples = {RENDER_SAMPLES}\n"
        "    except AttributeError:\n"
        "        pass\n"
        "elif engine == 'CYCLES':\n"
        f"    scene.cycles.samples = {RENDER_SAMPLES}\n"
        "    scene.cycles.seed = 0\n"
        f"scene.render.filepath = {str(preview_path)!r}\n"
        "try:\n"
        "    bpy.ops.render.render(write_still=True)\n"
        "    print('MCP_RENDERED', scene.render.filepath, 'engine=' + str(engine))\n"
        "except Exception as exc:\n"
        "    print('MCP_RENDER_FAILED', repr(exc))\n"
    )


async def run_mcp_session(
    *,
    generate,
    workdir: Path,
    max_turns: int = 20,
    timeout_s: float = 900.0,
    client: Any = None,
    host: str = "",
    port: int | None = None,
    allow_network_tools: bool = False,
    enable_skills: bool = True,
) -> MCPResult:
    """Drive the live Blender session with the model's tool calls.

    ``generate(feedback)`` is the same single-turn model callable the script
    backend uses; the feedback string carries the tool transcript. The task
    prompt (including the MCP protocol instructions) is appended by the caller.
    """
    result = MCPResult()
    mcp = client or BlenderMCPClient(host=host, port=port)
    workdir.mkdir(parents=True, exist_ok=True)

    probe = mcp.probe()
    result.connection_status = probe.status
    if not probe.ok:
        result.connected = False
        result.error = probe.detail
        result.connection_status = "BACKEND_UNAVAILABLE"
        logger.warning("blender mcp unavailable", detail=probe.detail)
        return result

    result.connected = True
    result.scene_info = probe.scene
    exchanges: list[str] = []
    last_text = ""
    call_timeout = max(30.0, min(float(timeout_s), 180.0))
    finish_refusals = 0
    #: code fingerprint -> whether it ran successfully before
    repeated_code: dict[str, bool] = {}
    #: The last scene summary, to notice a block that deleted geometry.
    previous_scene: dict = {}
    #: Last execute_code error and how many times it repeated in a row.
    previous_error: str = ""
    repeat_errors: int = 0

    # Relative paths in model code would otherwise land in Blender's own
    # working directory (on Windows often a read-only Program Files path,
    # which surfaced as ``PermissionError: 'results'``). Point the live
    # session at the run directory once. This is harness setup, not a model
    # tool call, so it is logged with ``harness=True`` and never scored.
    run_dir = str(workdir.resolve())
    chdir_code = (
        f"import os\n"
        f"os.makedirs({run_dir!r}, exist_ok=True)\n"
        f"os.chdir({run_dir!r})\n"
        "print('MCP_CWD', os.getcwd())\n"
    )
    chdir_reply = mcp.execute_code(chdir_code, timeout=call_timeout)
    result.tool_calls.append(
        MCPCall(
            tool="execute_code",
            ok=chdir_reply.ok,
            duration_s=chdir_reply.duration_s,
            error=chdir_reply.error,
            code_chars=len(chdir_code),
            result_chars=chdir_reply.result_chars,
            harness=True,
        )
    )
    if not chdir_reply.ok:
        logger.warning(
            "could not point the MCP session at the run directory",
            error=chdir_reply.error[:160],
        )

    # Start from an empty scene. Blender keeps the previous run's objects, so
    # without this a run would be scored against leftovers (and an "empty
    # folders plus one plane" scene would carry into the next run). The open
    # scene is first saved aside, so a user's unsaved work is never lost.
    backup_path = (workdir / "pre_run_scene.blend").resolve()
    backup_code = (
        "import bpy\n"
        "try:\n"
        f"    bpy.ops.wm.save_as_mainfile(filepath={str(backup_path)!r}, copy=True)\n"
        f"    print('MCP_BACKUP', {str(backup_path)!r})\n"
        "except Exception as exc:\n"
        "    print('MCP_BACKUP_FAILED', repr(exc))\n"
    )
    backup_reply = mcp.execute_code(backup_code, timeout=call_timeout)
    result.tool_calls.append(
        MCPCall(
            tool="scene_backup",
            ok=backup_reply.ok,
            duration_s=backup_reply.duration_s,
            error=backup_reply.error,
            code_chars=len(backup_code),
            result_chars=backup_reply.result_chars,
            harness=True,
        )
    )
    if not backup_reply.ok or "MCP_BACKUP_FAILED" in str(backup_reply.result):
        # Never clear somebody's scene that could not be saved first.
        result.connected = False
        result.connection_status = "SCENE_NOT_SAVED"
        result.error = "The open Blender scene could not be saved, so the test did not start."
        return result
    reset_reply = mcp.execute_code(_RESET_SCENE_CODE, timeout=call_timeout)
    result.tool_calls.append(
        MCPCall(
            tool="reset_scene",
            ok=reset_reply.ok,
            duration_s=reset_reply.duration_s,
            error=reset_reply.error,
            code_chars=len(_RESET_SCENE_CODE),
            result_chars=reset_reply.result_chars,
            harness=True,
        )
    )
    if not reset_reply.ok:
        logger.warning(
            "could not reset the MCP scene before the run",
            error=reset_reply.error[:160],
        )

    for turn in range(1, int(max_turns) + 1):
        result.turns = turn
        feedback = "\n\n".join(exchanges) if exchanges else ""
        started = time.perf_counter()
        try:
            produced = await _call_generate(generate, feedback)
        except Exception as exc:
            result.generate_s += time.perf_counter() - started
            result.error = f"model call failed: {type(exc).__name__}: {exc}"[:300]
            break
        result.generate_s += time.perf_counter() - started

        stats = getattr(produced, "stats", {}) or {}
        if stats:
            result.stats = stats
            try:
                result.prompt_tokens_total += int(stats.get("input_tokens") or 0)
                result.completion_tokens_total += int(
                    stats.get("total_output_tokens") or 0
                )
            except (TypeError, ValueError):
                pass
        result.thinking += getattr(produced, "thinking", "") or ""
        text = str(produced or "").strip()
        last_text = text
        if not text:
            exchanges.append(
                "[HARNESS] Your reply was empty. Reply with exactly one JSON "
                "tool call."
            )
            continue

        action = parse_action(text)
        if action is None:
            result.tool_call_errors += 1
            exchanges.append(
                "[HARNESS] Your reply was not a valid tool call. Reply with "
                "exactly one JSON object, for example:\n"
                '{"tool": "execute_code", "code": "import bpy\\n..."}'
            )
            continue

        tool = _tool_name(action)
        if tool == "finish":
            # Do not accept "finish" on an empty scene: the last run ended
            # with one plane, no camera and no light while the model believed
            # it was done. It gets two honest reminders, then the session ends.
            scene, scene_call, scene_text = _scene_state(mcp, call_timeout)
            result.tool_calls.append(scene_call)
            missing = []
            if not scene.get("meshes"):
                missing.append("no mesh objects")
            if not scene.get("cameras"):
                missing.append("no camera")
            if not scene.get("lights"):
                missing.append("no light")
            if (
                scene.get("meshes")
                and scene.get("cameras")
                and not scene.get("camera_visible")
            ):
                missing.append("the camera sees none of the meshes")
            if missing and finish_refusals < 2:
                finish_refusals += 1
                exchanges.append(
                    "[HARNESS] Finish refused: the scene has "
                    + ", ".join(missing)
                    + f" ({scene_text}). Keep building before you finish."
                )
                continue
            exchanges.append("[HARNESS] Session finished by the model.")
            break

        if tool == "get_scene_info":
            reply = mcp.get_scene_info(timeout=call_timeout)
            call = MCPCall(
                tool="get_scene_info",
                ok=reply.ok,
                duration_s=reply.duration_s,
                error=reply.error,
                result_chars=reply.result_chars,
            )
        elif tool in LOCAL_MCP_TOOLS:
            args = _tool_arguments(action, tool)
            reply = _bridge_call(mcp, tool, args, call_timeout)
            call = MCPCall(
                tool=tool,
                ok=reply.ok,
                duration_s=reply.duration_s,
                error=reply.error,
                result_chars=reply.result_chars,
            )
        elif tool in NETWORK_MCP_TOOLS:
            if not allow_network_tools:
                result.tool_call_errors += 1
                exchanges.append(
                    f"[HARNESS] {tool} needs asset/generator network access, which "
                    "this offline task does not allow. Build the geometry with "
                    "execute_code instead."
                )
                continue
            args = _tool_arguments(action, tool)
            reply = _bridge_call(mcp, tool, args, call_timeout)
            call = MCPCall(
                tool=tool,
                ok=reply.ok,
                duration_s=reply.duration_s,
                error=reply.error,
                result_chars=reply.result_chars,
            )
        elif tool in SKILL_TOOLS:
            if not enable_skills:
                result.tool_call_errors += 1
                exchanges.append("[HARNESS] Skills are disabled for this run.")
                continue
            if tool == "list_skills":
                text = skill_index_text() or "(no skills bundled)"
                reply = MCPReply(ok=True, status="success", result={"text": text}, result_chars=len(text))
            else:
                skill_name = str(
                    action.get("name")
                    or action.get("skill")
                    or action.get("skill_id")
                    or ""
                ).strip()
                if not skill_name:
                    nested = action.get("arguments")
                    if isinstance(nested, dict):
                        skill_name = str(nested.get("name") or nested.get("skill_id") or "").strip()
                if not skill_name:
                    text = (
                        "read_skill requires a skill name, for example "
                        '{"tool": "read_skill", "name": "blender/blender-core"}. Call list_skills first.'
                    )
                    reply = MCPReply(ok=False, status="invalid", error=text, result_chars=len(text))
                else:
                    try:
                        max_chars = int(action.get("max_chars") or 6000)
                    except (TypeError, ValueError):
                        max_chars = 6000
                    text = read_skill(skill_name, max_chars=max(1000, min(max_chars, 14000)))
                    ok = not text.startswith("Unknown skill")
                    reply = MCPReply(
                        ok=ok,
                        status="success" if ok else "unknown_skill",
                        result={"text": text} if ok else None,
                        error="" if ok else text,
                        result_chars=len(text),
                    )
            call = MCPCall(
                tool=tool,
                ok=reply.ok,
                duration_s=0.0,
                error=reply.error,
                result_chars=reply.result_chars,
            )
        elif tool == "execute_code":
            code = _action_code(action)
            if not code.strip():
                result.tool_call_errors += 1
                exchanges.append(
                    '[HARNESS] execute_code requires a "code" field with Python.'
                )
                continue
            fingerprint = _code_fingerprint(code)
            if repeated_code.get(fingerprint) is True:
                # The same block already ran successfully and changed nothing
                # new: re-running it only burns the turn budget.
                result.tool_call_errors += 1
                exchanges.append(
                    "[HARNESS] You already ran this exact code block successfully. "
                    "Write a DIFFERENT block that adds the missing geometry."
                )
                continue
            built_meshes = int(previous_scene.get("meshes") or 0)
            if built_meshes:
                wipe = mass_deletion_reason(code)
                if wipe:
                    # Do not execute it: the model is about to throw away its
                    # own geometry. Tell it what exists and keep the scene.
                    result.tool_call_errors += 1
                    result.tool_calls.append(
                        MCPCall(
                            tool="execute_code",
                            ok=False,
                            error=f"blocked: scene-wide deletion ({wipe})",
                            code_chars=len(code),
                            code_preview=code[:300],
                        )
                    )
                    objects = previous_scene.get("objects") or {}
                    names = previous_scene.get("mesh_names") or []
                    named = (
                        f" Existing mesh names: {', '.join(names)}."
                        if names
                        else ""
                    )
                    exchanges.append(
                        "[HARNESS] Blocked: this block deletes every object/mesh "
                        f"in the scene, and the scene already has {built_meshes} "
                        f"mesh(es) you built ({objects}).{named} It was NOT executed. "
                        "Add to or modify what exists; to replace one object, "
                        "remove that object by name and rebuild only it. Do not "
                        "clear collections, reset the scene or start over."
                    )
                    continue
            # The addon executes the source in its own namespace, where
            # ``__name__`` is not ``'__main__'``: a script written with a main
            # guard would do nothing. Run it as a program when it has one.
            to_run = _as_main_program(code)
            reply = mcp.execute_code(to_run, timeout=call_timeout)
            repeated_code[fingerprint] = reply.ok
            call = MCPCall(
                tool="execute_code",
                ok=reply.ok,
                duration_s=reply.duration_s,
                error=reply.error,
                code_chars=len(code),
                result_chars=reply.result_chars,
                code_preview=code[:300],
            )
        else:
            result.tool_call_errors += 1
            available = ["get_scene_info", "execute_code", "finish", *LOCAL_MCP_TOOLS]
            if enable_skills:
                available.extend(SKILL_TOOLS)
            if allow_network_tools:
                available.extend(NETWORK_MCP_TOOLS)
            exchanges.append(
                f"[HARNESS] Unknown tool {tool!r}. Use one of: {', '.join(available)}."
            )
            continue

        result.tool_calls.append(call)
        if not reply.ok:
            result.tool_call_errors += 1
        summary = _summarise_result(reply)
        # Echo the model's own code back: without it the next turn sees only
        # tool results and repeats the same block (it cannot remember what it
        # wrote). The full code is on disk in the run directory.
        code_echo = (
            f"```python\n{code[:600]}{'...' if len(code) > 600 else ''}\n```\n"
            if tool == "execute_code"
            else ""
        )
        exchange = (
            f"[ASSISTANT TOOL CALL] {tool}\n{code_echo}[TOOL RESULT ok={reply.ok} "
            f"status={reply.status}]\n{summary}"
        )
        if tool == "execute_code":
            # Ground truth after every code block: a model that only creates
            # collections and a plane must see that the scene is still empty.
            state, scene_call, scene_text = _scene_state(mcp, call_timeout)
            result.tool_calls.append(scene_call)
            exchange += f"\n[HARNESS SCENE] {scene_text}"
            if state:
                before = int(previous_scene.get("meshes") or 0)
                after = int(state.get("meshes") or 0)
                if before and after < before:
                    exchange += (
                        f"\n[HARNESS] The mesh count dropped from {before} to "
                        f"{after}: this block deleted geometry you had already "
                        "made. Rebuild it, and do not delete objects from "
                        "earlier blocks."
                    )
                previous_scene = state
            # Same error over and over: the model is stuck on one wrong API
            # call (Qwythos city run, 2026-12-10: 20 turns of
            # "'Mesh' object has no attribute 'scale'"). Escalate instead of
            # silently letting it burn the whole turn budget.
            error_text = (reply.error or "").strip()
            if error_text and error_text == previous_error:
                repeat_errors += 1
            else:
                repeat_errors = 1 if error_text else 0
            previous_error = error_text
            if repeat_errors >= 3:
                exchange += (
                    f"\n[HARNESS] You have hit the same error "
                    f"{repeat_errors} times in a row. The approach does not "
                    "work: CHANGE it. Read the error message, check the exact "
                    "API you are calling, and try a smaller block that does "
                    "one thing differently. Do not resend the same code."
                )
        exchanges.append(exchange)
        if len(exchanges) > MAX_EXCHANGES * 2:
            exchanges = exchanges[-(MAX_EXCHANGES * 2) :]

    result.output = last_text
    if not result.tool_calls:
        result.error = result.error or (
            "the model never issued a valid MCP tool call"
        )

    # Harness snapshot + render through the same live connection. This is
    # validation infrastructure, not a model capability, so it is marked as a
    # harness call and excluded from tool_call_count. The paths are resolved
    # first: the live session's working directory is Blender's, so a relative
    # path would try to create ``results`` next to the Blender executable.
    scene_path = (workdir / "scene.blend").resolve()
    preview_path = (workdir / "preview.png").resolve()
    snapshot = mcp.execute_code(
        _finalize_script(scene_path, preview_path),
        timeout=max(60.0, min(float(timeout_s), 240.0)),
    )
    result.tool_calls.append(
        MCPCall(
            tool="harness_snapshot_render",
            ok=snapshot.ok,
            duration_s=snapshot.duration_s,
            error=snapshot.error,
            code_chars=0,
            result_chars=snapshot.result_chars,
            harness=True,
        )
    )
    result.render_s = snapshot.duration_s
    stdout = ""
    if isinstance(snapshot.result, dict):
        stdout = str(snapshot.result.get("result") or "")
    result.save_ok = scene_path.exists() and scene_path.stat().st_size > 0
    result.render_ok = preview_path.exists() and preview_path.stat().st_size > 0
    if not snapshot.ok and not result.error:
        result.error = snapshot.error or "harness snapshot failed"
    if "MCP_SAVE_FAILED" in stdout and not result.save_ok:
        result.error = result.error or "Blender could not save scene.blend"
    if "MCP_RENDER_FAILED" in stdout and not result.render_ok:
        logger.warning("blender mcp render failed", output=stdout[:300])

    logger.info(
        "blender mcp session finished",
        turns=result.turns,
        tool_calls=result.tool_call_count,
        errors=result.tool_call_errors,
        save_ok=result.save_ok,
        render_ok=result.render_ok,
    )
    return result
