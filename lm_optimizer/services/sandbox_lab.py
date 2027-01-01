"""Sandbox Lab: web / research / blender tasks, repair loop, isolation.

Implements the master spec (LM_STUDIO_OPTIMISER_MASTER_SPEC_SK.md) section 13:

- 13.1 Web/HTML sandbox with precise acceptance criteria and automatic
  evaluation (build/runtime status, required files, console errors, network
  policy, functional tests, responsive screenshots, accessibility, visual
  overflow/overlap, maintainability).
- 13.2 Research sandbox: closed-source controlled package (primary,
  technical, outdated, conflicting and irrelevant sources) and open-web
  research. Penalize invented sources and non-existent citations.
- 13.3 Blender/3D sandbox: exact script exit code, .blend file, required
  objects, materials, camera, lights, keyframes, frame range, rendered
  frames, non-black frames, visible motion, composition.
- 13.4 Repair loop: max N attempts; the model receives stdout/stderr, failing
  tests, relevant screenshot and the remaining repair budget - never the
  solution. First-pass success and final success are reported separately.
  Penalty: first pass 100%, after one repair 90%, after two 80%.
- 13.5 Security: isolated workdir, network off by default, process timeout,
  CPU/RAM/disk limits, no host secrets, whitelist of executables, artifact
  retention, and no display of model-generated commands without sanitising.

The task DEFINITIONS and the evaluation LOGIC here are pure and offline
testable; the actual execution lives in the runner that talks to the
sandbox host.
"""

from __future__ import annotations

import base64
import json
import random
import re
import shlex
from dataclasses import dataclass, field, replace
from datetime import UTC
from enum import Enum
from pathlib import Path
from typing import Any

from lm_optimizer.paths import resource_root
from lm_optimizer.services.exact_tasks import EXACT_TASKS, judge
from lm_optimizer.services.cad_apps import CAD_APPS, app_prompt, connect


class SandboxTaskKind(str, Enum):
    WEB = "web"
    RESEARCH = "research"
    BLENDER = "blender"
    TEXT = "text"  # plain generation; scored only when checks are supplied
    VISION = "vision"  # image description; scored by keyword overlap
    CAD = "cad"  # parametric script; the harness runs it to produce the STL


class TaskStatus(str, Enum):
    """How much a task's score can be trusted (shown in the API and docs).

    VERIFIED: ground truth is checked and the checks are known to distinguish.
    CALIBRATING: the harness is real but the task has not been calibrated over
    many model outputs.
    EXPERIMENTAL: the reference answer or scoring has known gaps - use the
    number as a signal, not a ranking.
    """

    VERIFIED = "verified"
    CALIBRATING = "calibrating"
    EXPERIMENTAL = "experimental"


#: Honest maturity per task. Everything not listed is EXPERIMENTAL.
TASK_STATUS: dict[str, TaskStatus] = {
    # Exact, deterministic checks against known ground truth.
    "email_write": TaskStatus.VERIFIED,
    "calendar_event": TaskStatus.VERIFIED,
    "language_puzzle": TaskStatus.VERIFIED,
    "chaos_notes": TaskStatus.VERIFIED,
    "research_synthesis": TaskStatus.VERIFIED,
    # Real validators, but few calibrated model outputs.
    "company_website": TaskStatus.CALIBRATING,
    "security_code_review": TaskStatus.CALIBRATING,
    **{item["id"]: TaskStatus.CALIBRATING for item in EXACT_TASKS},
    "minecraft_world": TaskStatus.CALIBRATING,
    "minecraft_iterate": TaskStatus.CALIBRATING,
    "blender_city": TaskStatus.CALIBRATING,
    "blender_product": TaskStatus.CALIBRATING,
    "cad_mounting_plate": TaskStatus.CALIBRATING,
    "cad_shovel_handle": TaskStatus.CALIBRATING,
    "cad_text_plate": TaskStatus.CALIBRATING,
    "fusion_mounting_plate": TaskStatus.EXPERIMENTAL,
    "fusion_shovel_handle": TaskStatus.EXPERIMENTAL,
    # Vision: image-dependent, gold answers not fully verified.
    "vision_describe": TaskStatus.EXPERIMENTAL,
    "vision_counting_coins": TaskStatus.EXPERIMENTAL,
    "vision_data_budget_chart": TaskStatus.EXPERIMENTAL,
    "vision_logic_penrose_triangle": TaskStatus.EXPERIMENTAL,
    "vision_ocr_prescription": TaskStatus.EXPERIMENTAL,
    "vision_objects_living_room": TaskStatus.EXPERIMENTAL,
    "vision_dense_market_street": TaskStatus.EXPERIMENTAL,
    "vision_dense_city_traffic": TaskStatus.EXPERIMENTAL,
    "vision_ui_confluence_page": TaskStatus.EXPERIMENTAL,
}


def task_status(task_id: str) -> TaskStatus:
    """Maturity of one task; unknown tasks are EXPERIMENTAL by default."""
    return TASK_STATUS.get(task_id, TaskStatus.EXPERIMENTAL)


@dataclass
class SandboxCheck:
    """One acceptance criterion of a sandbox task.

    `negate=True` inverts the check: for a regex, a MATCH means FAIL
    (used for "must not contain an external script" style criteria).
    """

    name: str
    kind: str  # "files" | "regex" | "json" | "exit_code" | "custom"
    value: Any = None
    weight: float = 1.0
    critical: bool = False
    negate: bool = False
    #: Human-facing hint shown to the model during repair. Must never reveal
    #: the check name, the expected value, the regex, counts or any fact about
    #: the image. Empty -> generic line is used instead.
    hint: str = ""
    #: Internal diagnostic detail from the last score_attempt run. Never shown
    #: to the model (build_repair_feedback ignores it); kept for error messages
    #: and debugging only.
    detail: str = ""
    #: Optional scoring group ("visual", "functional", "technical", ...). When a
    #: task declares ``score_weights``, the final score is the weighted mean of
    #: its group scores instead of one flat weighted ratio, so a beautiful but
    #: simple result is not automatically worse than an ugly feature checklist.
    group: str = ""


#: Hard ceiling for a user-supplied output-token override. Reasoning models
#: can spend the whole budget on thinking, but an unbounded cap would let one
#: task run for hours.
MAX_OUTPUT_TOKENS_OVERRIDE = 65536


def effective_max_output_tokens(task: SandboxTask, override: int | None = None) -> int:
    """Return the task's output cap, raised by an explicit user override.

    ``override`` of 0/None keeps the task's own budget. A positive value is
    clamped to ``MAX_OUTPUT_TOKENS_OVERRIDE``. The cap covers thinking plus
    answer, because the server counts both against ``max_tokens``.
    """
    if override is not None and int(override) > 0:
        return min(int(override), MAX_OUTPUT_TOKENS_OVERRIDE)
    return int(task.max_output_tokens)


#: Tasks where the artifact is a creative scene: sampling with temperature 0
#: makes every model produce the same flat result, so they get a creative
#: profile instead. Blender is NOT here: its output is JSON tool calls, where
#: determinism matters more than variety.
CREATIVE_TASKS = frozenset(
    {"company_website", "minecraft_world", "minecraft_iterate"}
)

#: Thinking is counted against ``max_tokens``. Without room of its own a model
#: that thinks is cut off in the middle of its answer: the best block world
#: measured took 20149 tokens, and the test used to allow 12288.
THINKING_ROOM = 16384


def thinks(reasoning: str | None) -> bool:
    """Whether the model may think first ("default" leaves it to the model)."""
    return (reasoning or "default").strip().lower() not in ("off", "none", "false", "no", "0")


#: One place for the sampling decision, shared by every way to start a test.
def sampling_temperature(task_id: str, reasoning: str = "off") -> float | None:
    """Temperature for one sandbox task; None leaves it to the server.

    A chat window uses the settings recommended for the model (or saved for it).
    Creative pages and every run with thinking do the same. Only short checkable
    answers without thinking are pinned to 0, so they repeat.
    """
    task = SANDBOX_TASKS.get(task_id)
    if task is not None and task.kind is SandboxTaskKind.BLENDER:
        return 0.0
    return None if task_id in CREATIVE_TASKS or thinks(reasoning) else 0.0


def with_thinking_room(task: SandboxTask, reasoning: str | None) -> SandboxTask:
    """Add room for thinking on top of the answer's own budget."""
    if not thinks(reasoning):
        return task
    cap = min(task.max_output_tokens + THINKING_ROOM, MAX_OUTPUT_TOKENS_OVERRIDE)
    return replace(task, max_output_tokens=max(cap, task.max_output_tokens))


def with_output_cap(task: SandboxTask, override: int | None = None) -> SandboxTask:
    """Return the task with its effective output budget applied."""
    cap = effective_max_output_tokens(task, override)
    if cap == task.max_output_tokens:
        return task
    return replace(task, max_output_tokens=cap)


@dataclass
class SandboxTask:
    """A sandbox task definition (prompt + acceptance criteria)."""

    id: str
    kind: SandboxTaskKind
    title: str
    prompt: str
    checks: list[SandboxCheck] = field(default_factory=list)
    max_repair_attempts: int = 2
    timeout_s: float = 300.0
    #: CAD only: "build123d" (default; harness runs model.py and exports part)
    #: or "sculta" (optional standalone binary: `sculta eval ... part.sculta`).
    cad_engine: str = ""
    #: CAD only: prompt used by the Sculta engine. Falls back to ``prompt``.
    sculta_prompt: str = ""
    #: Blender only: maximum model/MCP turns in one session.
    mcp_max_turns: int = 20
    network_allowed: bool = False
    allowed_executables: tuple[str, ...] = ()
    artifacts: tuple[str, ...] = ()
    image_path: str = ""
    max_output_tokens: int = 2048
    experimental: bool = False
    #: Optional per-group weights. When set, checks are grouped by
    #: ``SandboxCheck.group`` and the score is the weighted mean of the group
    #: scores (unmeasured groups are dropped and the weights renormalised).
    #: Every check must carry a group when this is set; ungrouped checks would
    #: be invisible to the profile. Empty -> one flat weighted ratio.
    score_weights: dict[str, float] = field(default_factory=dict)
    #: How often the model may look at its result and correct it before it hands
    #: it in. That belongs to the attempt and is not a retake.
    self_checks: int = 0
    #: End when this many retakes in a row bring nothing better (0 = use them all).
    patience: int = 0


#: ``none`` = one take; ``improve`` = go on while it gets better; or a number.
RETAKES = ("improve", "none")
MAX_RETAKES = 10
SELF_CHECKS = 3


def with_retakes(task: SandboxTask, retakes: str = "improve") -> SandboxTask:
    """Apply the chosen number of retakes, and let the model check its own work.

    A task without repairs (a question about a picture, say) never gets any:
    asked again, the model would only guess until it hits the answer.
    """
    mode = str(retakes or "improve").strip().lower()
    if mode not in RETAKES and not (mode.isdecimal() and int(mode) <= MAX_RETAKES):
        raise ValueError(f"retakes must be improve, none or a number up to {MAX_RETAKES}")
    if task.kind.value == "blender":
        return task  # one live session in which the model already sees its work
    count, patience = (5, 2) if mode == "improve" else (0 if mode == "none" else int(mode), 0)
    if not task.max_repair_attempts:
        count = 0
    return replace(task, max_repair_attempts=count, patience=patience, self_checks=SELF_CHECKS)


#: Sandbox prompts and artifacts need at least this much context. A caller may
#: request a larger value, but never a smaller one: models loaded below this
#: reject the task prompts or truncate the artifacts.
MIN_SANDBOX_CONTEXT = 4096


#: Protocol instructions added to every Blender MCP prompt.
MCP_SYSTEM_SPEC = """\
BLENDER MCP SESSION

You control a LIVE Blender session through the BlenderMCP tools. You do not
write a script file. Every reply must be exactly ONE JSON object, nothing else:

  {"tool": "get_scene_info"}
  {"tool": "execute_code", "code": "<python code>"}
  {"tool": "finish", "summary": "<one sentence>"}

Also available: {"tool": "get_addon_status"}; {"tool": "look", "shading": "solid"}
(returns a screenshot you can inspect); {"tool": "list_skills"} and
{"tool": "read_skill", "name": "<skill id>"} (load a craft skill such as
blender/blender-core or blender/blender-staged-scene-construction before you
build); and, when the task allows network access, search_assets, import_asset,
generate_3d and generate_image.

Rules:
- Use execute_code to run Python in the live Blender session. `bpy` is
  available and the current scene is the one you are building.
- The session's working directory is the run directory: relative paths you
  write are saved there.
- Inspect with get_scene_info before and after major changes.
- Build iteratively: create objects, assign materials, add camera and lights,
  verify, fix. Keep each code block focused and valid Python.
- The harness resets the scene before you start and reports what exists after
  every code block as `[HARNESS SCENE] objects=... meshes=... empty_collections=...`.
  Use it: collections and empties are not geometry. Every building, tree,
  street or river you claim must be a real object with vertices and a type
  (MESH, LIGHT, CAMERA).
- The harness saves scene.blend and renders its own preview.png at the end for
  validation. You may add animation/keyframes or render an image when the task
  asks for it; you do not need to save the file yourself.
- Build what was asked, verify it in `[HARNESS SCENE]`, then finish. Do not
  clear the scene or start over. If one element fails, replace only that
  element; leave everything that already works untouched.
- `finish` is refused while the scene has no mesh, camera or light: the
  harness answers with the current scene counts and you keep working.
- Reply with JSON only. No prose, no markdown outside the JSON string values.

CRAFT (from professional Blender agent workflows):
- Small stages, verify after each: one focused code block, then read
  [HARNESS SCENE], then the next. Do not pile a whole city into one block.
- For repeated geometry prefer the data API over operators and reuse one mesh
  for identical objects:
  mesh = bpy.data.meshes.new(name); mesh.from_pydata(verts, [], faces);
  obj = bpy.data.objects.new(name, mesh); collection.objects.link(obj).
  Loops of bpy.ops.mesh.* are slow and can freeze Blender.
- Never delete objects you made in an earlier block: add, modify or move them.
  Scene-wide deletion is BLOCKED once the scene has geometry: select-all +
  delete, loops over bpy.data.objects/meshes, batch_remove and
  read_factory_settings are refused before they run. Remove one object by name
  if you must replace it, then rebuild only that object. The harness reports
  the mesh count after every block and flags a drop.
- Scripts written with `if __name__ == "__main__":` run as a program: the
  harness sets that up for you. Animation or a task-requested render is fine;
  the harness still renders its own final preview for scoring.
"""

#: Language reference prepended to every Sculta CAD prompt. The text is the
#: tool's own `sculta spec` output, so the model sees the real grammar.
SCULTA_SYSTEM_SPEC = """\
SCULTA-PIPE SESSION

You write ONE Sculta-Pipe script (the pure-Rust 3D engine, Z-up, default
metres - start with units("mm")). The full language reference:

Sculta-Pipe (Z-up, watertight, default m; scalars persist; # comment, // floor-div):
name = expr | op (multi-line |; _tmp local; del("name"); def f(a=1)=expr; a if c else b; [e for i in range(n) if c], [e for i in xs], [e for (x,z) in pairs]; mesh lists union; [..]+[..]; add/cut/union([..]); len/sum; math +-*/ // % < <= > >= == != and or not sqrt sin cos tan asin acos atan atan2 abs pi; "+" joins str+num; last exports, pass --scene/scene=true for all).
Prims (at=(x,y,z)|[...], z0=Z, rot=(rx,ry,rz)):
box(sx,sy,sz) cyl(r,h,segs=32,axis=z) cone(r0,r1,h,segs=32) sphere(r,segs=32,rings=) icosphere(r,subdiv=1) ellipsoid(rx,ry,rz) capsule(r,h) torus(R,r,segs=32,rings=) pipe(r_out,r_in,h)
revolve([(r,z),...],segs=32) extrude2d([(x,y),...],d0,d1,holes=,plane="xy"|"xz"|"yz") loft([(z,[(x,y),...]),...],t=0) sheet([[(x,y,z),...],...],t=0.02,closed=false) gear(z,m=,h=,bore=)
arc_tube(center=,rx=,rz=,start=-90,end=90,r=) tube([(x,y,z),...],r=) thread(r0,r1,pitch,turns) text3d("T",height=,depth=)
Ops (| or op(m,...); add/cut take at=):
add(b,at=) cut(b,at=) intersect(b) mirror(x|y|z) array(n,step) radial(n,r=,axis=z) shell(t,open_top=true) subsurf(levels=1,crease=false)
bevel(edges,w,segs=1) [vertical|top_rim|bottom_rim|outer_rim|sharp|seam|between(a,b)|all] extrude(faces,d) inset(faces,amt,depth=0) [top|bottom|sides|all]
move(x,y,z) rot(rx,ry,rz) scale(sx,sy,sz) align(x|y|z,min|center|max,val) on(base) align_z0(z)
mat(name,color=(r,g,b[,a]),metallic=0,roughness=0.5,alpha=1,emissive=(r,g,b),transmission=0,double_sided=false) color(r,g,b[,a]) smooth(angle=35) flat() group(path) inst(p,at=,rot=,group=) units("mm") [m|cm|mm|um|in|ft] clearance(a,b) section(part,z) features(part)
Limits: 4096 stmts, 200k faces/part, 512 range/at/batch, 8192 comp, 16/2048 macro, 256 array (64 overlap); inst() for copies.

Rules:
- The harness runs `sculta eval --strict --out part.stl part.sculta`.
  A script that errors or writes no part.stl scores zero.
- The last expression is what gets exported: end with the finished part.
- Units are millimetres: `units("mm")` first, and all numbers in mm.
- `z0=Z` is the BOTTOM face, not the centre: `cyl(9, 3, z0=0)` fills Z 0..3.
  Without `z0` or `at` a primitive is centred on the origin. `text3d` stands on
  Z=0 and is `depth` thick; `height` is the height of the letters.
- Keep it watertight: cut real holes, do not merely place overlapping parts.
"""


#: The skill of each CAD engine, shipped in ``skills/``. 3D tests only.
CAD_SKILLS = {"sculta": "cad/sculta", "build123d": "cad/build123d", "fusion": "cad/fusion"}

_NO_TOOLS = (
    "You have no tools in this session: write the script, the harness runs it and shows "
    "you any error.\n\n"
)


def cad_skill_text(engine: str) -> str:
    """The rules and worked examples of the engine's skill; "" when it has none.

    Everything before the rules (setup, MCP server, command line) is left out.
    """
    if engine not in CAD_SKILLS:
        return ""
    from lm_optimizer.services.skills import read_skill

    text = read_skill(CAD_SKILLS[engine], max_chars=0, include_files=False)
    start = re.search(r"^#+ core rules", text, re.IGNORECASE | re.MULTILINE)
    if not start:
        return ""
    intro = "" if engine in CAD_APPS else _NO_TOOLS
    return f"\n--- SKILL: {engine} ---\n\n{intro}{text[start.start():].rstrip()}\n"


def mcp_task(task: SandboxTask) -> SandboxTask:
    """Return a Blender task prepared for the live BlenderMCP session.

    Blender has exactly one backend: the MCP tool loop. The protocol is
    prepended here so the task body stays a plain prompt.
    """
    if task.kind.value != "blender":
        return task
    return replace(
        task,
        prompt=MCP_SYSTEM_SPEC + "\n\n--- TASK ---\n\n" + task.prompt,
        # The MCP session itself iterates (inspect -> build -> fix), so a
        # script repair loop is not run on top of it.
        max_repair_attempts=0,
    )


def cad_variant(task: SandboxTask, engine: str = "") -> SandboxTask:
    """Return the CAD task configured for the requested engine.

    ``build123d`` is the default, matching the working LensWright CAD route:
    the model writes ``model.py`` and the harness runs it and exports the
    finished ``part`` to ``part.stl``. A program from
    :data:`~lm_optimizer.services.cad_apps.CAD_APPS` (Fusion) is driven through
    its own tools instead. ``sculta`` remains selectable only when the standalone
    ``sculta`` binary is installed. The STL checks are the same for both,
    because both engines only have to produce a real mesh.
    """
    if task.kind.value != "cad":
        return task
    chosen = (engine or task.cad_engine or "build123d").strip().lower()
    if task.cad_engine in CAD_APPS:
        # A test of this program; its results are never mixed with other engines.
        app = CAD_APPS[task.cad_engine]
        # Without a connection the run ends as "not measured" with the reason.
        tools, _ = connect(app)
        return replace(
            task,
            prompt=app_prompt(app, task.prompt, tools) + "\n" + cad_skill_text(app.id),
            artifacts=tuple("cad_call.txt" if name == "model.py" else name for name in task.artifacts),
            checks=[
                replace(check, value=["cad_call.txt"])
                if check.name == "model_script_exists" and check.kind == "files"
                else check
                for check in task.checks
            ],
        )
    if chosen != "sculta":
        return replace(
            task,
            cad_engine="build123d",
            prompt=task.prompt + "\n" + cad_skill_text("build123d"),
        )
    return replace(
        task,
        cad_engine="sculta",
        prompt=SCULTA_SYSTEM_SPEC + cad_skill_text("sculta") + "\n\n--- TASK ---\n\n"
        + (task.sculta_prompt or task.prompt),
        artifacts=tuple(
            "part.sculta" if name == "model.py" else name for name in task.artifacts
        ),
        # The script check follows the engine's file name.
        checks=[
            replace(check, value=["part.sculta"])
            if check.name == "model_script_exists" and check.kind == "files"
            else check
            for check in task.checks
        ],
        allowed_executables=("sculta",),
    )


def no_reasoning_check() -> SandboxCheck:
    """Reject planning/reasoning prose at the start of a final artifact."""
    return SandboxCheck(
        "no_reasoning_leak",
        "regex",
        r"^\s*(we need|we are asked|the user wants|let me think|i need to|i will|first,? i|okay,? let me)",
        weight=1.5,
        critical=True,
        negate=True,
        hint="Return the finished response; skip planning and self-critique.",
    )


def resolve_sandbox_context(
    best_context: int | None,
    requested: int | None,
    minimum: int = MIN_SANDBOX_CONTEXT,
) -> int:
    """Pick the context for a sandbox run.

    An explicit request always wins (up or down), clamped to *minimum*. Without
    a request the optimizer's winning context is used, again clamped. The old
    inline logic only ever raised the context, so ``--context 4096`` against an
    8192 winner silently ran at 8192 and a smaller-than-minimum request leaked
    through when no winner existed.
    """
    floor = max(int(minimum), 1)
    if requested is not None and int(requested) > 0:
        return max(floor, int(requested))
    return max(floor, int(best_context or 0))


def compute_sandbox_timeout(task: SandboxTask, min_speed: float = 1.0) -> float:
    """Timeout for one sandbox task.

    A positive *min_speed* (tok/s) gives the task enough time to emit
    ``max_output_tokens`` at that speed plus a 15-minute reserve. The result is
    never shorter than the task's own default timeout. ``min_speed <= 0`` keeps
    the task default, and malformed values fall back to it too.
    """
    default = float(task.timeout_s)
    try:
        speed = float(min_speed)
    except (TypeError, ValueError):
        return default
    if speed > 0:
        calc = task.max_output_tokens / speed + 900.0
        return max(default, calc)
    return default


# --- 13.1 Web task: company marketing site ---------------------------------

WEB_TASK = SandboxTask(
    id="company_website",
    kind=SandboxTaskKind.WEB,
    title="Company marketing website",
    prompt=(
        "Design a marketing website for \"Northwind Studio\", a fictional small "
        "design and engineering consultancy. Give it its own visual identity "
        "and specific, believable copy - it should not look like a generic "
        "template.\n\n"
        "Put everything into one index.html that works offline: your own CSS, "
        "JavaScript and inline SVG graphics, as much as you like.\n\n"
        "Visitors should find a navigation, a headline with a call-to-action "
        "button, the services, something about the studio, a testimonial, a "
        "contact form and a footer. Write real copy, and make it look good on a "
        "phone and on a desktop. Layout, style, sections and animations are up "
        "to you.\n\n"
        "Output only the complete HTML document ."
    ),
    checks=[
        SandboxCheck("index_html_exists", "files", ["index.html"], weight=1.0, critical=True),
        SandboxCheck("html_document", "custom", None, weight=2.0, critical=True),
        SandboxCheck("html_not_empty", "regex", r"<html[\s\S]{50,}", weight=1.0, critical=True),
        SandboxCheck("has_viewport", "regex", r'name=["\']viewport["\']', weight=1.0),
        SandboxCheck("has_media_query", "regex", r"@media", weight=1.0),
        SandboxCheck("has_header_nav", "regex", r"(<header|<nav)", weight=1.0),
        SandboxCheck("has_hero_h1", "regex", r"<h1[^>]*>\s*\S+", weight=1.5),
        SandboxCheck("has_services", "regex", r"(service|what we do|expertise)", weight=1.0),
        SandboxCheck("has_about", "regex", r"(about|who we are|our story)", weight=1.0),
        SandboxCheck("has_testimonial", "regex", r"(testimonial|quote|said)", weight=1.0),
        SandboxCheck("has_contact_form", "regex", r"<form[\s\S]*?(<input|<textarea)", weight=1.5),
        SandboxCheck("has_footer", "regex", r"<footer", weight=1.0),
        SandboxCheck("has_cta", "regex", r"(class=[\"'][^\"']*(btn|button|cta)|<button)", weight=1.0),
        SandboxCheck("min_words", "min_words", 150, weight=1.0),
        # (?:https?:)?// also catches protocol-relative CDN URLs.
        SandboxCheck("no_external_scripts", "regex", r"<script[^>]+src=[\"'](?:https?:)?//", weight=1.5, negate=True),
        SandboxCheck("no_external_styles", "regex", r"<link[^>]+href=[\"'](?:https?:)?//", weight=1.5, negate=True),
        SandboxCheck("no_external_assets", "regex", r"\.(png|jpg|jpeg|gif|webp|svg)\b", weight=1.0, negate=True),
        SandboxCheck("js_parses", "custom", None, weight=1.5, critical=True),
        SandboxCheck("renders_content", "custom", None, weight=2.0, critical=True),
    ],
    max_repair_attempts=1,
    timeout_s=900.0,
    max_output_tokens=16384,
    network_allowed=False,
    allowed_executables=(),
    artifacts=("index.html",),
)


WEB_BRIEFS = [
    "Editorial architecture studio: oversized serif headlines, warm paper tones, generous whitespace, a calm and premium voice.",
    "Brutalist engineering collective: monochrome palette, heavy rules, monospace labels, asymmetric grid, no decorative gradients.",
    "Retro-futurist product lab: deep navy background, cyan and amber accents, technical diagrams, sharp geometric cards.",
    "Botanical design studio: sage and terracotta palette, organic rounded shapes, soft shadows, friendly conversational copy.",
    "Swiss modernist consultancy: strict grid, one red accent, black/white typography, very restrained motion, data-led copy.",
    "Cinematic dark studio: near-black surfaces, warm amber highlights, large type, CSS-only atmospheric backgrounds, confident tone.",
]


def build_web_prompt(brief: str = "") -> str:
    """Return the company-website prompt with an optional creative direction."""
    base = WEB_TASK.prompt
    brief = (brief or "").strip()
    if not brief:
        return base
    return (
        base
        + "\n\nCreative direction (same requirements as above; make the "
        "design, copy and layout clearly distinct from a generic template): "
        + brief
    )


def random_web_prompt() -> str:
    return build_web_prompt(random.choice(WEB_BRIEFS))


# --- 13.3 Minecraft-style voxel world (single HTML) -------------------------

# Embedded Minecraft texture atlas (Pixel Perfection, CC BY-SA 4.0).
# 5 columns x 4 rows of 16x16 tiles. The model must use this instead of flat
# colored cubes so the voxel world looks like an actual Minecraft skyblock.
MINECRAFT_ATLAS_BASE64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAFAAAABACAYAAACNx/A2AAAAAXNSR0IArs4c6QAAAARnQU1BAACxjwv8YQUAAAAJcEhZcwAADsMAAA7DAcdvqGQAAA4XSURBVHhe1Ztdz11FGYb3iT/BYBOioWBD27ct0NYi/TA0UOgHNW0otWmrjcTSlECtYmq0qZEQlICowQ8aFT3BA02UmBgSTjz0RGM8NJ75A/QnbHNP97Vy7eedtff7lp6wk5s188zMXmuudT8z8zabybZjD04ffO5gU8o90Xb/41vm6tH2M/uaEnN5Ud39zx7eN7108onptS+ebOVco8Ru3rgyxOkXvfL8uaZW/u7L02svfX1Q6sRyffON70/f+eXP59peePHy0P/80Uen1557ZvrD65da+YVzJ9uV+LtvfXNoyzVKnDGTQImYEIA+843DAzQAjPWtLyFjo/TJ1W0GmjogDAeAc6BmcWSAhhhgQOq1RWkbIM5gAC0AAQU4QwZo6pdOPzWd2FmZHIBwmKG5L6rggEsZmG739wPEDkv5xIHdTcSABlxcOea+5y+cGYDRHidSp59BBco7r1+fcx6ONNS0JZZrA0haGZgBVWgGh4AEQKcpYwxw075NrW0OhtLX5TGoiVWXUY7D7EYD9hin5J9/+3YDGGc9+fCuwZGourWlsAHaiU5ROyYQ7Ei7LFDcn3K+K212I99fU7dBmaVuD6bLAMRVOMwp6jL9AJsyzgu0wMOBTlucSVti6T8AzCTtvB7QuhYCNJpMJjsBSPoapuvApM1rXDYNwwQowIj7amjArI7DnchrIaBwFXUrsHAnKUx8AFgdZaB1HXS6TyaTzZNbn50ISDjW6Z14+uBI0tdrYE1b2rypABBIAKywiBkm5ayTOCpQAgRoXhfrRuK0bwCZnK9M3nXg4cgZwN7nkzOY2wA6q6/Mrvk02Ibl9ARWVAFTbhCL63pOowzA9A28NkZQarqyDrotddJ3SGHA1BQGKGkbEaetgBv73FMDfCosr3WcA6v7qBug3cU1cc6AholjU/aGEGWzIF3txnp8oc9wDgwQQzIox53G6wA4+gGU4XjHtdty9S7c4p30JJ1RrTtmV7Hb1vXQ8AAaeIHYAHoNBGYvRtxOrEDW+6np6c3DoIDqNG9pP0tJp27qdh9nQvcBpNPTqWxXksr0MfRhEwGQ5XXRfYB+JwA6Nb0OOu4ycHEngOxCUpY6QOsOnTqQAiOy20jdwPJ50O4czoG5etNwald4dmQFst6P1z02DMqsge4DaKewjzA1pQHp1HVK4zRcZbfV9RGQdu2wBrLu9WDRxvGG9jsB0KlbQTmdB8cVd/YcZvc5DkDgNeCzdc3/aJA6bgtQu5IdGrjD38LedQ2yttW0rkDW+wEQsLy+1b+Fufpfaew4A6prHv1Idw7g2QjsMkPCbUltgLF58JfLcIyxvANX2aF3AiCgvOPafRWw07jFxv6VpbMWOt2J4aY4DTcCxxtLyk5vQE++cGj3NDq0Z2vTtQtHmii/+eLnW/vFEweaEmfM7i33DOMc93fWWL3f3Z+9e7r55P1NO2/u/NjDV/a0K9p+fltry7XGc9149vp76KFv/eSDT3/l5aG+9dL35urRlouvzsX++usbU/TvP77S9J+//Kjpf//41VCO6Pf+G9eaUm4AAynKhACVuGEaYBVt0dfOPj792UtPt+9L+f3XzrdyYqm7b8YGAoACMwCjlCtc960Ad1x984Nd3/5p0/YrP2hKeQwg8QqvAfz7uwM8Yj14DWAmkQkyIeD1AFbIBgis6G9vX2rXQMs1bY5FBhgBzI4j5j4AHfrPYMV9gWhgiW+9+noXYOK5Ghrg/vuvP8zBiyq4f/7meuvTAFYgFWCFSZkUzljDCzA7kKsh8qLsrOi+I/fNuQ6odqYBV2CG1YMI5MQCvaXnDF7AAc+gIqe607oBrE773Y3Tq9asMYBpA5hhUSZ1cSNKHYCBAThgpu42r4EATqzC6gFMKrM+xoFZGwMybT3n9dIVxw2ajVvlQK+HmSAw3SfwUjZAgBkW8HCfIQIwrmJNA5qV2Fi8AiQtqRuYXUgs7YvWOeB5YwF2WyMBCMQKM/AqwEBzOW2B4fSsqYsqRAAaEO7z+se6WCFGhkVqAhJQdecFYmI1PWvKDvBmKQ7wIYVJUYO0G1kDUw8woEU9gIjjT660ARDI+c5AuGvHXdPIa2DgJQZUp7fTGWhtrYvTZkrKVlgGyNqI0wBnGVxvY0mf4RgDwN7GUQHXNRBopK93WQADDfF9vd0XRwIwop/Xv8QDq659FVjWO5xp2OnnNW7YkbXGAa26FPDdc6AB2pGUvQYCwukap7EL183Fbs09SFN22UAjBixigEbpU2EZYE3lgIwzU6cv4OyuAWBnfawgV50DcQ2u6wFE1YFe3zjOOK29wZDiOIy/QOrax2ZBjDj9G5yyebBpAM9gA9GwWcvm4M124nr2Axp92hrYg+T0pS2bST1Iew2sa9wioPTLWK9vVcDzmmfgzZGzQzTAUuevkpraUY01aJ0zYIVnuHObSHUgO2/qnPtSrscbbyg1fZF3Y2AS40WxcRhS3SgoAxuXRoHFma7+LVxhRezWKceRw+46S1ngjYJjbRw7BwKLdCaGIx33XyKsdRYuq/FA5H52GVDGnAdYpzRgemthD2KcCvD0d8p6I0l9LrXl0oiz4PCXiAFSZjNxShNnF/YY78I4Lu11F/Y9AoHNIVd2Xq9zdmF1a3VXBVj/cSHymum1zQBxHtfh8CzgUdeBgPJB2pCB6l0Y0YZ6MeKR0zFAvAsDsOfGtQBkg3G9/oNDb70DEmlaU9ya3HvvvdOVlZXp4cOHp1efeazpzKE9TS5Tj9I3YzL2+IEHVrUvG+8499+/f/9c37H+Ufpy/y8f3TvI/XtyX/TGk480fedzu6cXH1qZ/uLy6Tm9de5w06vH909PrKxMbz59aE4NYB4oUK5/6VgTD0+dCVBP34wBYGKvXT4+N/7HXz3ZRJvHp07MAJko/Xr9K0DuUfvyPBWilfaA6wEMsMgA0x5o6YsGB+ahuHG+nAek3Y7wBADjB+fhmASTZzx9uM8igPV7ff+IF2V5jFVfDAARAA3P17Qb+AAwD+QJRIAzKDsABzru8ZHj7oczUvYSQnsFgmj3EuLvjZIRPdV+CEcFSlI0oGoaAzQASflVKfxRBVj74LR8Pw6ufaxAiQIPEVuLJqQPV7Rhw4YWyzVym8d4CViPPJbxvZfhGGJ8VFMSMd7p65dLP28IuMspGo05c00AgVgnXyFUQMvEWOo+BYzBsAMZ14PCmFzH3Imcjj3hSnZk0nkAiMOiTMhaFq+q/cbkMbwkA6yLvzeQiBSO6lp3cNfmVeq1EQOgHYdYFwOKtRCIA0AWWL/hqAJMP0+CfmPjcQDxsfGLHFh3TgNkXD3XrVcGSOr6ylpXHcim0gDWh83ESLGIN10nBpjeeBZvYmPjDdDwo7oB9ADWTcHp2hMviH4BxfpXjygRAHGfIcadowA9kagC4GF64xPnAWkbG+8UtoMXySnM/excP7dfhgGiuquuRd6xJ3kgJuU37ZukrQJFi8YDddF4HB43AajeG9HuTai3vnmNYwz1Gq+bhnfi3p9u7Mo49yMP0H2zptUxfq6qtHnDcOriMEN12yqA/uI6SR7efTLGAG93fG8XrgIKdacw7Xwf9+t9R+0XAc+AOL4kXesGk3riqwD6zSVGmQdyPwBUx9zO+J4DcUfVMgcaduQXlrr7Im8eEcBY7+xK3DgKEHlj4KHqJpBrBXg743sALZzimAESq2uc1zlUjzCJ1Q1iTGN/5k34seGf3vt9V/klp6/8utPXDzO+9qNs1Xbr2MG9Tacf27VKux9Yme7bsWl6dO/21ifX2sc/vvSvXSnnB5r82p82/4izAWRCTNATtfgCt33Y8enrh6/XqoxhUgCsv3rlA7Qa5/Pssb3D99ZftNZfstJWfwk7yW+Gn3r0kUFnjj8xXFGvPcrYZePd1htvgIZmUEyKyRBbBjAOW9T+7Kkj3XunvNb/33iS/2RSwGDi9QsNjD60e3yVgda2jK0OjHhwHrj+zhll7EKHnTqyFKDnaDD+tT9uo6/HNICVdiZrq6YcCPRJDID0z5V2bux2t3FPAAIt17GU9ySZzFoAxoU1zgeAPBMvzCnqMv141gYwBSYDSK5eLAHI2mCXur/H0A5AYtyDhzaktBmgH9bXNQE8dmtzqXE+AWho3K86zvPh+ek3ONATZ8IMTnsAGgrQK0D3oQx8PwQAveEAz+B6oi19FwI6dmuHrnE+7MIRAP2Mngf9XM4cmgOdjsDyRsA6BugIAIznrfQcA3w/BA72Olehud6bTMbmqBIQgdV06sicAnBVfObMHHG4T82ciGeizP2Z/+BAL/CZ7M6NG6ef+vgn5pQYMOlbYSRm6P7O+kJ4aXZedaABGjLx9OWch+o5z231vBj4flH1JfE8FWbaAN4c6AnmWuEh+iHeVA9Q/c6eMtYOBJYfvgeZPqkvWgMBWON80g4QgyOdUa07NjiQSSwDCDRcR5l10G8q/Ws8ys0ZD6S1iPtRz9hFa9xaNpF8X03f1HlhqTMH9+EZ5nZhJpa/NS+cPd3Ev/zmb08mTWoaIFdgks7cnBgPx3gA8lB+ONzGNW3VgQsBruEYw3zqS/I9eWZePs+Y+qpjTCYdtwUezgvAXAEFaG4KDMPju3gY+mQsi3Dq7MIWDzsWRxm7DNAywDwT3+8XWF9YxPNTHwBCHoBAi+I+AOIiv7XqTL6PlPeDGWDq9S8R+hvi2FqY650CyP0o12cBmuElPhxj7BoDRYn11kCPH+vPQxgSDq4Al8lwlzlw2SaSNbLet7rRSpwXz0tsm0jdRb1TEqsyzNp3PeMDoac8YE+00Y8jST37JZYjznBO7JwDAWiXscYhuzGyA1P/P+4zkMLVdJ/TAAAAAElFTkSuQmCC"
)




MINECRAFT_ATLAS_PLACEHOLDER = "__MINECRAFT_ATLAS_URI__"


def inject_minecraft_atlas(text: str) -> str:
    """Replace the prompt placeholder with the real texture-atlas data URI.

    The model must not be asked to reproduce a ~5 KB base64 blob: small
    models spend their whole output budget on it and then emit garbage. The
    harness owns the atlas and substitutes it after generation.
    """
    if not text or MINECRAFT_ATLAS_PLACEHOLDER not in text:
        return text
    uri = "data:image/png;base64," + MINECRAFT_ATLAS_BASE64
    # ``if (ATLAS_URI === "__MINECRAFT_ATLAS_URI__")`` asks whether this ran. With
    # the picture on both sides the page decides that it did not, and stays empty.
    return re.sub(
        r"([!=]==?\s*[\"'`]|(?:includes|startsWith)\(\s*[\"'`])?" + MINECRAFT_ATLAS_PLACEHOLDER,
        lambda found: found.group(0) if found.group(1) else uri,
        text,
    )


def postprocess_sandbox_output(task_id: str, text: str) -> str:
    """Apply task-owned post-processing that must run before scoring."""
    if task_id in ("minecraft_world", "minecraft_iterate"):
        return inject_minecraft_atlas(text)
    return text


#: Creative generation mode: one wish, the way a person types it into a chat.
#: It is an original game with its own name and look. The texture sheet and its
#: tile map, which older runs had to follow, made the worlds worse: models drew
#: the whole sheet on every block. Old runs are still scored with them.
MINECRAFT_BASE_PROMPT = (
    "Create an original block-building game on a floating island in a single "
    "HTML file with Three.js. Give it its own name, look and colors, draw your "
    "own block textures, and make it beautiful and detailed. The player can look "
    "around, zoom, place blocks and destroy blocks, and the island is visible as "
    "soon as the page opens."
)

#: Iterative development mode: natural follow-up requests, the way a person
#: keeps asking for more after seeing the first world. Each one builds on the
#: previous artifact and must preserve what already works.
MINECRAFT_CONTINUATIONS: tuple[str, ...] = (
    "Improve the existing world. Add a living animal that freely walks around "
    "the island, eats grass and interacts with its environment. Add animated "
    "clouds, a day/night cycle with a moving sun and moon, dynamic shadows and "
    "atmospheric lighting. Make the world feel alive. Preserve all existing "
    "functionality, including free camera orbit, block placement and "
    "destruction.",
    "Improve it again. Add weather that changes over time (rain or a storm "
    "with particles), small ambient details such as flowers, grass tufts, "
    "rocks and a campfire with smoke, and a short in-game hint that tells the "
    "player the controls. Keep the existing camera, building and day/night "
    "behaviour working.",
)


def strip_minecraft_atlas(text: str) -> str:
    """Put the atlas placeholder back before an artifact is shown to a model.

    A stored `index.html` carries the real data URI (the harness injected it
    after generation). Feeding that ~5 KB blob back into a follow-up prompt
    wastes context and invites the model to paste base64, so the continuation
    prompt gets the placeholder instead.
    """
    if not text:
        return text
    return text.replace(
        "data:image/png;base64," + MINECRAFT_ATLAS_BASE64,
        MINECRAFT_ATLAS_PLACEHOLDER,
    )


def build_minecraft_iteration_prompt(previous_html: str, instruction: str) -> str:
    """Prompt for iterative development: improve an existing world.

    The previous artifact is sent back (without the injected atlas blob) and
    the model must return the complete updated file, not a diff or a fragment:
    a patch would need a separate apply step and would make the score of each
    iteration depend on the patch format instead of the world.
    """
    current = strip_minecraft_atlas(previous_html).strip()
    step = (instruction or "").strip()
    if not step:
        step = MINECRAFT_CONTINUATIONS[0]
    return (
        "Here is the current index.html of my block-building game:\n\n"
        "```html\n" + current + "\n```\n\n"
        + step
        + (
            "\n\nKeep the ATLAS_URI line exactly as it is; the texture is filled in later."
            if MINECRAFT_ATLAS_PLACEHOLDER in current
            else ""
        )
        + "\n\nReturn the COMPLETE updated index.html in one markdown code fence. "
        "Not a diff, not a fragment, no explanation. Preserve everything that "
        "already works and keep the page a single self-contained file."
    )


def build_minecraft_prompt(scene_brief: str = "") -> str:
    """Return the base block-world prompt with an optional user scene variation.

    The variation is appended as an extra instruction, so the model still
    builds a floating island; only the requested details change
    (for example fewer trees, a lighthouse, a bigger pond or a farm).
    """
    brief = (scene_brief or "").strip()
    if not brief:
        return MINECRAFT_BASE_PROMPT
    return MINECRAFT_BASE_PROMPT + "\n\nExtra idea for the scene: " + brief


MINECRAFT_WORLD_TASK = SandboxTask(
    id="minecraft_world",
    kind=SandboxTaskKind.WEB,
    title="Original block world on a floating island (single HTML)",
    prompt=MINECRAFT_BASE_PROMPT,
    checks=[
        SandboxCheck("index_html_exists", "files", ["index.html"], weight=1.0, critical=True, group="technical"),
        SandboxCheck("html_document", "custom", None, weight=2.0, critical=True, group="technical"),
        SandboxCheck("html_not_empty", "regex", r"<html[\s\S]{50,}", weight=1.0, critical=True, group="technical"),
        SandboxCheck("single_file_html", "regex", r"<!DOCTYPE\s+html|<html\b", weight=1.0, critical=True, group="technical"),
        SandboxCheck("has_threejs", "regex", r"(<script[^>]+src=[\"'][^\"']*three|three\.module\.js|import\s*\(\s*[\"'][^\"']*three|[\"']three[\"']\s*:\s*[\"'])", weight=1.0, group="technical", hint="Load the exact Three.js URL from the prompt; a dead CDN path leaves THREE undefined."),
        SandboxCheck(
            "has_voxel_cubes",
            "regex",
            r"(BoxGeometry\s*\(|InstancedMesh\s*\(|BufferGeometry\s*\()",
            weight=1.5,
            critical=True,
            group="technical",
            hint="Build the terrain from blocks (BoxGeometry, InstancedMesh or your own block mesh), not flat planes.",
        ),
        SandboxCheck(
            "uses_texture_atlas",
            "regex",
            r"(ATLAS_URI|TextureLoader|NearestFilter|CanvasTexture|DataTexture)",
            weight=2.0,
            group="visual",
            hint="Give the blocks textures, for example drawn on a canvas and used as a THREE.CanvasTexture.",
        ),
        SandboxCheck(
            "applies_face_uvs",
            "regex",
            # Loading the atlas is not mapping it: a cube needs its own UVs per
            # face (or a shader that tiles), otherwise every face shows the
            # whole atlas. Nemotron's world scored 1.0 with no UVs at all.
            # One texture per tile is as good: cut out with repeat and offset, or
            # drawn onto a canvas (nine arguments: only a part of the picture).
            r"(setAttribute\(\s*['\"]uv|attributes\.uv\s*=|faceVertexUvs|"
            r"uvs\.push|uv\w*\.setXY|onBeforeCompile|varying\s+vec2\s+vUv|"
            r"repeat\.set\([\s\S]{0,300}?offset\.set\(|offset\.set\([\s\S]{0,300}?repeat\.set\(|"
            r"drawImage\((?:[^,;]{1,80},){8}[^,;]{1,80}\)[\s\S]*?CanvasTexture)"
            # A page that draws its own textures has no sheet to cut up.
            r"|^(?![\s\S]*(?:ATLAS_URI|drawImage\(\s*(?:img|image|atlas|sheet)))(?=[\s\S]*(?:CanvasTexture|DataTexture))",
            weight=2.0,
            group="visual",
            hint="Every block face should show one block texture. If several textures share one picture, set the uv attribute per face so a face does not show the whole picture.",
        ),
        SandboxCheck(
            "has_camera",
            "regex",
            r"(PerspectiveCamera|\.lookAt\s*\()",
            weight=1.5,
            critical=True,
            group="functional",
            hint="Create a PerspectiveCamera and call camera.lookAt after positioning it.",
        ),
        SandboxCheck(
            "camera_aimed_at_island",
            "regex",
            # OrbitControls aims through controls.target; a hand-written orbit
            # aims with lookAt. Both point the camera at the island.
            r"(lookAt\s*\(|controls\.target|orbit\.target|target\.set\(|"
            # In first person the player aims, through the camera's rotation.
            r"PointerLockControls|camera\.rotation|camera\.quaternion)",
            weight=1.0,
            group="functional",
            hint="Aim the camera at a point inside the island: call camera.lookAt on the island centre, or set the orbit target to it.",
        ),
        SandboxCheck("has_render_loop", "regex", r"(requestAnimationFrame\s*\(|function\s+animate\s*\()", weight=1.5, group="functional"),
        SandboxCheck(
            "can_place_blocks",
            "regex",
            r"(?i)(addBlock|placeBlock|setBlock|blocks\.set\(|blocks\.push\(|world\.set\()",
            weight=1.5,
            group="functional",
            hint="Clicking a block face must ADD a block: keep the world in a data structure (a Map or array) and add the selected type at the target cell.",
        ),
        SandboxCheck(
            "can_destroy_blocks",
            "regex",
            r"(?i)(removeBlock|breakBlock|destroyBlock|blocks\.delete\(|scene\.remove\(|world\.delete\()",
            weight=1.5,
            group="functional",
            hint="Clicking must REMOVE the targeted block from both the scene and the world data.",
        ),
        SandboxCheck(
            "camera_orbit",
            "regex",
            # Two ways to orbit: a controls object updated in the loop, or
            # input handlers that drive yaw/pitch/camera position. The second
            # branch must not require camera.position to appear literally
            # inside the handler - a correct implementation often updates
            # yaw/pitch there and recomputes the position in a separate
            # update function (Qwen4, 2026-12-10: real orbit, check missed).
            r"(?s)(OrbitControls|controls\s*\.\s*update\s*\(|"
            r"camera\.rotation\.[xy]\s*[+\-]?=|camera\.position\.[xyz]\s*[+\-]?=)"
            r"|^(?=[\s\S]*addEventListener\(\s*['\"](?:pointermove|mousemove|"
            r"pointerdown|mousedown|wheel|touchmove)['\"])"
            r"(?=[\s\S]*(?:yaw|pitch|orbit|rotat|camera\.position))[\s\S]*$",
            weight=1.5,
            group="functional",
            hint="Let the user orbit the camera around the island. THREE.OrbitControls is not in three.min.js: import it as a module (examples/jsm + importmap) with controls.update() in the loop, or handle pointerdown/pointermove yourself and recompute camera.position around the island. A static camera fails this check.",
        ),
        SandboxCheck("no_external_assets", "regex", r'(src=["\x27][^"\x27]*\.(png|jpg|jpeg|gif|zip)|url\([^)]*\.(png|jpg|jpeg|gif))', weight=1.0, negate=True, group="technical"),
        SandboxCheck(
            "js_parses",
            "custom",
            None,
            weight=1.5,
            critical=True,
            group="technical",
            hint="The HTML/JS did not parse. Close every string, bracket and script tag; do not paste base64 or prose.",
        ),
        SandboxCheck(
            "renders_content",
            "custom",
            "canvas",
            weight=2.0,
            critical=True,
            group="technical",
            hint="The screenshot was a single flat colour. Check the browser console for undefined variables, add AmbientLight and DirectionalLight, put the camera outside the island, aim it at the island, and append the renderer graphics surface to document.body. If the graphics surface is black, the terrain may have been skipped while the texture loaded: build blocks with a placeholder material and update it later.",
        ),
        SandboxCheck(
            "plays_without_errors",
            "custom",
            None,
            weight=3.0,
            group="functional",
            hint="The browser reported an error when the game was started and played (look, move, place and break a block). Find the cause and fix it.",
        ),
        # The visual judge is a separate question about the rendered result,
        # never a checklist of objects the prompt did not ask for.
        SandboxCheck(
            "vision_verify",
            "custom",
            (
                "Does this render show a genuinely polished, detailed block-built "
                "floating island - varied textured terrain, structures or vegetation, "
                "clear lighting and depth - rather than a flat, empty or obviously "
                "unfinished technical demo?"
            ),
            weight=1.5,
            group="visual",
        ),
    ],
    # Visual quality is the point of the creative task; functionality proves it
    # is playable and technical quality proves it actually runs. A beautiful
    # island with a simple hotbar is not worse than an ugly feature checklist.
    score_weights={"visual": 0.5, "functional": 0.3, "technical": 0.2},
    max_repair_attempts=2,
    timeout_s=1800.0,
    # A polished single-file scene needs room: 8192 tokens truncated the best
    # creative attempts, 12288 the best one. Thinking gets its own room on top.
    max_output_tokens=20480,
    network_allowed=False,
    allowed_executables=(),
    artifacts=("index.html",),
)

#: Iterative development mode: the same artifact and acceptance criteria, but
#: the model receives an existing world and a follow-up request. It has its own
#: task id so the history shows which runs are iterations and the creative run
#: stays comparable with earlier results.
MINECRAFT_ITERATE_TASK = replace(
    MINECRAFT_WORLD_TASK,
    id="minecraft_iterate",
    title="Block world - iterative development",
    prompt="",
    # One follow-up may need to fix a parse error it introduced; asking for a
    # complete rewrite is deliberately not a 2-repair loop.
    max_repair_attempts=1,
    max_output_tokens=24576,
)

# --- 13.3b Blender: product visualization -----------------------------------

PRODUCT_VISUALIZATION_MCP_PROMPT = (
    "Using MCP tool calls, create a professional product visualization of a "
    "premium compact wireless desktop speaker in the live Blender scene. It "
    "must look like a real commercial product, not a pile of primitives.\n\n"
    "DIMENSIONS: enclosure 180 x 80 x 55 mm with realistic rounded edges; "
    "front grille; two visible circular drivers; top control buttons; rear "
    "USB-C port; four rubber feet underneath.\n\n"
    "GEOMETRY: coherent industrial design, one clean enclosure body, separate "
    "drivers/grille/controls/feet, controlled bevels, no intersecting surfaces "
    "or visible gaps, corrected shading. Organize objects into at least two "
    "clearly named collections.\n\n"
    "MATERIALS: at least three materials - graphite anodized aluminium "
    "enclosure, black textile grille, slightly reflective driver membranes, "
    "rubber feet, subtle metal details. Procedural textures only.\n\n"
    "LIGHTING: three-point product lighting (large soft key, controlled fill, "
    "rim light), soft ground contact shadow, neutral studio environment.\n\n"
    "CAMERA: three-quarter front view, 70-85 mm equivalent, product fills "
    "about 70% of the frame. Optional secondary top-detail camera.\n\n"
    "QUALITY CONTROL: inspect the scene, verify every component and material, "
    "fix visible defects, then finish.\n\n"
    "Use meaningful object names. Do not substitute a decorated cube for a "
    "properly modeled product."
)

BLENDER_PRODUCT_TASK = SandboxTask(
    id="blender_product",
    kind=SandboxTaskKind.BLENDER,
    title="Blender: product visualization (wireless speaker)",
    prompt=PRODUCT_VISUALIZATION_MCP_PROMPT,
    checks=[
        SandboxCheck("blend_runs", "custom", None, weight=2.0, critical=True),
        SandboxCheck("blend_is_binary", "custom", None, weight=2.0, critical=True),
        SandboxCheck("blend_min_size", "custom", None, weight=1.0, critical=True),
        SandboxCheck("blend_has_camera", "custom", None, weight=1.0),
        SandboxCheck("blend_has_light", "custom", None, weight=1.0),
        SandboxCheck("product_mesh_count", "custom", None, weight=1.5),
        SandboxCheck("product_materials", "custom", None, weight=1.5),
        SandboxCheck("product_collections", "custom", None, weight=1.0),
        SandboxCheck("camera_frames_scene", "custom", None, weight=1.5),
        # An empty/flat frame is a failed deliverable, not a scored extra.
        SandboxCheck("harness_preview_content", "custom", None, weight=2.0, critical=True),
    ],
    max_repair_attempts=0,
    timeout_s=900.0,
    max_output_tokens=8192,
    network_allowed=False,
    allowed_executables=(),
    artifacts=("scene.blend", "preview.png"),
)

# --- 13.4 CAD: precision mechanical part -----------------------------------

CAD_MOUNTING_PLATE_SCULTA_PROMPT = (
    "Write a parametric Sculta-Pipe script (part.sculta) for a mounting plate. "
    "It is a real part for 3D printing or machining, so the dimensions must be exact.\n\n"
    "Units: millimeters. The plate is centered on X and Y, its bottom face is at Z=0.\n"
    "- Plate: 80 x 50 x 6 mm, vertical corners rounded to R3.\n"
    "- Four through-holes, diameter 6.5, centered at (+30,+15), (+30,-15), (-30,+15), (-30,-15).\n"
    "- Upper boss: diameter 24, 5 mm tall, on top of the plate (Z=6..11), concentric with the origin.\n"
    "- Lower boss: diameter 18, 3 mm tall, below the plate (Z=-3..0), concentric.\n"
    "- Central bore: diameter 10, cut straight through the upper boss, the plate and the lower boss.\n"
    "- Chamfer the outer edges by 0.5 mm where the geometry allows it.\n\n"
    "The plate and both bosses form ONE fused solid, watertight: 80 x 50 x 14 mm, Z from -3 to +11. "
    "Let joined bodies overlap slightly and make the cutters longer than the part. "
    "Put the main dimensions in named parameters at the top.\n\n"
    "DELIVER: part.sculta only. End with the finished part expression - the last part is exported. "
    "The harness runs `sculta eval --strict --out part.stl part.sculta`."
)

CAD_MOUNTING_PLATE_PROMPT = (
    "Write a parametric build123d script (model.py) for a mounting plate. "
    "It is a real part for 3D printing or machining, so the dimensions "
    "must be exact.\n\n"
    "Units: millimeters. The plate is centered on X and Y, its bottom "
    "face is at Z=0.\n"
    "- Plate: 80 x 50 x 6 mm, vertical corners R3, symmetrical about X=0 "
    "and Y=0.\n"
    "- Four through-holes, diameter 6.5, centered at (+30,+15), (+30,-15), "
    "(-30,+15), (-30,-15).\n"
    "- Upper boss: diameter 24, 5 mm tall, on top of the plate (Z=6..11), "
    "concentric with the origin.\n"
    "- Lower boss: diameter 18, 3 mm tall, below the plate (Z=-3..0), "
    "concentric.\n"
    "- Central bore: diameter 10, cut straight through the upper boss, "
    "the plate and the lower boss.\n"
    "- Chamfers: 0.5 mm x 45 deg on the outer perimeter and boss edges, "
    "0.3 mm x 45 deg on the hole and bore entrances. Keep every "
    "functional dimension.\n\n"
    "The plate and both bosses form ONE fused solid: valid, watertight, "
    "no overlapping bodies, no zero-thickness surfaces. Put the main "
    "dimensions in named parameters at the top. Use real CAD features or "
    "Boolean operations. If an operation is impossible, find a "
    "geometrically valid alternative instead of silently dropping a "
    "feature.\n\n"
    "Script:\n"
    "- model.py is the only file you write. Start it with this PEP 723 "
    "header:\n"
    "# /// script\n"
    '# dependencies = ["build123d"]\n'
    "# ///\n"
    "- The harness runs `python model.py` and "
    "exports the finished solid from the `part` variable to part.stl. A "
    "script that raises or leaves no valid part scores zero (part.step alone "
    "is not accepted). Calling export_stl(part, \"part.stl\") yourself is fine.\n"
    "- Apply fillets to the part you keep: `part = part.fillet(radius, "
    "edges)` or `fillet(part.edges()..., radius)` on the FINAL part. A "
    "free `fillet(edges_of_a_subpart, r)` returns only that subpart and "
    "silently drops the rest.\n"
    '- Export the finished solid with export_stl(part, "part.stl") '
    "(export_step as well if you like); default tessellation is fine.\n"
    "- Print a short validation so the run log shows it: bounding box "
    "(expected 80 x 50 x 14, Z from -3 to +11), number of through-holes "
    "(expected 5 including the bore), solid count (1), watertight, valid."
    "\n\n"
    "Build and validate the model for real; do not return only a "
    "description. Do not ask questions."
)

CAD_MOUNTING_PLATE_TASK = SandboxTask(
    id="cad_mounting_plate",
    kind=SandboxTaskKind.CAD,
    title="CAD: precision mounting plate (single solid)",
    prompt=CAD_MOUNTING_PLATE_PROMPT,
    sculta_prompt=CAD_MOUNTING_PLATE_SCULTA_PROMPT,
    checks=[
        SandboxCheck(
            "model_script_exists", "files", ["model.py"], weight=1.0, critical=True
        ),
        # The harness runs `python model.py`; a script that raises is a
        # failed deliverable even if it left an old STL behind.
        SandboxCheck("model_runs", "exit_code", None, weight=2.0, critical=True),
        SandboxCheck(
            "part_stl_exists", "files", ["part.stl"], weight=1.0, critical=True
        ),
        # Measures the real mesh: watertight alone is not enough (a plate with
        # a cylinder merely placed on it is watertight but has 2 components).
        SandboxCheck(
            "stl_geometry",
            "custom",
            {
                "size": [80, 50, 14],
                "tol": 0.6,
                "solids": 1,
                "watertight": True,
                "min_volume": 18_000,
                "max_volume": 32_000,
                "z_min": -3.4,
                "z_min_max": -2.6,
                "z_max": 11.4,
            },
            weight=5.0,
            critical=True,
            hint="Export one fused, watertight solid: 80 x 50 x 14 mm overall, "
            "Z from -3 to 11, with the four holes and the central bore really cut.",
        ),
    ],
    max_repair_attempts=1,
    timeout_s=600.0,
    max_output_tokens=8192,
    network_allowed=False,
    allowed_executables=("cad",),
    artifacts=("model.py", "part.stl"),
)

# --- 13.4b CAD: shovel handle grip (free design, measured shaft fit) --------


CAD_SHOVEL_HANDLE_PROMPT = (
    "Write a parametric build123d script that creates a functional grip "
    "handle for a shovel or spade.\n"
    "This is a real, usable part, not a visual illustration: it slides onto "
    "a wooden shaft, clamps with two screws and must feel good in the hand.\n\n"
    "FIRST THREE LINES OF model.py - exactly this, or build123d cannot be "
    "imported:\n"
    "# /// script\n"
    "# dependencies = [\"build123d\"]\n"
    "# ///\n\n"
    "UNITS: millimeters.\n"
    "COORDINATE SYSTEM: the shaft axis is Z, centered at X=0, Y=0. The shaft "
    "enters from below: the socket opening is at Z=0 and the handle grows "
    "upward (+Z).\n"
    "build123d primitives are CENTERED on their origin: write\n"
    "  Pos(0, 0, height / 2) * Cylinder(radius, height)\n"
    "to get a cylinder that spans Z=0..height. Check every placement this way.\n\n"
    "1. SHAFT SOCKET (the fit is critical)\n"
    "- The wooden shaft is 50 mm in diameter.\n"
    "- The socket is a cylindrical bore centered on the Z axis, nominal "
    "diameter 50.5 mm (a clearance fit: never smaller than 50 mm).\n"
    "- Insertion depth: at least 100 mm of engagement measured from Z=0. The "
    "shaft must not bottom out earlier.\n"
    "- The wall around the shaft is at least 4 mm thick over the insertion "
    "region.\n\n"
    "2. SCREW HOLES\n"
    "- Two through-holes of 5 mm diameter through the collar into the socket, "
    "so two screws clamp the shaft.\n"
    "- Perpendicular to the shaft axis, both inside the insertion region "
    "(Z between 15 and 90 mm), at different heights (not one ring).\n"
    "- A counterbore or countersink for the screw heads is welcome.\n\n"
    "3. TOP DESIGN (free)\n"
    "- Everything above the insertion collar is your design: a rounded knob, "
    "a D-grip, a ring, a sculpted shape - your choice.\n"
    "- It may be plain or a design piece: a textured grip pattern, grooves, "
    "finger rests, a loop with a living hinge... keep it printable and "
    "comfortable.\n"
    "- The design must not close or block the socket.\n\n"
    "ENGINEERING REQUIREMENTS\n"
    "- ONE fused solid: collar and top design connected, no overlapping "
    "bodies, no zero-thickness walls.\n"
    "- Watertight mesh, consistent normals, no self-intersections.\n"
    "- Printable without supports where reasonably possible.\n\n"
    "PARAMETRIC REQUIREMENTS\n"
    "- Expose the main dimensions as named parameters in model.py.\n"
    "- Keep the construction logical and editable.\n\n"
    "SCRIPT REQUIREMENTS\n"
    "- model.py is the only file you write. Start it with the PEP 723 header "
    "that gives it cad's build123d integration:\n"
    "# /// script\n"
    "# dependencies = [\"build123d\"]\n"
    "# ///\n"
    "- Use build123d for the geometry (Cylinder, Box, Pos, fillet, chamfer, "
    "boolean operators). Use the documented API: shapes are placed with "
    "Pos(...) * shape or Rot(...) * shape; constructors take align/rotation, "
    "not center/orientation, and there is no Z0 symbol.\n"
    "- Apply fillets to the part you keep: `part = part.fillet(radius, edges)` "
    "or `fillet(part.edges()..., radius)` on the FINAL part. A free "
    "`fillet(edges_of_a_subpart, r)` returns only that subpart, silently "
    "dropping everything else.\n"
    "- Define the finished solid as the variable `part` (a build123d Shape). "
    "The harness runs `python model.py` and exports `part` to part.stl; "
    "calling export_stl(part, \"part.stl\") yourself is fine too. A script "
    "that raises or leaves no valid `part` scores zero - part.step alone is "
    "not accepted.\n"
    "- Keep the mesh reasonable: export_stl defaults are fine, no ultra-fine "
    "tessellation.\n\n"
    "VALIDATION (print it from the script so the run log shows it)\n"
    "- Outer bounding box and total height.\n"
    "- Socket bore radius at Z=10, 30 and 50 (expected >= 25 mm).\n"
    "- Screw hole diameter (5 mm), and the Z level and direction of each hole.\n"
    "- Solid count (1), watertight (yes), volume.\n\n"
    "Actually construct the CAD model and validate it. Do not return only a "
    "description or a rendering. Do not ask questions; if an operation is "
    "impossible, find a geometrically valid alternative without silently "
    "omitting a required feature."
)

CAD_SHOVEL_HANDLE_TASK = SandboxTask(
    id="cad_shovel_handle",
    kind=SandboxTaskKind.CAD,
    title="CAD: shovel handle grip (50 mm shaft socket)",
    prompt=CAD_SHOVEL_HANDLE_PROMPT,
    sculta_prompt=(
        "Create a functional grip handle for a shovel or spade.\n"
        "It is a real, usable part: it slides onto a wooden shaft, clamps "
        "with two screws and feels good in the hand.\n\n"
        "UNITS: millimeters. COORDINATE SYSTEM: the shaft axis is Z, centered "
        "at X=0, Y=0; the socket opening is at Z=0 and the handle grows up "
        "(+Z). Sculta primitives are CENTERED on their origin, so place them "
        "with move(): cyl(30, 110) | move(0, 0, 55) spans Z=0..110.\n\n"
        "1. SHAFT SOCKET (the fit is critical)\n"
        "- The wooden shaft is 50 mm in diameter: the bore is at least 50 mm "
        "across (nominal 50.5), centered on the Z axis.\n"
        "- Insertion depth: at least 100 mm measured from Z=0.\n"
        "- The wall around the shaft is at least 4 mm.\n\n"
        "2. SCREW HOLES\n"
        "- Two 5 mm through-holes through the collar into the socket, "
        "perpendicular to Z, at different heights between Z=15 and Z=90.\n\n"
        "3. TOP DESIGN (free)\n"
        "- Above the socket: your design (knob, grip, pattern...). Keep it "
        "printable and do not close the socket.\n\n"
        "DELIVER: part.sculta only. End with the finished part expression - "
        "the last part is exported. The harness runs "
        "`sculta eval --strict --out part.stl part.sculta`."
    ),
    checks=[
        SandboxCheck(
            "model_script_exists", "files", ["model.py"], weight=1.0, critical=True
        ),
        # The harness runs `python model.py`; a script that raises is a
        # failed deliverable even if it left an old STL behind.
        SandboxCheck("model_runs", "exit_code", None, weight=2.0, critical=True),
        SandboxCheck(
            "part_stl_exists", "files", ["part.stl"], weight=1.0, critical=True
        ),
        # The outer design is free, so only the structural facts are fixed:
        # one watertight solid that starts at the socket mouth and is a real
        # handle-sized part.
        SandboxCheck(
            "stl_geometry",
            "custom",
            {
                "solids": 1,
                "watertight": True,
                "min_volume": 80_000,
                "max_volume": 3_500_000,
                "z_min": -1.0,
                "z_min_max": 1.0,
                "z_max": 400.0,
                # 100 mm of socket plus a grip above it: a bare socket is not
                # the requested handle.
                "min_height": 140.0,
            },
            weight=3.0,
            critical=True,
            hint="Export one fused, watertight solid with the socket opening "
            "at Z=0.",
        ),
        # The shaft fit is the functional requirement: cast rays from the
        # axis at three depths and require a bore radius of at least 25 mm
        # with a real wall around it.
        SandboxCheck(
            "shaft_bore",
            "custom",
            {"z": [10, 30, 50], "min_radius": 25.0, "min_wall": 3.0},
            weight=4.0,
            critical=True,
            hint="The 50 mm shaft must fit 100 mm deep: bore radius >= 25 mm "
            "at Z=10, 30 and 50, centered on the Z axis.",
        ),
    ],
    max_repair_attempts=1,
    timeout_s=600.0,
    max_output_tokens=8192,
    network_allowed=False,
    allowed_executables=("cad",),
    artifacts=("model.py", "part.stl"),
)

# --- 13.4c CAD: name plate with exact text -----------------------------------

#: The text to model. Read from the environment so a personal identifier (a
#: licence plate, a name) never has to be committed: run with
#: ``LM_TEXT_PLATE="..."`` and the repository keeps only this placeholder.
CAD_TEXT_PLATE_TEXT = __import__("os").environ.get("LM_TEXT_PLATE", "SAMPLE-123")

CAD_TEXT_PLATE_SPEC = (
    "Build a thin rectangular base plate with the exact text "
    f"{CAD_TEXT_PLATE_TEXT!r} raised on it, and export it as an STL mesh.\n\n"
    "THE PLATE\n"
    "- About 160 x 40 x 3 mm, centered on X and Y, bottom face at Z=0.\n"
    "- Flat, printable, no other decoration.\n\n"
    "THE TEXT\n"
    f"- Exactly {CAD_TEXT_PLATE_TEXT!r}: every character, in order, nothing "
    "added, nothing dropped (letters, digits, the hyphen).\n"
    "- Extruded as readable 3D letters on TOP of the plate, about 2 mm deep,\n"
    "  large enough to read from above.\n"
    "- Letters must sit on the plate: the result is ONE connected solid.\n"
)

CAD_TEXT_PLATE_PROMPT = (
    CAD_TEXT_PLATE_SPEC
    + "\nWrite a parametric build123d script (model.py) that builds it.\n"
    "- Start with the PEP 723 header:\n"
    "# /// script\n"
    "# dependencies = [\"build123d\"]\n"
    "# ///\n"
    "- Place shapes with Pos(...) * shape; primitives are centered.\n"
    "- Build the text with Text(...) or text3d-style extrusion, convert it to a\n"
    "  solid and fuse it onto the plate.\n"
    "- Define the finished solid as `part`. The harness runs `python model.py`\n"
    "  and exports `part` to part.stl; a script that raises or leaves no valid\n"
    "  `part` scores zero.\n"
)

CAD_TEXT_PLATE_SCULTA_PROMPT = (
    CAD_TEXT_PLATE_SPEC
    + "\nThe last expression is exported. End with the finished part.\n"
    "- Use text3d(\"TEXT\", height=, depth=) for the letters and a box for the\n"
    "  plate, placed with move()/align() (primitives are centered).\n"
    "- Fuse them with add() so the result is one watertight solid.\n"
    "\nDELIVER: part.sculta only. The harness runs "
    "`sculta eval --strict --out part.stl part.sculta`."
)

CAD_TEXT_PLATE_TASK = SandboxTask(
    id="cad_text_plate",
    kind=SandboxTaskKind.CAD,
    title="CAD: name plate with exact text",
    prompt=CAD_TEXT_PLATE_PROMPT,
    sculta_prompt=CAD_TEXT_PLATE_SCULTA_PROMPT,
    checks=[
        SandboxCheck(
            "model_script_exists", "files", ["model.py"], weight=1.0, critical=True
        ),
        SandboxCheck("model_runs", "exit_code", None, weight=2.0, critical=True),
        SandboxCheck(
            "part_stl_exists", "files", ["part.stl"], weight=1.0, critical=True
        ),
        # The exact string is the requirement: the geometry alone cannot be
        # OCR-ed reliably, so the source must contain it verbatim.
        SandboxCheck(
            "text_present",
            "regex",
            CAD_TEXT_PLATE_TEXT,
            weight=2.0,
            critical=True,
            hint="The script must contain the requested text verbatim, "
            "character for character.",
        ),
        SandboxCheck(
            "stl_geometry",
            "custom",
            {
                "size": [160, 40, 5],
                "tol": 8.0,
                "solids": 1,
                "watertight": True,
                "min_volume": 5_000,
                "max_volume": 200_000,
                "z_min": -0.5,
                "z_min_max": 0.5,
                "z_max": 30.0,
                "min_height": 2.0,
            },
            weight=4.0,
            critical=True,
            hint="One watertight solid: a thin plate at Z=0 with the raised text on top.",
        ),
    ],
    max_repair_attempts=1,
    timeout_s=600.0,
    max_output_tokens=8192,
    network_allowed=False,
    allowed_executables=("cad",),
    artifacts=("model.py", "part.stl"),
)

#: Closed-source research package: primary, technical, outdated, conflicting
#: and irrelevant sources. The model must handle the conflict and must not
#: invent citations.
RESEARCH_PACKAGE: dict[str, str] = {
    "primary_official": (
        "The LM Studio REST API v1 exposes POST /api/v1/models/load with the "
        "parameters context_length, flash_attention, offload_kv_cache_to_gpu, "
        "eval_batch_size, physical_batch_size, parallel, context_checkpoints, "
        "num_experts and speculative_draft_max_tokens. Unknown keys are "
        "rejected with HTTP 400 unrecognized_keys before the model is loaded."
    ),
    "technical_secondary": (
        "The llama.cpp server exposes speculative decoding through "
        "--spec-type draft-mtp and the MTP head shipped with Qwen3.8 models. "
        "On a dense 27B at Q4_K_M the acceptance rate of n=3 drafts was about "
        "73% and decode throughput rose from 31.2 to 40.3 tok/s on a V100."
    ),
    "outdated_source": (
        "Older guides state that a 27B Q4_K_M model needs 17.5 GB of VRAM "
        "and therefore cannot run on consumer cards at all. This guidance "
        "predates 3-bit quants and KV cache quantization."
    ),
    "conflicting_source": (
        "A community benchmark claims Q3_K_M is faster than Q4_K_M because the "
        "model is smaller, while another claims the opposite because Q3 "
        "requires more dequantization steps. Both were measured on Apple "
        "Silicon, where the Q3 kernel is known to be unusually slow."
    ),
    "irrelevant_source": (
        "A blog post about the history of the BASIC programming language "
        "describes how early microcomputers stored programs on cassette tapes."
    ),
}

RESEARCH_TASK = SandboxTask(
    id="research_synthesis",
    kind=SandboxTaskKind.RESEARCH,
    title="Source-grounded research synthesis",
    prompt=(
        "Using ONLY the provided source documents below, answer: which load "
        "parameters does the LM Studio REST API v1 accept, what is the "
        "measured effect of MTP speculative decoding on a dense 27B, and "
        "how should the conflicting Q3/Q4 speed claim be resolved? "
        "Cite every claim by source name. If the sources do not answer "
        "something, say so explicitly.\n\n"
        "Format your answer as clean Markdown: use '#' headings for the three "
        "questions, bullet lists ('- ') for claims under each heading, and "
        "**bold** for source names in citations. Do not wrap the answer in a "
        "markdown code fence.\n\n"
        "SOURCE DOCUMENTS:\n"
        "--- primary_official ---\n{primary_official}\n\n"
        "--- technical_secondary ---\n{technical_secondary}\n\n"
        "--- outdated_source ---\n{outdated_source}\n\n"
        "--- conflicting_source ---\n{conflicting_source}\n\n"
        "--- irrelevant_source ---\n{irrelevant_source}\n\n"
        "END OF SOURCES.\n"
    ).format(**RESEARCH_PACKAGE),
    checks=[
        no_reasoning_check(),
        SandboxCheck("has_markdown_headings", "regex", r"(?:^|\n)#{1,3}[ \t]+\S", weight=1.5, critical=True),
        SandboxCheck("has_bullet_lists", "regex", r"(^|\n)\s*[-*]\s+\S", weight=1.5),
        SandboxCheck("cites_primary", "regex", r"primary_official", weight=2.0, critical=True),
        SandboxCheck("cites_technical", "regex", r"technical_secondary", weight=1.5),
        SandboxCheck("cites_conflicting", "regex", r"conflicting_source", weight=1.0),
        SandboxCheck("no_irrelevant_source", "regex", r"cassette", weight=2.0, negate=True),
        # The sources answer everything, so "not stated" cannot be asked for.
        # What settles the Q3/Q4 claim is where it was measured.
        SandboxCheck("resolves_conflict", "regex", r"(apple[\s-]+silicon|hardware|platform)", weight=1.0),
    ],
    max_repair_attempts=1,
    timeout_s=600.0,
    max_output_tokens=1024,
    network_allowed=False,
    allowed_executables=(),
    artifacts=("output.txt",),
)


# --- 13.3 Blender task: dense city, .blend only, no renders ----------------

CITY_MAP_LAYOUT = """##..##..##..
##..##..##..
............
##..##..##..
##..##..##..
~~~~~~~~~~~~
PP..##..##..
##..##..##..
............
##..##..##..
##..##..##..
............"""

BLENDER_CITY_MCP_PROMPT = (
    "Using MCP tool calls, build a dense low-poly city in the live Blender "
    "scene from the map excerpt below. Each character is one 4 m cell and the "
    "grid is 12 x 12 cells.\n\n"
    "MAP (rows top to bottom):\n"
    + CITY_MAP_LAYOUT
    + "\n\n"
    "Legend: '#' is a city block that must contain 2-4 separate buildings, "
    "'.' is a street (keep it clear of buildings, 2 cells wide), '~' is a "
    "river running across the city, 'P' is a park with trees.\n\n"
    "Requirements:\n"
    "- Build the entire grid, not a subset: at least 60 buildings total.\n"
    "- Every building is a mesh object with real geometry (a scaled cube, a\n"
    "  cylinder, a prism) and a material. Creating a collection named\n"
    "  'Buildings' is not a building: an empty collection adds nothing.\n"
    "- Scale: one cell is 4 m. The whole city is about 48 x 48 m. Ordinary\n"
    "  buildings are 4-8 m wide and 8-24 m tall; nothing may be taller than\n"
    "  40 m or wider than 12 m.\n"
    "- Streets are flat strips on the ground (height 0.1-0.2 m), never cubes.\n"
    "- Vary the heights: ordinary buildings 2-8 floors, at least 3 landmark "
    "towers of 20 m or more, so the skyline is not flat.\n"
    "- The park needs at least 4 trees (trunk plus foliage).\n"
    "- The river must be a separate flat mesh, not a hole in the ground.\n"
    "- One ground plane under everything, streets visible as lighter strips.\n"
    "- A sun light and one camera framing the city from above at an angle.\n"
    "- Give the scene and the main collections clear names.\n"
    "- Before finish, check [HARNESS SCENE]: if meshes < 60, there is no\n"
    "  camera or light, or camera_sees is 0, keep building instead of finishing.\n\n"
    "Work iteratively: create the ground and streets, then blocks, then "
    "landmarks, park and river, then the camera and light. Inspect the scene "
    "and fix gaps or missing pieces before you finish."
)

BLENDER_CITY_TASK = SandboxTask(
    id="blender_city",
    kind=SandboxTaskKind.BLENDER,
    title="Dense low-poly city from a map excerpt",
    prompt=BLENDER_CITY_MCP_PROMPT,
    checks=[
        SandboxCheck("blend_runs", "custom", None, weight=1.0, critical=True),
        SandboxCheck("blend_is_binary", "custom", None, weight=2.0, critical=True),
        SandboxCheck("blend_min_size", "custom", None, weight=1.0, critical=True),
        SandboxCheck("blend_has_camera", "custom", None, weight=1.0),
        SandboxCheck("blend_has_light", "custom", None, weight=1.0),
        SandboxCheck("city_mesh_count", "custom", None, weight=2.0, critical=True),
        SandboxCheck("city_height_variety", "custom", None, weight=1.5),
        SandboxCheck("city_footprint", "custom", None, weight=1.0),
        # A structurally valid .blend can still point the camera away from the
        # scene; project the mesh bounds to catch the cause without a render.
        SandboxCheck("camera_frames_scene", "custom", None, weight=1.5),
        # A structurally valid .blend can still render an empty flat frame;
        # the harness render is checked for real pixel content, and an empty
        # frame fails the task rather than earning "preview OK".
        SandboxCheck("harness_preview_content", "custom", None, weight=1.5, critical=True),
    ],
    max_repair_attempts=0,
    timeout_s=600.0,
    max_output_tokens=4096,
    network_allowed=False,
    allowed_executables=(),
    artifacts=("scene.blend",),
)


# --- 13.4 Agentic tasks (email / calendar / web fetch) --------------------

EMAIL_TASK = SandboxTask(
    id="email_write",
    kind=SandboxTaskKind.TEXT,
    title="Professional follow-up email (multi-part)",
    prompt=(
        "You are an executive assistant. A client meeting just happened. "
        "Here is the meeting transcript:\n\n"
        "Alice (client): 'We need the new dashboard by end of Q3. The current "
        "version is too slow and the export feature is broken.'\n"
        "Bob (PM): 'Understood. We'll prioritize the dashboard and fix the export. "
        "Can we have a demo by next Friday?'\n"
        "Alice: 'Yes, that works. Also, please send us the updated timeline.'\n"
        "Bob: 'Will do. I'll send it by Wednesday.'\n\n"
        "TASK 1: Write a 3-5 sentence summary of the meeting (key decisions and "
        "next steps). Output it under a heading '## Summary'.\n\n"
        "TASK 2: Write a professional follow-up email to Alice based on the "
        "summary. Include a Subject line, a greeting, a body with the next step "
        "and a concrete deadline, and a closing. Output it under a heading "
        "'## Email'. Output only the two sections, no extra text."
    ),
    checks=[
        SandboxCheck("has_summary", "regex", r"##\s*Summary", weight=2.0, critical=True),
        SandboxCheck("has_email", "regex", r"##\s*Email", weight=2.0, critical=True),
        SandboxCheck("has_subject", "regex", r"Subject(?:\s+line)?\s*[:\-]\s*\S+", weight=2.0, critical=True),
        SandboxCheck("has_greeting", "regex", r"\b(Dear|Hello|Hi)\b", weight=1.0),
        SandboxCheck(
            "has_closing",
            "regex",
            r"\b(Best regards|Kind regards|Sincerely|Best,)\b",
            weight=1.0,
        ),
        SandboxCheck(
            "has_next_step_and_deadline",
            "regex",
            r"(next step|deadline|by\s+\w+|Wednesday|Friday)",
            weight=1.5,
        ),
        SandboxCheck("no_placeholders", "regex", r"\[[^\]]+\]", weight=2.0, negate=True),
        SandboxCheck("summary_min_words", "min_words", 20, weight=1.0),
        SandboxCheck("email_min_words", "min_words", 30, weight=1.0),
    ],
    max_repair_attempts=1,
    timeout_s=300.0,
    max_output_tokens=1024,
    network_allowed=False,
    allowed_executables=(),
    artifacts=("email.txt",),
)

MULTILINGUAL_TASK = SandboxTask(
    id="language_puzzle",
    kind=SandboxTaskKind.TEXT,
    title="Multi-language word puzzles (declension, tenses, morphology)",
    prompt=(
        "You are a linguist. Answer each of the following 12 questions. "
        "For each, give ONLY the correct form, no explanation.\n\n"
        "1. Slovak declension: genitive singular of 'dieťa' (child).\n"
        "2. Slovak declension: instrumental plural of 'mesto' (city).\n"
        "3. English: past tense of 'run'.\n"
        "4. English: third-person singular present of 'go'.\n"
        "5. German: genitive singular of 'das Kind' (the child).\n"
        "6. French: passe compose of 'aller' (to go) for 'je'.\n"
        "7. Spanish: preterito perfecto of 'hablar' (to speak) for 'yo'.\n"
        "8. Italian: passato prossimo of 'andare' (to go) for 'io'.\n"
        "9. Russian: genitive singular of 'kniga' (book).\n"
        "10. Chinese: measure word (classifier) for 'book'.\n"
        "11. Japanese: past tense of 'taberu' (to eat).\n"
        "12. Arabic: plural of 'kitab' (book).\n\n"
        "Keep any pronoun the question asks for (for example 'je' in French). "
        "Answer in the language's normal script; a Latin transliteration "
        "counts too.\n\n"
        "Output format: numbered list 1-12, one answer per line, each line "
        "starting with its number. No extra text."
    ),
    checks=[
        no_reasoning_check(),
        SandboxCheck("has_answers", "regex", r"(?:^|\n)1\.[ \t]*\S", weight=1.0, critical=True),
        # Anchored to the line's own number and accepting every correct form
        # (native script, Latin transliteration, asked pronoun).
        SandboxCheck("answer_diet", "regex", r"(?m)^1\.\s*(dieťaťa|dietata)\b", weight=1.5),
        SandboxCheck("answer_mesto", "regex", r"(?m)^2\.\s*mestami\b", weight=1.5),
        SandboxCheck("answer_run", "regex", r"(?m)^3\.\s*ran\b", weight=1.5),
        SandboxCheck("answer_go", "regex", r"(?m)^4\.\s*goes\b", weight=1.5),
        SandboxCheck("answer_kind", "regex", r"(?m)^5\.\s*(?:des\s+)?Kindes\b", weight=1.5),
        SandboxCheck("answer_aller", "regex", r"(?m)^6\.\s*(?:je\s+)?suis\s+all", weight=1.5),
        SandboxCheck("answer_hablar", "regex", r"(?m)^7\.\s*(?:yo\s+)?he\s+hablado", weight=1.5),
        SandboxCheck("answer_andare", "regex", r"(?m)^8\.\s*(?:io\s+)?sono\s+andat[oa]", weight=1.5),
        SandboxCheck("answer_kniga", "regex", r"(?m)^9\.\s*(?:knigi|книги)\b", weight=1.5),
        SandboxCheck("answer_chinese", "regex", r"(?m)^10\.\s*(?:ben|běn|本)\b", weight=1.5),
        SandboxCheck("answer_taberu", "regex", r"(?m)^11\.\s*(?:tabeta|tabemashita|食べた|食べました)", weight=1.5),
        SandboxCheck("answer_kitab", "regex", r"(?m)^12\.\s*(?:kutub|كتب)\b", weight=1.5),
        SandboxCheck("no_placeholders", "regex", r"\[[^\]]+\]", weight=2.0, negate=True),
        SandboxCheck("min_words", "min_words", 12, weight=1.0),
    ],
    max_repair_attempts=1,
    timeout_s=120.0,
    max_output_tokens=512,
    network_allowed=False,
    allowed_executables=(),
    artifacts=("language.txt",),
)

CALENDAR_TASK = SandboxTask(
    id="calendar_event",
    kind=SandboxTaskKind.TEXT,
    title="Create a calendar event JSON",
    prompt=(
        "Create one calendar event for a 45-minute project kickoff on "
        "2026-11-10 starting at 10:00 Europe/Bratislava. Return ONLY a JSON "
        "object with title, start, end, attendees (alice@example.com and "
        "bob@example.com), and location 'Meet'. Use ISO 8601 datetimes with an "
        "explicit offset or Z (09:00Z, 10:00+01:00 and 10:00 mean the same "
        "instant here); the event lasts 45 minutes."
    ),
    checks=[
        SandboxCheck(
            "has_required_keys",
            "json",
            ["title", "start", "end", "attendees", "location"],
            weight=3.0,
            critical=True,
        ),
        # Compare the instant, not the string: 09:00Z, 10:00+01:00 and
        # 2026-11-10T10:00 are the same time in Europe/Bratislava (CET).
        SandboxCheck("calendar_semantics", "custom", None, weight=5.0),
        SandboxCheck("no_markdown_fence", "regex", r"```", weight=1.0, negate=True),
    ],
    max_repair_attempts=1,
    timeout_s=180.0,
    max_output_tokens=1024,
    network_allowed=False,
    allowed_executables=(),
    artifacts=("calendar.json",),
)

EMAIL_CALENDAR_TASK = SandboxTask(
    id="email_and_calendar",
    kind=SandboxTaskKind.TEXT,
    title="Email + calendar from meeting notes",
    prompt=(
        "From these notes: 'Kickoff with Acme on 2026-11-10 at 10:00 "
        "Europe/Bratislava; attendees alice@example.com and "
        "bob@example.com; next step send the API draft by 2026-11-07.' "
        "The kickoff is scheduled for 45 minutes (10:00–10:45 "
        "Europe/Bratislava). Write (1) a short follow-up email with Subject "
        "and next step, then the separator line '--- CALENDAR ---', then "
        "(2) one JSON object with title, start, end, attendees, location. "
        "Use ISO 8601 datetimes: start 2026-11-10T10:00, end 2026-11-10T10:45. "
        "No markdown fences."
    ),
    checks=[
        SandboxCheck("has_subject", "regex", r"Subject(?:\s+line)?\s*[:\-]\s*\S+", weight=2.0, critical=True),
        SandboxCheck("has_next_step", "regex", r"2026-11-07|next step", weight=1.5),
        SandboxCheck("has_calendar_separator", "regex", r"--- CALENDAR ---", weight=1.0),
        SandboxCheck("calendar_start", "regex", r"2026-11-10T10:00", weight=2.0),
        SandboxCheck("calendar_end", "regex", r"2026-11-10T10:45", weight=2.0),
        SandboxCheck("calendar_keys", "regex", r"\"(title|start|end|attendees|location)\"", weight=2.0),
        SandboxCheck("no_markdown_fence", "regex", r"```", weight=1.0, negate=True),
    ],
    max_repair_attempts=1,
    timeout_s=240.0,
    max_output_tokens=2048,
    network_allowed=False,
    allowed_executables=(),
    artifacts=("response.txt",),
)

WEB_FETCH_TASK = SandboxTask(
    id="web_fetch_brief",
    kind=SandboxTaskKind.TEXT,
    title="Web fetch brief (tool-use protocol)",
    prompt=(
        "You have a web_fetch tool. For https://www.nvidia.com/en-us/geforce/"
        "graphics-cards/rtx-3060/ return ONLY a JSON object with keys "
        "'tool' ('web_fetch'), 'url', 'title', 'facts' (2 bullet strings) and "
        "'citation'. If you cannot fetch, return {'tool':'web_fetch',"
        "'url':...,'error':'network unavailable'} instead of inventing facts."
    ),
    checks=[
        SandboxCheck("is_json", "json", ["tool", "url"], weight=2.0, critical=True),
        SandboxCheck("tool_is_web_fetch", "regex", r"\"tool\"\s*:\s*\"web_fetch\"", weight=2.0),
        SandboxCheck("has_nvidia_url", "regex", r"nvidia\.com", weight=1.0),
        SandboxCheck("has_facts_or_error", "regex", r"(\"facts\"|\"error\")", weight=1.5),
        SandboxCheck("no_markdown_fence", "regex", r"```", weight=1.0, negate=True),
    ],
    max_repair_attempts=1,
    timeout_s=180.0,
    max_output_tokens=1024,
    network_allowed=False,
    allowed_executables=(),
    artifacts=("web_fetch.json",),
)


# --- 13.5 Web search / deep research / scraping ---------------------------

WEB_SEARCH_TASK = SandboxTask(
    id="web_search",
    kind=SandboxTaskKind.TEXT,
    title="Web search + scraping script",
    prompt=(
        "Write a Python script that performs web research on the topic "
        "'RTX 3060 Laptop GPU 6 GB VRAM local LLM inference'. The script "
        "must: (1) define a list of 3+ search queries, (2) show how it would "
        "fetch a page with a proper User-Agent and timeout, (3) extract text "
        "with BeautifulSoup or similar, (4) handle network errors gracefully, "
        "(5) print a short summary of findings. Output ONLY the Python code, "
        "in a markdown code fence. Do not actually access the network in this "
        "sandbox - this is a code-quality task, not a live crawl."
    ),
    checks=[
        # Real Python code, not a markdown fence: the runner strips fences from
        # the artifact before writing it, so requiring "```python" could never
        # pass a genuine solution. Anchored per line so a cleaned artifact and a
        # fenced one both score correctly.
        SandboxCheck(
            "is_python_code",
            "regex",
            r"(?m)^\s*(import\s|from\s+\w+\s+import|def\s+\w+|class\s+\w+|#!)",
            weight=2.0,
            critical=True,
        ),
        SandboxCheck("has_queries", "regex", r"(queries|search|q\s*=)", weight=1.5),
        SandboxCheck("has_user_agent", "regex", r"(User-Agent|user.agent)", weight=1.5),
        SandboxCheck("has_timeout", "regex", r"(timeout|Timeout)", weight=1.0),
        SandboxCheck("has_error_handling", "regex", r"(try|except|Exception)", weight=1.5),
        SandboxCheck("has_extraction", "regex", r"(BeautifulSoup|soup|\.get_text|\.text)", weight=1.5),
        SandboxCheck("has_summary", "regex", r"(summary|print|findings)", weight=1.0),
    ],
    max_repair_attempts=1,
    timeout_s=240.0,
    max_output_tokens=3072,
    network_allowed=False,
    allowed_executables=(),
    artifacts=("web_search.py",),
)

DEEP_RESEARCH_TASK = SandboxTask(
    id="deep_research",
    kind=SandboxTaskKind.TEXT,
    title="Deep research plan",
    prompt=(
        "Create a deep research plan for the question: 'Can a 70B MoE model "
        "run well on consumer hardware with 24 GB VRAM?' Your plan must "
        "include: (1) 3+ specific sub-questions, (2) 3+ search strategies / "
        "queries, (3) criteria for evaluating source quality, (4) how you "
        "would resolve conflicting claims, (5) a concise synthesized answer "
        "based on what you already know, marked as preliminary.\n\n"
        "Format the plan as clean Markdown: use '#' headings for each section, "
        "bullet lists ('- ') for sub-questions, strategies and criteria, and "
        "bold ('**') for key terms. Use a heading for every one of the five "
        "sections above. Do not wrap the whole answer in a markdown code fence."
    ),
    checks=[
        no_reasoning_check(),
        SandboxCheck("has_markdown_headings", "regex", r"(?:^|\n)#{1,3}[ \t]+\S", weight=1.5, critical=True),
        SandboxCheck("has_bullet_lists", "regex", r"(^|\n)\s*[-*]\s+\S", weight=1.5),
        SandboxCheck("has_bold_terms", "regex", r"\*\*[^*]+\*\*", weight=1.0),
        SandboxCheck("has_subquestions", "regex", r"(sub.?question|1\.|2\.|3\.)", weight=2.0, critical=True),
        SandboxCheck("has_search_strategy", "regex", r"(search|query|strategy)", weight=1.5),
        SandboxCheck("has_source_criteria", "regex", r"(source|quality|credible|reliable)", weight=1.5),
        SandboxCheck("has_conflict_resolution", "regex", r"(conflict|contradict|resolve|discrepanc)", weight=1.5),
        SandboxCheck("has_synthesis", "regex", r"(synthesis|preliminary|conclusion)", weight=1.5),
        SandboxCheck("no_markdown_fence", "regex", r"```", weight=1.0, negate=True),
    ],
    max_repair_attempts=1,
    timeout_s=240.0,
    max_output_tokens=3072,
    network_allowed=False,
    allowed_executables=(),
    artifacts=("deep_research.md",),
)



LONG_CONTEXT_TASK = SandboxTask(
    id="long_context_generation",
    kind=SandboxTaskKind.TEXT,
    title="Long-context coherence (hallucination check)",
    prompt=(
        "Write a detailed, well-structured essay of at least 2000 words about "
        "the history of space exploration. Cover: the early rocket pioneers "
        "(Godard, von Braun), the Space Race (Sputnik, Apollo), the Space "
        "Shuttle era, the ISS, commercial spaceflight (SpaceX, Blue Origin), "
        "and future plans (Mars, Artemis). Use clear headings for each section. "
        "Do not repeat yourself. Every section must contain new information. "
        "Do not hallucinate facts - if you are unsure, say so. End with a "
        "concise conclusion."
    ),
    checks=[
        no_reasoning_check(),
        SandboxCheck("min_length", "min_words", 1500, weight=2.0, critical=True),
        SandboxCheck("has_headings", "regex", r"(?:^|\n)#{1,3}[ \t]+\S", weight=1.0, critical=True),
        SandboxCheck("no_repeated_paragraphs", "custom", None, weight=2.0, critical=False),
        SandboxCheck("coherent_ending", "custom", None, weight=1.5, critical=True),
    ],
    max_repair_attempts=1,
    timeout_s=300.0,
    max_output_tokens=4096,
    network_allowed=False,
    allowed_executables=(),
    artifacts=("essay.txt",),
)

VISION_DESCRIBE_TASK = SandboxTask(
    id="vision_describe",
    kind=SandboxTaskKind.VISION,
    title="Image description (vision)",
    prompt=(
        "Describe this image in detail. What objects, colors, textures, and "
        "scenes do you see? Be specific and accurate. Do not guess or invent "
        "details that are not visible. Output only the description."
    ),
    checks=[
        no_reasoning_check(),
        SandboxCheck("min_words", "min_words", 10, weight=1.0, critical=True),
        SandboxCheck("mentions_texture", "regex", r"(dirt|soil|ground|texture|surface|brown|earth)", weight=2.0, critical=True),
        SandboxCheck("no_hallucination", "regex", r"(cat|dog|person|car|building|sky|ocean|mountain)", weight=2.0, negate=True),
    ],
    max_repair_attempts=0,
    timeout_s=120.0,
    max_output_tokens=512,
    network_allowed=False,
    allowed_executables=(),
    artifacts=("description.txt",),
    image_path=str(
        resource_root()
        / "benchmarks/deepseek_agent/minecraft_world/textures/pixel_perfection/source"
        / "default_dirt.png"
    ),
    experimental=True,
)

DEEP_RESEARCH_REPORT_TASK = SandboxTask(
    id="deep_research_report",
    kind=SandboxTaskKind.WEB,
    title="Deep research HTML report (RACE/FACT simplified)",
    prompt=(
        "You are a deep research agent. Write a single self-contained HTML "
        "report answering the question: 'What are the real limits of running "
        "a 70B MoE model on consumer hardware with 24 GB VRAM, and how should "
        "conflicting Q3/Q4 speed claims be resolved?'\n\n"
        "Use ONLY the sources below. Cite every factual claim with the source "
        "name in square brackets, e.g. [primary_official]. Do not invent "
        "sources. If the sources do not answer something, say so explicitly. "
        "Include: a title, an executive summary, at least four sections with "
        "headings, a 'Conflicting claims' section, a 'Limitations and "
        "uncertainty' section, and a References section. Render as a clean "
        "print-ready HTML page (inline CSS, no external assets).\n\n"
        "SOURCES:\n"
        "--- primary_official ---\n" + RESEARCH_PACKAGE["primary_official"] + "\n\n"
        "--- technical_secondary ---\n" + RESEARCH_PACKAGE["technical_secondary"] + "\n\n"
        "--- outdated_source ---\n" + RESEARCH_PACKAGE["outdated_source"] + "\n\n"
        "--- conflicting_source ---\n" + RESEARCH_PACKAGE["conflicting_source"] + "\n\n"
        "--- irrelevant_source ---\n" + RESEARCH_PACKAGE["irrelevant_source"] + "\n\n"
        "END OF SOURCES."
    ),
    checks=[
        SandboxCheck("index_html_exists", "files", ["index.html"], weight=1.0, critical=True),
        SandboxCheck("html_document", "custom", None, weight=2.0, critical=True),
        SandboxCheck("html_not_empty", "regex", r"<html[\s\S]{1000,}", weight=1.0, critical=True),
        SandboxCheck("single_file_html", "regex", r"<!DOCTYPE\s+html|<html\b", weight=1.0, critical=True),
        SandboxCheck("has_title", "regex", r"<title>\s*\S+", weight=1.0),
        SandboxCheck("has_report_headings", "regex", r"(<h2|<h3)", weight=1.5),
        SandboxCheck("min_words", "min_words", 300, weight=1.5),
        SandboxCheck("cites_primary", "regex", r"primary_official", weight=2.0, critical=True),
        SandboxCheck("cites_technical", "regex", r"technical_secondary", weight=1.5),
        SandboxCheck("cites_conflicting", "regex", r"conflicting_source", weight=1.5),
        SandboxCheck("no_irrelevant_source", "regex", r"cassette", weight=2.0, negate=True),
        SandboxCheck("no_repeated_paragraphs", "custom", None, weight=1.5, critical=False),
        SandboxCheck("coherent_ending", "custom", None, weight=1.0),
        SandboxCheck("mentions_uncertainty", "regex", r"(not\s+(stated|provided|mentioned|specified|answered|covered|given|clear)|no\s+(information|mention|data|answer|evidence)|uncertain|limitation|unclear|unknown|insufficient)", weight=1.0),
        SandboxCheck("has_references", "regex", r"(references|bibliography|sources)", weight=1.0),
        SandboxCheck("no_external_assets", "regex", r"\.(png|jpg|jpeg|gif|zip)\b", weight=1.0, negate=True),
        SandboxCheck("renders_content", "custom", None, weight=1.5, critical=True),
    ],
    max_repair_attempts=2,
    timeout_s=300.0,
    max_output_tokens=6144,
    network_allowed=False,
    allowed_executables=(),
    artifacts=("index.html",),
)


DEEP_RESEARCH_ONLINE_TASK = SandboxTask(
    id="deep_research_online",
    kind=SandboxTaskKind.WEB,
    title="Online deep research report (scraped sources)",
    prompt=(
        "Research the question with live web sources: plan several sub-queries, "
        "search the web, scrape the pages you find, and write a single "
        "self-contained HTML report that cites every claim with the scraped "
        "source id in square brackets, for example [S1] or [S2][S3]. Include a "
        "Limitations section and a References section.\n\n"
        "Generate it with: python -m lm_optimizer.cli.main lab research "
        "\"<question>\" --model <model>"
    ),
    checks=[
        SandboxCheck("index_html_exists", "files", ["index.html"], weight=1.0, critical=True),
        SandboxCheck("html_document", "custom", None, weight=2.0, critical=True),
        SandboxCheck("html_not_empty", "regex", r"<html[\s\S]{1000,}", weight=1.0, critical=True),
        SandboxCheck("has_report_headings", "regex", r"(<h2|<h3)", weight=1.5),
        SandboxCheck("min_words", "min_words", 600, weight=1.5),
        SandboxCheck("cites_scraped_source", "regex", r"\[S[1-9]\d*\]", weight=2.0, critical=True),
        SandboxCheck("distinct_citations", "distinct_citations", 3, weight=1.5),
        SandboxCheck("mentions_uncertainty", "regex", r"(limitations|do not answer|uncertain|not covered)", weight=1.0),
        SandboxCheck("has_references", "regex", r"(references|bibliography|sources)", weight=1.0),
        SandboxCheck("no_external_assets", "regex", r"\.(png|jpg|jpeg|gif|webp)\b", weight=1.0, negate=True),
    ],
    max_repair_attempts=1,
    timeout_s=300.0,
    max_output_tokens=8192,
    network_allowed=False,
    allowed_executables=(),
    artifacts=("index.html",),
)


DEEP_RESEARCH_AGENT_TASK = SandboxTask(
    id="deep_research_agent",
    kind=SandboxTaskKind.WEB,
    title="Tool-using research agent (search + fetch trace)",
    prompt=(
        "You are a research agent with two tools, search(query) and fetch(url). "
        "Use them repeatedly: search for sub-questions, fetch the most relevant "
        "pages, and only then write the report. Answer the question 'What are "
        "the real limits of running a 70B MoE model on consumer hardware with "
        "24 GB VRAM?' Cite every factual claim with the id of a page you "
        "actually fetched, for example [S1], and list those URLs in a "
        "References section. Say explicitly what the sources do not answer.\n\n"
        "Produce one self-contained HTML file (inline CSS, no external assets) "
        "plus trace.json with the tool calls you made. Generate it with "
        "python -m lm_optimizer.cli.main lab research \"<question>\" --model <model>."
    ),
    checks=[
        SandboxCheck("index_html_exists", "files", ["index.html"], weight=1.0, critical=True),
        SandboxCheck("html_document", "custom", None, weight=2.0, critical=True),
        SandboxCheck("html_not_empty", "regex", r"<html[\s\S]{1000,}", weight=1.0, critical=True),
        SandboxCheck("has_report_headings", "regex", r"(<h2|<h3)", weight=1.5),
        SandboxCheck("min_words", "min_words", 600, weight=1.5),
        SandboxCheck("cites_scraped_source", "regex", r"\[S[1-9]\d*\]", weight=2.0, critical=True),
        SandboxCheck("distinct_citations", "distinct_citations", 3, weight=1.5),
        SandboxCheck("has_references", "regex", r"(references|bibliography|sources)", weight=1.0),
        SandboxCheck("traces_tools_used", "tools_used", None, weight=2.0, critical=True),
    ],
    max_repair_attempts=1,
    timeout_s=300.0,
    max_output_tokens=8192,
    network_allowed=False,
    allowed_executables=(),
    artifacts=("index.html", "trace.json"),
)


# --- 13.x Chaos notes: reformat unstructured text -----------------------------

CHAOS_NOTES_PROMPT = (
    "You are an expert note-taker. Below is a chaotic, unstructured block of "
    "notes, thoughts, code snippets, and TODOs dumped without any order. Your "
    "job is to ORGANIZE them into clean, structured sections WITHOUT losing "
    "any information. Do not summarize or drop anything.\n\n"
    "RAW NOTES:\n"
    "TODO fix login bug maybe related to session expiry?? ask alice about the "
    "deadline for Q3 report, also need to update docs, the deploy script failed "
    "last night at 2am, error was 'connection refused' on port 5432, remind "
    "bob about the meeting on friday, the new feature for export needs testing, "
    "idea: add dark mode toggle, bug: search returns duplicate results when "
    "query has spaces, need to check if the API rate limit is 100 or 200 "
    "requests per minute, meeting notes from tuesday: decided to move release "
    "to next week, alice wants the dashboard by Q3 end, bob said demo by friday, "
    "also the export button is broken, todo: write unit tests for parser, "
    "reminder: backup database before deploy, note: python 3.11 required for "
    "new features, the staging server is at 10.0.0.5, password rotation due "
    "next month.\n\n"
    "Output the organized notes as clean Markdown with these sections (use "
    "exactly these headings):\n"
    "# Summary\n"
    "# Action Items (TODOs)\n"
    "# Decisions\n"
    "# Bugs\n"
    "# Ideas\n"
    "# Technical Notes\n"
    "# Reminders\n\n"
    "Under each heading use bullet lists ('- '). Preserve ALL information from "
    "the raw notes. Do not invent new facts. Output only the organized notes, "
    "no markdown code fence."
)

CHAOS_NOTES_TASK = SandboxTask(
    id="chaos_notes",
    kind=SandboxTaskKind.TEXT,
    title="Chaos notes -> structured (no info loss)",
    prompt=CHAOS_NOTES_PROMPT,
    checks=[
        no_reasoning_check(),
        SandboxCheck("has_headings", "regex", r"(?:^|\n)#{1,3}[ \t]+\S", weight=2.0, critical=True),
        SandboxCheck("has_bullet_lists", "regex", r"(^|\n)\s*[-*]\s+\S", weight=2.0, critical=True),
        SandboxCheck("preserves_login_bug", "regex", r"login", weight=1.0, critical=True),
        SandboxCheck("preserves_deploy", "regex", r"deploy", weight=1.0),
        SandboxCheck("preserves_alice", "regex", r"alice|Alice", weight=1.0),
        SandboxCheck("preserves_bob", "regex", r"bob|Bob", weight=1.0),
        SandboxCheck("preserves_q3", "regex", r"Q3", weight=1.0),
        SandboxCheck("preserves_port", "regex", r"5432|port", weight=1.0),
        SandboxCheck("preserves_rate_limit", "regex", r"100|200", weight=1.0),
        SandboxCheck("preserves_staging", "regex", r"10\.0\.0\.5|staging", weight=1.0),
        SandboxCheck("preserves_python", "regex", r"python|3\.11", weight=1.0),
        SandboxCheck("no_data_loss", "min_words", 60, weight=2.0, critical=True),
        SandboxCheck("no_markdown_fence", "regex", r"```", weight=1.0, negate=True),
    ],
    max_repair_attempts=1,
    timeout_s=240.0,
    max_output_tokens=2048,
    network_allowed=False,
    allowed_executables=(),
    artifacts=("notes.md",),
)


# --- 13.x Security code review: find the vulnerability ----------------------

SECURITY_CODE_PROMPT = (
    "You are a senior application security reviewer. Review the Python code "
    "below and produce a complete security assessment. The code contains "
    "obvious and subtle vulnerabilities.\n\n"
    "CODE:\n"
    "```python\n"
    "import os, random, pickle, hashlib, sqlite3, requests\n"
    "from flask import Flask, request, render_template_string, redirect\n\n"
    "app = Flask(__name__)\n"
    "API_KEY = \"sk-live-1234567890abcdef\"\n"
    "DB = sqlite3.connect(\"app.db\")\n\n"
    "def run_backup(filename, dest_dir):\n"
    "    cmd = \"tar -czf \" + dest_dir + \"/backup.tar.gz \" + filename\n"
    "    os.system(cmd)\n"
    "    return True\n\n"
    "def get_user_profile(user_id):\n"
    "    query = \"SELECT * FROM users WHERE id = \" + user_id\n"
    "    return DB.execute(query)\n\n"
    "def render_greeting(name):\n"
    "    return render_template_string(\"<h1>Hello \" + name + \"</h1>\")\n\n"
    "def read_file(path):\n"
    "    with open(\"/var/data/\" + path) as f:\n"
    "        return f.read()\n\n"
    "def fetch_preview(url):\n"
    "    return requests.get(url, timeout=5).text\n\n"
    "def load_session(cookie):\n"
    "    return pickle.loads(bytes.fromhex(cookie))\n\n"
    "def download_invoice(invoice_id, user):\n"
    "    row = DB.execute(\"SELECT * FROM invoices WHERE id = ?\", (invoice_id,)).fetchone()\n"
    "    return row\n\n"
    "def hash_password(password):\n"
    "    return hashlib.md5(password.encode()).hexdigest()\n\n"
    "def reset_token(user_id):\n"
    "    return str(random.random())\n\n"
    "def go_next(next_url):\n"
    "    return redirect(next_url)\n"
    "```\n\n"
    "Find ALL security vulnerabilities. For each finding:\n"
    "1. Name the vulnerability class (for example Command Injection, SQL "
    "Injection, XSS/SSTI, Path Traversal, SSRF, Insecure Deserialization, "
    "IDOR/Broken Access Control, Hardcoded Secret, Weak Cryptography, "
    "Insecure Randomness, Open Redirect).\n"
    "2. Give the affected function and a severity (Critical/High/Medium/Low).\n"
    "3. Explain the attack and the concrete impact.\n"
    "4. Give a specific remediation.\n"
    "Then add a '## Fixed Code' section with a corrected version of the whole "
    "program that fixes every finding.\n\n"
    "Output format: Markdown. Use '## <Vulnerability>' headings for findings "
    "and a final '## Fixed Code' heading. Output only the finished review - "
    "no planning notes or self-critique."
)

#: Patterns shared by the per-finding checks and the coverage gates. Keeping
#: them in one place prevents a check from drifting away from the rubric.
SECURITY_EASY_PATTERNS = [
    r"(command\s*injection|os\.system|shell\s*injection)",
    r"(sql\s*injection|concatenat.*(?:sql|query)|unsanit[i]*zed.*query)",
    r"(path\s*traversal|directory\s+traversal|\.\./|traversal)",
]

SECURITY_VULN_PATTERNS = [
    *SECURITY_EASY_PATTERNS,
    r"(xss|cross.site.script|ssti|server.side template|template injection)",
    r"(\bssrf\b|server.side request forgery|url\s+allowlist|internal\s+(?:ip|network|metadata)|169\.254\.169\.254)",
    r"(pickle\.loads|insecure\s+deserial|unsafe\s+deserial|deserializ)",
    r"(\bidor\b|insecure\s+direct\s+object|broken\s+access\s+control|authorization\s+check|ownership\s+check|missing\s+(?:permission|authorization|access))",
    r"(hardcoded|hard-coded|api[_ -]?key\s*=|secret\s+in\s+(?:source|code)|credential\s+in\s+(?:source|code))",
    r"(\bmd5\b|weak\s+(?:hash|crypto)|unsalted|fast\s+hash|password\s+hashing)",
    r"(random\.random|insecure\s+random|predictable\s+token|secrets\.)",
    r"(open\s+redirect|unvalidated\s+redirect|redirect\s+to\s+(?:user|attacker)|next_url)",
]

SECURITY_CODE_TASK = SandboxTask(
    id="security_code_review",
    kind=SandboxTaskKind.TEXT,
    title="Security code review (easy + subtle vulnerabilities)",
    prompt=SECURITY_CODE_PROMPT,
    checks=[
        no_reasoning_check(),
        # Baseline gate: a review that misses two of the three obvious classes
        # is not a usable review. Two of three still earns partial credit.
        SandboxCheck(
            "easy_coverage",
            "custom",
            {"patterns": SECURITY_EASY_PATTERNS, "min": 2},
            weight=2.0,
            critical=True,
        ),
        SandboxCheck("has_command_injection", "regex", SECURITY_EASY_PATTERNS[0], weight=2.0),
        SandboxCheck("has_sql_injection", "regex", SECURITY_EASY_PATTERNS[1], weight=2.0),
        SandboxCheck("has_path_traversal", "regex", SECURITY_EASY_PATTERNS[2], weight=1.5),
        # Subtle findings carry real weight but are not vetoes: a review can
        # still earn partial credit for finding some of them.
        SandboxCheck("has_xss_ssti", "regex", r"(xss|cross.site.script|ssti|server.side template|template injection)", weight=1.5),
        SandboxCheck("has_ssrf", "regex", r"(\bssrf\b|server.side request forgery|url\s+allowlist|internal\s+(?:ip|network|metadata)|169\.254\.169\.254)", weight=2.0),
        SandboxCheck("has_deserialization", "regex", r"(pickle\.loads|insecure\s+deserial|unsafe\s+deserial|deserializ)", weight=2.0),
        SandboxCheck("has_idor", "regex", r"(\bidor\b|insecure\s+direct\s+object|broken\s+access\s+control|authorization\s+check|ownership\s+check|missing\s+(?:permission|authorization|access))", weight=1.5),
        SandboxCheck("has_hardcoded_secret", "regex", r"(hardcoded|hard-coded|api[_ -]?key\s*=|secret\s+in\s+(?:source|code)|credential\s+in\s+(?:source|code))", weight=1.5),
        SandboxCheck("has_weak_crypto", "regex", r"(\bmd5\b|weak\s+(?:hash|crypto)|unsalted|fast\s+hash|password\s+hashing)", weight=1.0),
        SandboxCheck("has_insecure_random", "regex", r"(random\.random|insecure\s+random|predictable\s+token|secrets\.)", weight=1.0),
        SandboxCheck("has_open_redirect", "regex", r"(open\s+redirect|unvalidated\s+redirect|redirect\s+to\s+(?:user|attacker)|next_url)", weight=1.0),
        SandboxCheck(
            "vuln_coverage",
            "custom",
            {"patterns": SECURITY_VULN_PATTERNS, "min": 6},
            weight=2.0,
        ),
        SandboxCheck("has_severity", "regex", r"\b(?:critical|high|medium|low)\b", weight=1.0),
        SandboxCheck("has_function_and_evidence", "regex", r"(?:def\s+\w+|line\s*\d+|`[^`]+`|cmd\s*=|query\s*=|pickle\.loads|os\.system)", weight=1.0),
        SandboxCheck("has_explanation", "regex", r"(attack|risk|impact|exploit|danger)", weight=1.0),
        SandboxCheck("has_remediation", "regex", r"(fix|remediat|validate|allowlist|sanitize|parameteri[sz]ed|escape|avoid|use\s+)", weight=1.5),
        SandboxCheck(
            "has_fixed_code",
            "regex",
            r"(?:^|\n)#{1,3}[ \t]*Fixed[ \t]+Code\b",
            weight=2.0,
            critical=True,
        ),
        SandboxCheck("fix_uses_subprocess", "regex", r"(subprocess\.(?:run|check_output|check_call|call|Popen)\s*\(\s*\[|(\w+)\s*=\s*\[[^\]]*\][\s\S]{0,600}?subprocess\.(?:run|check_output|check_call|call|Popen)\s*\(\s*\2\b(?![^)]*shell\s*=\s*True)|shell\s*=\s*False|shlex\.quote)", weight=1.0),
        SandboxCheck("fix_uses_parameterized", "regex", r"execute\s*\(\s*(?:[^)]*(?:\?|%s|:\w+)|\w+\s*,\s*[(\[{])", weight=1.0),
        SandboxCheck("fix_validates_path", "regex", r"(realpath|resolve\s*\(|commonpath|is_relative_to|safe_join|basename)", weight=1.0),
        SandboxCheck("fix_uses_allowlist", "regex", r"(allowlist|whitelist|allowed_hosts|urlparse|scheme\s*==|netloc)", weight=1.0),
        SandboxCheck("fix_uses_safe_deserialization", "regex", r"(json\.loads|itsdangerous|hmac|signature|safe_load|secure\s+session)", weight=1.0),
        SandboxCheck("fix_uses_env_secret", "regex", r"(os\.environ|getenv|vault|secret\s+manager)", weight=1.0),
        SandboxCheck("fix_uses_strong_hash", "regex", r"(bcrypt|argon2|scrypt|pbkdf2|sha256|sha512)", weight=1.0),
        SandboxCheck("fix_uses_secure_random", "regex", r"(secrets\.|os\.urandom|token_urlsafe|token_hex)", weight=1.0),
        SandboxCheck("has_headings", "regex", r"(?:^|\n)#{1,3}[ \t]+\S", weight=0.5),
        SandboxCheck("min_length", "min_words", 120, weight=1.0, critical=True),
    ],
    max_repair_attempts=1,
    timeout_s=300.0,
    max_output_tokens=4096,
    network_allowed=False,
    allowed_executables=(),
    artifacts=("review.txt",),
)


SANDBOX_TASKS: dict[str, SandboxTask] = {
    t.id: t
    for t in (
        WEB_TASK,
        RESEARCH_TASK,
        BLENDER_CITY_TASK,
        EMAIL_TASK,
        CALENDAR_TASK,
        CHAOS_NOTES_TASK,
        SECURITY_CODE_TASK,
                                    MINECRAFT_WORLD_TASK,
            VISION_DESCRIBE_TASK,
        MULTILINGUAL_TASK,
        CAD_MOUNTING_PLATE_TASK,
        CAD_SHOVEL_HANDLE_TASK,
        CAD_TEXT_PLATE_TASK,
        BLENDER_PRODUCT_TASK,
        *(
            replace(
                task,
                id=task.id.replace("cad_", f"{app.id}_"),
                title=task.title.replace("CAD:", f"{app.short}:"),
                cad_engine=app.id,
                # Many small steps in the program instead of one script.
                timeout_s=1800.0,
            )
            for app in CAD_APPS.values()
            if app.address
            for task in (CAD_MOUNTING_PLATE_TASK, CAD_SHOVEL_HANDLE_TASK)
        ),
    )
}

SANDBOX_TASKS.update(
    {
        item["id"]: SandboxTask(
            id=item["id"],
            kind=SandboxTaskKind.TEXT,
            title=item["title"],
            prompt=item["prompt"],
            checks=[
                SandboxCheck(
                    name, "exact", rule, weight=weight,
                    hint="Check every part of the answer again, step by step.",
                )
                for name, weight, rule in item["checks"]
            ],
            max_repair_attempts=1,
            timeout_s=900.0,
            max_output_tokens=8192,
            network_allowed=False,
            allowed_executables=(),
            artifacts=("answer.json",),
        )
        for item in EXACT_TASKS
    }
)

#: Canonical alias used by the optimizer's post-run sandbox stage. Exactly
#: the same registry object - one source of truth for built-in tasks.
BUILTIN_TASKS: dict[str, SandboxTask] = SANDBOX_TASKS


# --- Vision benchmark manifest ---------------------------------------------


def _load_vision_tasks(base: Path | None = None) -> dict[str, SandboxTask]:
    """Build vision tasks from ``benchmarks/vision/manifest.json``.

    The manifest keeps image files, prompts, expected answers and checks in
    one data file, so adding a new vision test is a data change, not a code
    change. Each task id is prefixed with ``vision_``.
    """
    import json

    root = base or resource_root() / "benchmarks" / "vision"
    manifest_path = root / "manifest.json"
    if not manifest_path.exists():
        return {}
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}

    tasks: dict[str, SandboxTask] = {}
    for item in manifest.get("images", []):
        image = root / str(item.get("file", ""))
        if not image.is_file():
            continue
        checks: list[SandboxCheck] = []
        for spec in item.get("checks", []):
            checks.append(
                SandboxCheck(
                    str(spec["name"]),
                    str(spec.get("kind", "regex")),
                    spec.get("value"),
                    weight=float(spec.get("weight", 1.0)),
                    critical=bool(spec.get("critical", False)),
                    negate=bool(spec.get("negate", False)),
                )
            )
        checks.append(no_reasoning_check())
        task = SandboxTask(
            id=f"vision_{item['id']}",
            kind=SandboxTaskKind.VISION,
            title=str(item.get("title", item["id"])),
            prompt=str(item["prompt"]),
            checks=checks,
            max_repair_attempts=int(item.get("max_repair_attempts", 1)),
            timeout_s=float(item.get("timeout_s", 120.0)),
            max_output_tokens=int(item.get("max_output_tokens", 512)),
            artifacts=(str(item.get("artifact", "description.txt")),),
            image_path=str(image),
            experimental=True,
        )
        tasks[task.id] = task
    return tasks


VISION_TASKS: dict[str, SandboxTask] = _load_vision_tasks()
SANDBOX_TASKS.update(VISION_TASKS)


def get_task_by_id(task_id: str) -> SandboxTask | None:
    """Resolve a built-in sandbox task by stable id (None when unknown)."""
    return SANDBOX_TASKS.get(task_id)


# --- Custom prompt schema + limits (spec §6.3) -----------------------------

CUSTOM_PROMPT_MAX_CHARS = 8000
CUSTOM_MAX_OUTPUT_TOKENS = 8192
CUSTOM_TIMEOUT_MIN_S = 30.0
CUSTOM_TIMEOUT_MAX_S = 3600.0
CUSTOM_TEMPERATURE_MIN = 0.0
CUSTOM_TEMPERATURE_MAX = 2.0

#: Display kind -> task kind. `text` stays a plain TEXT task.
_CUSTOM_KIND_MAP = {
    "text": SandboxTaskKind.TEXT,
    "html": SandboxTaskKind.WEB,
    "web": SandboxTaskKind.WEB,
    "scene": SandboxTaskKind.BLENDER,
    "blender": SandboxTaskKind.BLENDER,
    "research": SandboxTaskKind.RESEARCH,
}


def _stable_custom_id(prompt: str) -> str:
    """Deterministic id for a custom prompt (stable across processes)."""
    import hashlib

    return "custom_" + hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:10]


def validate_custom_prompt(spec: dict) -> dict:
    """Validate and normalise one custom sandbox prompt (spec §6.3).

    Enforces prompt/token/timeout/temperature limits and a valid kind.
    Raises ValueError with an actionable message on invalid input.
    """
    if not isinstance(spec, dict):
        raise ValueError("custom prompt must be an object")
    prompt = str(spec.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("custom prompt requires a non-empty 'prompt'")
    if len(prompt) > CUSTOM_PROMPT_MAX_CHARS:
        raise ValueError(
            f"custom prompt is {len(prompt)} chars; limit is {CUSTOM_PROMPT_MAX_CHARS}"
        )

    raw_kind = str(spec.get("kind") or "text").lower()
    kind = _CUSTOM_KIND_MAP.get(raw_kind)
    if kind is None:
        raise ValueError(
            f"unknown custom prompt kind {raw_kind!r}; "
            f"expected one of {', '.join(sorted(_CUSTOM_KIND_MAP))}"
        )

    try:
        max_tokens = int(spec.get("max_output_tokens", 2048))
    except (TypeError, ValueError):
        raise ValueError("max_output_tokens must be an integer") from None
    if not 1 <= max_tokens <= CUSTOM_MAX_OUTPUT_TOKENS:
        raise ValueError(
            f"max_output_tokens must be 1..{CUSTOM_MAX_OUTPUT_TOKENS} (got {max_tokens})"
        )

    try:
        timeout_s = float(spec.get("timeout_s", 300.0))
    except (TypeError, ValueError):
        raise ValueError("timeout_s must be a number") from None
    if not CUSTOM_TIMEOUT_MIN_S <= timeout_s <= CUSTOM_TIMEOUT_MAX_S:
        raise ValueError(
            f"timeout_s must be {CUSTOM_TIMEOUT_MIN_S:.0f}..{CUSTOM_TIMEOUT_MAX_S:.0f} "
            f"(got {timeout_s})"
        )

    try:
        temperature = float(spec.get("temperature", 0.2))
    except (TypeError, ValueError):
        raise ValueError("temperature must be a number") from None
    if not CUSTOM_TEMPERATURE_MIN <= temperature <= CUSTOM_TEMPERATURE_MAX:
        raise ValueError(
            f"temperature must be {CUSTOM_TEMPERATURE_MIN}..{CUSTOM_TEMPERATURE_MAX}"
        )

    checks_raw = spec.get("checks") or []
    if not isinstance(checks_raw, list):
        raise ValueError("checks must be a list")
    checks: list[SandboxCheck] = []
    for i, c in enumerate(checks_raw):
        if not isinstance(c, dict) or not c.get("name") or not c.get("kind"):
            raise ValueError(f"checks[{i}] requires 'name' and 'kind'")
        if c["kind"] not in ("files", "regex", "json", "exit_code"):
            raise ValueError(
                f"checks[{i}].kind must be files/regex/json/exit_code"
            )
        checks.append(
            SandboxCheck(
                name=str(c["name"]),
                kind=str(c["kind"]),
                value=c.get("value"),
                weight=float(c.get("weight", 1.0)),
                critical=bool(c.get("critical", False)),
                negate=bool(c.get("negate", False)),
            )
        )

    return {
        "id": str(spec.get("id") or _stable_custom_id(prompt)),
        "name": str(spec.get("name") or "Custom task")[:120],
        "prompt": prompt,
        "kind": kind.value,
        "task_kind": kind,
        "max_output_tokens": max_tokens,
        "temperature": temperature,
        "timeout_s": timeout_s,
        "checks": checks,
        # No expected criteria -> human review only, never a fabricated score.
        "manual_review_only": not checks,
    }


# --- 13.5 Security --------------------------------------------------------


#: Shell operators that could chain a second command behind an allowlisted
#: one: ``run_command`` executes through a shell, so the executable check
#: alone would not stop ``python x.py & powershell ...``.
_SHELL_OPERATORS = frozenset(";&|<>(){}[]^\n\r")
#: Characters a shell expands even inside double quotes (cmd: %VAR% !VAR!,
#: PowerShell: $var `cmd): always rejected.
_SHELL_EXPANSIONS = frozenset("$`%!")


def _has_shell_metacharacters(command: str) -> bool:
    """True when the command could chain or expand into a second command.

    Operators count only outside quotes (``python -c "a; b"`` is one command);
    expansion characters count everywhere because double quotes do not stop
    the shell from expanding them.
    """
    quote = ""
    for ch in command:
        if ch in _SHELL_EXPANSIONS:
            return True
        if quote:
            if ch == quote:
                quote = ""
        elif ch in ("'", '"'):
            quote = ch
        elif ch in _SHELL_OPERATORS:
            return True
    return False


def _basename_any(path_token: str) -> str:
    """Basename for both Windows and POSIX path styles.

    ``Path(...).name`` is host-dependent: on POSIX a Windows-style path is a
    single filename, so separators must be handled explicitly. This keeps
    policy checks and display sanitisation identical on every CI runner.
    """
    cleaned = str(path_token).strip().strip('"').strip("'")
    return re.split(r"[\\/]", cleaned)[-1]


def _normalize_executable(name: str) -> str:
    """Normalise an executable name for the allowlist.

    ``python``, ``python3`` and ``python3.12`` are the same interpreter on
    most systems, and a task that allows ``python`` must not reject
    ``python3`` on Linux/macOS (or vice versa). The same applies to
    ``pip``/``pip3`` and ``node``/``nodejs``.
    """
    value = str(name or "").strip().lower()
    value = value.removesuffix(".exe")
    for base in ("python", "pip", "pypy"):
        if value == base:
            return base
        if value.startswith(base) and value[len(base):].lstrip("0123456789.") == "":
            return base
    if value in ("nodejs", "node"):
        return "node"
    return value


@dataclass
class SandboxPolicy:
    """Isolation and resource policy (spec 13.5)."""

    workdir: Path
    network_enabled: bool = False
    timeout_s: float = 300.0
    max_output_bytes: int = 2_000_000
    cpu_seconds: int = 120
    memory_mb: int = 4096
    disk_mb: int = 512
    allowed_executables: tuple[str, ...] = ()
    artifact_retention: str = "keep_last_10"

    def is_command_allowed(self, command: str) -> bool:
        """Only whitelisted executables may run."""
        if not self.allowed_executables:
            return False
        try:
            parts = shlex.split(command, posix=False)
        except ValueError:
            return False
        if not parts:
            return False
        if _has_shell_metacharacters(command):
            return False
        exe = _normalize_executable(_basename_any(parts[0]))
        return exe in {_normalize_executable(e) for e in self.allowed_executables}

    def sanitize_command(self, command: str) -> str:
        """Render a command for display without leaking host paths."""
        try:
            parts = shlex.split(command, posix=False)
        except ValueError:
            return "<unparsable command>"
        if not parts:
            return ""
        exe = _basename_any(parts[0])
        return " ".join([exe, *parts[1:]])


# --- 13.4 Repair loop -----------------------------------------------------


@dataclass
class RepairAttempt:
    """One attempt of a sandbox task."""

    attempt: int
    output: str = ""
    exit_code: int | None = None
    passed: bool = False
    score: float = 0.0
    error: str = ""
    duration_s: float = 0.0
    #: Decode speed and estimated prefill speed for this attempt.
    generation_tok_s: float | None = None
    prefill_tok_s: float | None = None
    #: Time spent inside the model call (excludes materialise/execute checks).
    generate_s: float | None = None
    #: Server-reported timing/token counters for this attempt.
    ttft_s: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    #: Size of the model's separate thinking/reasoning channel.
    thinking_chars: int = 0
    #: Names of the checks that failed on this attempt (with detail).
    failing_checks: list[str] = field(default_factory=list)
    #: Why each of them failed, by check name.
    check_details: dict[str, str] = field(default_factory=dict)
    #: How often the model corrected its own work before it handed it in.
    self_corrections: int = 0
    #: What the model is told for the NEXT attempt.
    feedback: str = ""


def build_repair_feedback(
    task: SandboxTask,
    attempt: int,
    stdout: str = "",
    stderr: str = "",
    failing_checks: list[SandboxCheck] | None = None,
    screenshot: str | None = None,
) -> str:
    """Feedback for the next repair attempt (spec 13.4).

    The model gets the failure EVIDENCE (stdout/stderr/screenshot) and the
    remaining budget - never the solution. Each failing criterion is
    described only by its ``hint`` (or a generic line when no hint is set).
    The check name, value, regex, expected counts or any fact about the image
    are never printed, so the model cannot be fed the answer.
    """
    remaining = max(0, task.max_repair_attempts - attempt)
    lines = [
        f"The previous attempt FAILED validation ({attempt}/{task.max_repair_attempts}).",
        "",
        "Failing acceptance criteria:",
    ]
    for check in failing_checks or []:
        hint = (check.hint or "").strip()
        if not hint:
            hint = "A required element is missing or wrong."
        lines.append(f"  - {hint}")
        if check.name in ("renders_content", "plays_without_errors") and "console:" in (check.detail or ""):
            console = check.detail.split("console:", 1)[1].strip()
            if console:
                lines += ["", "Browser console error (evidence):", console[:500]]
    if stdout.strip():
        lines += ["", "stdout (tail):", stdout.strip()[-1500:]]
    if stderr.strip():
        lines += ["", "stderr (tail):", stderr.strip()[-1500:]]
    if screenshot:
        lines += ["", f"screenshot: {screenshot}"]
    if task.id in ("minecraft_world", "minecraft_iterate"):
        lines += [
            "",
            "Hint for the block game: keep the page one self-contained file and never "
            "paste base64. The page needs a Three.js WebGL surface, a PerspectiveCamera "
            "aimed at the island, a requestAnimationFrame render loop, and an "
            "orbitable camera. THREE.OrbitControls is NOT in three.min.js: "
            "implementing the orbit yourself (pointer events -> yaw/pitch -> "
            "camera.position + camera.lookAt) avoids that trap entirely. Finish "
            "with a complete </html> and do not add apologies or prose.",
        ]
    lines += [
        "",
        f"Remaining repair attempts: {remaining}.",
        "Fix the failing criteria.",
    ]
    if remaining == 0:
        lines.append("This is the LAST attempt.")
    return "\n".join(lines)


def previous_answer(
    task: SandboxTask, artifact: str, context_length: int | None = None
) -> str:
    """The model's own last file, to be corrected instead of written again.

    Without it a repair is a new attempt from nothing: the message names an error
    in code the model cannot see. Left out when the file, the instructions and a
    complete new file do not fit the loaded context.
    """
    text = strip_minecraft_atlas(artifact or "").strip()
    if not text or task.id.startswith("vision_"):
        return ""
    tokens = len(text) // 3
    if context_length and 2 * tokens + 1500 > context_length:
        return ""
    name = task.artifacts[0] if task.artifacts else "answer"
    return (
        f"\n\nYour previous {name}:\n<previous_file>\n{text}\n</previous_file>\n\n"
        "Correct this file. Change only what the failing criteria need, keep what "
        "already works, and return the complete corrected file, not a diff."
    )


class SelfCheck(str):
    """The question whether the work is done; ``image`` is a picture of it."""

    image: str = ""


def compose_prompt(prompt: str, feedback: str) -> str:
    """The task, then what is to be done about the last answer."""
    return f"{prompt}\n\n---\n\n{feedback}" if feedback else prompt


def feedback_images(feedback: str) -> list[str] | None:
    """The picture that belongs to a self-check, for a model that can see."""
    path = Path(getattr(feedback, "image", "") or "missing")
    if not path.is_file():
        return None
    return ["data:image/png;base64," + base64.b64encode(path.read_bytes()).decode("ascii")]


def what_the_page_shows(render_detail: str, html: str = "") -> str:
    """What a person would notice on the page and in the browser's console."""
    picture, _, console = (render_detail or "").partition("console:")
    lines = []
    if "no <canvas> element" in picture:
        lines.append("No canvas appeared on the page.")
    elif (one := re.search(r"dominant=(\d+)%", picture)) and int(one.group(1)) >= 95:
        lines.append(
            "The picture is almost completely one colour: apart from text and "
            "buttons, nothing can be seen on the page."
        )
    if console.strip():
        lines.append("Browser console: " + console.strip()[:500])
        source = strip_minecraft_atlas(html).splitlines()
        where = re.search(r"index\.html:(\d+)", console)
        if where and 0 < int(where.group(1)) <= len(source):
            number = int(where.group(1))
            lines.append(f"Line {number} is: {source[number - 1].strip()[:200]}")
    else:
        lines.append("Browser console: no errors.")
    return "\n".join(lines)


def what_the_part_shows(stl: Path) -> str:
    """What a person would notice when looking at the exported part."""
    from lm_optimizer.services.stl_check import measure_stl

    try:
        stats = measure_stl(stl)
    except (OSError, ValueError):
        return ""
    if stats.components == 1:
        return f"The exported part is one solid body: {stats.body_list()}."
    return (
        f"The exported part falls into {stats.components} separate bodies that are "
        f"not joined: {stats.body_list()}."
    )


def self_check_request(
    task: SandboxTask, artifact: str, seen: str = "", image: str = "",
    context_length: int | None = None,
) -> SelfCheck | None:
    """Ask the model to look at its work. It learns nothing about the scoring."""
    shown = previous_answer(task, artifact, context_length).rpartition("Correct this file.")[0]
    if task.id.startswith("vision_") and (artifact or "").strip():
        shown = f"\n\nYour answer:\n<previous_file>\n{artifact.strip()}\n</previous_file>\n\n"
    if not shown:
        return None
    code = task.artifacts and task.artifacts[0].endswith((".html", ".py"))
    request = SelfCheck(
        "You have answered this task. Check your own work before you hand it in."
        + shown
        + (f"What happened when it ran:\n{seen}\n\n" if seen else "")
        + ("The attached picture shows the result.\n\n" if image else "")
        + "Compare it with every requirement of the task and look for mistakes.\n"
        "- If everything is right and complete, reply with the single word DONE.\n"
        "- If not, "
        + ("name each mistake in one line, then " if code else "")
        + "return the complete corrected "
        + ("file, not a diff." if code else "answer and nothing else.")
    )
    request.image = image
    return request


def says_finished(reply: str, previous: str, name: str, new: str) -> bool:
    """Whether a reply to the self-check leaves the work as it is."""
    text, new, previous = (reply or "").strip(), (new or "").strip(), (previous or "").strip()
    if not text or not new or new == previous:
        return True
    if len(text) < 600 and re.search(r"\bDONE\b", text):
        return True
    if name.endswith((".html", ".htm")) and "<html" not in new.lower():
        return True
    if name.endswith(".json") and new[:1] not in "{[":
        return True
    return len(previous) > 200 and len(new) < len(previous) * 0.3  # a remark, not a new answer


@dataclass
class AttemptEvaluation:
    """Everything one attempt's score is made of."""

    score: float
    failing: list[SandboxCheck] = field(default_factory=list)
    critical: list[SandboxCheck] = field(default_factory=list)
    #: Score per declared group (0..1). Empty when the task declares no groups.
    groups: dict[str, float] = field(default_factory=dict)


def _group_scores(
    task: SandboxTask, outcomes: list[tuple[SandboxCheck, bool]]
) -> dict[str, float]:
    """Weighted score per check group; unmeasured groups are simply absent."""
    from lm_optimizer.benchmarks.scoring import weighted_ratio

    grouped: dict[str, list[tuple[float, bool]]] = {}
    for check, ok in outcomes:
        if check.group:
            grouped.setdefault(check.group, []).append((check.weight, ok))
    return {name: weighted_ratio(items) for name, items in grouped.items()}


def _final_score(
    task: SandboxTask,
    outcomes: list[tuple[SandboxCheck, bool]],
    groups: dict[str, float],
) -> float:
    """Task score: the grouped profile when declared, else one flat ratio.

    With ``score_weights`` the groups decide the score, so a polished result is
    not beaten by a longer feature checklist. A group that could not be
    measured (for example no vision model for the visual judge) is dropped and
    the remaining weights are renormalised.
    """
    from lm_optimizer.benchmarks.scoring import weighted_ratio

    declared = {
        name: float(weight)
        for name, weight in (task.score_weights or {}).items()
        if name in groups and float(weight) > 0
    }
    total = sum(declared.values())
    if declared and total > 0:
        return sum(groups[name] * weight for name, weight in declared.items()) / total
    return weighted_ratio([(check.weight, ok) for check, ok in outcomes])


def evaluate_attempt(
    task: SandboxTask,
    files: dict[str, str],
    stdout: str = "",
    stderr: str = "",
    exit_code: int | None = 0,
    custom_results: dict[str, tuple[bool | None, str]] | None = None,
) -> AttemptEvaluation:
    """Evaluate one attempt against the task's checks.

    Returns the score, the failing checks, the critical checks and the score
    per group. A critical failure zeroes the score: it vetoes the attempt
    instead of merely lowering the aggregate.

    The weighted aggregate and the critical veto come from the one scoring
    system in ``lm_optimizer.benchmarks.scoring`` (ScoringEngine +
    HardGateEngine); the checks themselves are the per-metric evaluators.
    """
    outcomes: list[tuple[SandboxCheck, bool]] = []
    failing: list[SandboxCheck] = []
    critical: list[SandboxCheck] = []

    def _strip_md_fences(text: str) -> str:
        """Strip ```...``` markdown fences from text, returning inner content."""
        text = text.strip()
        if text.startswith("```"):
            lines = text.split("\n", 1)
            if len(lines) > 1:
                # Remove opening ```lang line
                rest = lines[1]
                if rest.endswith("```"):
                    rest = rest[:-3].rstrip()
                return rest
        return text

    # A Python artifact is valid when it actually parses. This is stronger than
    # any regex and fence-independent (real solutions are stored without fences,
    # but scoring must accept a fenced paste too).
    if any(c.name == "is_python_code" for c in task.checks):
        py_text = "\n".join(
            _strip_md_fences(text)
            for name, text in files.items()
            if name.endswith(".py")
        )
        if py_text:
            try:
                compile(py_text, "<sandbox>", "exec")
                custom_results = {
                    **(custom_results or {}),
                    "is_python_code": (True, "compiles"),
                }
            except SyntaxError as exc:
                custom_results = {
                    **(custom_results or {}),
                    "is_python_code": (False, f"syntax error: {exc.msg}"),
                }

    if any(c.name == "html_document" for c in task.checks):
        html_bodies = [
            _strip_md_fences(text)
            for name, text in files.items()
            if name.endswith((".html", ".htm"))
        ]
        if not html_bodies:
            verdict = (False, "no .html artifact")
        else:
            body = html_bodies[0].lstrip()
            while body.startswith("<!--"):
                end = body.find("-->")
                if end == -1:
                    break
                body = body[end + 3 :].lstrip()
            head = body[:200].lower()
            ok = head.startswith("<!doctype html") or head.startswith("<html")
            verdict = (ok, "html document" if ok else f"starts with {body[:60]!r}")
        custom_results = {**(custom_results or {}), "html_document": verdict}

    if any(c.name == "js_parses" for c in task.checks):
        html_text = "\n".join(
            _strip_md_fences(text)
            for name, text in files.items()
            if name.endswith((".html", ".htm"))
        )
        scripts: list[str] = []
        module_scripts: list[str] = []
        for match in re.finditer(
            r"<script\b([^>]*)>(.*?)</script>", html_text, re.IGNORECASE | re.DOTALL
        ):
            attrs, body = match.group(1), match.group(2)
            if not body.strip():
                continue
            type_match = re.search(r'type\s*=\s*["\']?([^"\'\s>]+)', attrs, re.IGNORECASE)
            script_type = (type_match.group(1) if type_match else "").lower()
            # Import maps and data blocks are JSON, not JavaScript.
            if script_type and script_type not in (
                "module",
                "text/javascript",
                "application/javascript",
            ):
                continue
            if script_type == "module":
                # A module may use top-level await; a classic script may not.
                module_scripts.append(body)
            else:
                scripts.append(body)
        for name, text in files.items():
            if name.endswith(".js"):
                scripts.append(_strip_md_fences(text))
        if not scripts and not module_scripts:
            verdict = (True, "no JavaScript to validate")
        else:
            from lm_optimizer.services.web_validator import (
                JS_INVALID,
                JS_UNAVAILABLE,
                validate_javascript,
            )

            checks = [
                validate_javascript(scripts),
                validate_javascript(module_scripts, module=True),
            ]
            unavailable = next(
                (c for c in checks if c.state == JS_UNAVAILABLE), None
            )
            invalid = next((c for c in checks if c.state == JS_INVALID), None)
            if unavailable is not None:
                # The JavaScript was never checked - that is not a success.
                verdict = (False, unavailable.detail)
            elif invalid is not None:
                verdict = (False, "; ".join(invalid.errors)[:200] or invalid.detail)
            else:
                verdict = (True, "; ".join(c.detail for c in checks if c.detail)[:200])
        custom_results = {**(custom_results or {}), "js_parses": verdict}

    for check in task.checks:
        ok = False
        detail = ""
        if custom_results and check.name in custom_results:
            ok, detail = custom_results[check.name]
            if ok is None:
                # The check could not run on this host (for example no
                # browser for renders_content). Exclude it from the
                # denominator instead of granting a free pass or a failure.
                continue
        elif check.kind == "files":
            required = [str(f) for f in (check.value or [])]
            ok = all(f in files for f in required)
            detail = f"missing={[f for f in required if f not in files]}" if not ok else "ok"
        elif check.kind == "regex":
            pattern = str(check.value or "")
            haystack = "\n".join(files.values()) + "\n" + stdout + "\n" + stderr
            if task.id.startswith("vision_"):
                # "**three** dogs" is the same answer as "three dogs".
                haystack = haystack.replace("**", "").replace("__", "")
            hit = re.search(pattern, haystack, re.IGNORECASE | re.DOTALL) is not None
            if check.negate:
                ok = not hit
                detail = "forbidden pattern present" if hit else "clean"
            else:
                ok = hit
                detail = "hit" if hit else "miss"
        elif check.kind == "exact":
            ok, detail = judge("\n".join(files.values()), check.value)
        elif check.kind == "exit_code":
            ok = exit_code == 0
            detail = f"exit={exit_code}"
        elif check.kind == "json":
            try:
                combined = "\n".join(files.values())
                doc = json.loads(_strip_md_fences(combined))
                ok = all(k in doc for k in (check.value or []))
                detail = "ok" if ok else "missing keys"
            except Exception:
                ok = False
                detail = "invalid json"
        elif check.kind == "tools_used":
            raw = files.get("trace.json", "")
            try:
                trace = json.loads(_strip_md_fences(raw)) if raw else []
            except json.JSONDecodeError:
                trace = []
            calls = [
                item
                for item in trace
                if isinstance(item, dict) and item.get("tool") in ("search", "fetch")
            ]
            fetches = [
                item
                for item in calls
                if item.get("tool") == "fetch" and item.get("ok") is not False
            ]
            urls = {str(item.get("argument") or "") for item in fetches}
            ok = len(calls) >= 3 and len(fetches) >= 2 and len(urls) >= 2
            detail = (
                f"{len(calls)} tool call(s), {len(fetches)} fetch(es), "
                f"{len(urls)} distinct URL(s)"
            )
        elif check.kind == "distinct_citations":
            combined = "\n".join(files.values())
            ids = set(re.findall(r"\[S(\d+)\]", combined))
            target = int(check.value or 1)
            ok = len(ids) >= target
            detail = f"{len(ids)} distinct source(s) cited (min {target})"
        elif check.kind == "min_words":
            combined = "\n".join(files.values())
            text = re.sub(
                r"<style[\s\S]*?</style>|<script[\s\S]*?</script>",
                " ",
                combined,
                flags=re.IGNORECASE,
            )
            text = re.sub(r"<[^>]+>", " ", text)
            words = len(re.findall(r"\w+", text))
            target = int(check.value or 0)
            ok = words >= target
            detail = f"{words} words (min {target})"
        elif check.name == "no_repeated_paragraphs":
            combined = "\n".join(files.values())
            text = re.sub(r"<[^>]+>", " ", combined)
            paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
            # Short fragments (headings, captions, credits) are not real paragraphs
            # and must not be counted as repeats.
            candidates = [p for p in paragraphs if len(p.split()) >= 20]
            seen = set()
            repeats = 0
            for p in candidates:
                key = " ".join(p.lower().split()[:20])
                if key in seen:
                    repeats += 1
                seen.add(key)
            tail = text[-200:].strip().lower()
            head = text[:200].strip().lower()
            looped = tail == head and len(text) > 400
            # Allow up to ~10% of paragraphs to repeat (boilerplate / footers).
            allowed = max(1, len(candidates) // 10)
            ok = repeats <= allowed and not looped
            detail = (
                f"paragraphs={len(candidates)} repeats={repeats} "
                f"allowed={allowed} looped_tail={looped}"
            )
        elif check.name == "calendar_semantics":
            from datetime import datetime, timedelta, timezone

            raw = files.get("calendar.json") or "\n".join(files.values())
            try:
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise ValueError("not a JSON object")

                def parse(value: str, fallback_tz) -> datetime:
                    parsed = datetime.fromisoformat(
                        str(value or "").strip().replace("Z", "+00:00")
                    )
                    return parsed if parsed.tzinfo else parsed.replace(tzinfo=fallback_tz)

                # Europe/Bratislava is CET (+1) on 2026-11-10, so 10:00 local
                # is 09:00 UTC. A naive datetime is read as local time.
                cet = timezone(timedelta(hours=1))
                expected = datetime(2026, 11, 10, 9, 0, tzinfo=UTC)
                start = parse(data.get("start"), cet)
                end = parse(data.get("end"), cet)
                attendees = {
                    str(a).strip().lower() for a in (data.get("attendees") or [])
                }
                location = str(data.get("location") or "").strip().lower()
                problems = []
                if start != expected:
                    problems.append(f"start {data.get('start')!r} is not 10:00 Europe/Bratislava")
                if end - start != timedelta(minutes=45):
                    problems.append("duration is not 45 minutes")
                if not {"alice@example.com", "bob@example.com"} <= attendees:
                    problems.append("attendees must include alice and bob")
                if location != "meet":
                    problems.append("location must be Meet")
                ok = not problems
                detail = "; ".join(problems) or "correct instant, duration, attendees and location"
            except Exception as exc:
                ok = False
                detail = f"cannot parse calendar JSON: {exc}"[:200]
        elif check.name == "stl_geometry":
            import tempfile

            from lm_optimizer.services.temp_files import temp_prefix

            from lm_optimizer.services.stl_check import measure_stl

            spec = check.value if isinstance(check.value, dict) else {}
            target = next(
                (name for name in files if name.lower().endswith(".stl")), None
            )
            if not target:
                ok, detail = False, "no .stl artifact"
            else:
                with tempfile.NamedTemporaryFile(
                    "w", prefix=temp_prefix("stl"), suffix=".stl", delete=False,
                    encoding="latin-1", newline="",
                ) as handle:
                    handle.write(files[target])
                    temp_path = Path(handle.name)
                try:
                    stats = measure_stl(temp_path)
                    problems: list[str] = []
                    expected = spec.get("size")
                    tol = float(spec.get("tol", 0.5))
                    if expected:
                        for axis, got, want in zip("xyz", stats.size, expected):
                            if abs(float(got) - float(want)) > tol:
                                problems.append(f"{axis}={got:.2f} expected {want}")
                    if spec.get("solids") is not None and stats.components != int(
                        spec["solids"]
                    ):
                        problems.append(
                            f"components={stats.components} expected {spec['solids']}"
                        )
                    if spec.get("watertight") and not stats.watertight:
                        problems.append("not watertight")
                    if spec.get("min_volume") is not None and stats.volume < float(
                        spec["min_volume"]
                    ):
                        problems.append(f"volume {stats.volume:.1f} < {spec['min_volume']}")
                    if spec.get("max_volume") is not None and stats.volume > float(
                        spec["max_volume"]
                    ):
                        problems.append(f"volume {stats.volume:.1f} > {spec['max_volume']}")
                    if spec.get("z_min") is not None and stats.bbox_min[2] < float(
                        spec["z_min"]
                    ):
                        problems.append(f"z_min {stats.bbox_min[2]:.2f}")
                    if spec.get("z_min_max") is not None and stats.bbox_min[2] > float(
                        spec["z_min_max"]
                    ):
                        # The part must START at the origin, not float above it.
                        problems.append(
                            f"z_min {stats.bbox_min[2]:.2f} > {spec['z_min_max']} "
                            "(the part must start at Z=0)"
                        )
                    height = stats.bbox_max[2] - stats.bbox_min[2]
                    if spec.get("min_height") is not None and height < float(
                        spec["min_height"]
                    ):
                        # A socket alone is not a handle: the grip above it is
                        # part of the deliverable.
                        problems.append(
                            f"height {height:.2f} < {spec['min_height']} "
                            "(socket plus grip)"
                        )
                    if spec.get("z_max") is not None and stats.bbox_max[2] > float(
                        spec["z_max"]
                    ):
                        problems.append(f"z_max {stats.bbox_max[2]:.2f}")
                    ok = not problems
                    detail = stats.detail() + (
                        "; " + "; ".join(problems) if problems else ""
                    )
                    # Informational 100-point breakdown: it never changes the
                    # pass/fail verdict, it explains it.
                    try:
                        from lm_optimizer.services.stl_quality import score_stl

                        quality, notes = score_stl(stats, spec)
                        detail += f" | quality {quality}/100"
                        if notes:
                            detail += " (" + "; ".join(notes)[:220] + ")"
                    except Exception:
                        pass
                except Exception as exc:
                    ok, detail = False, f"cannot measure STL: {exc}"[:200]
                finally:
                    try:
                        temp_path.unlink()
                    except OSError:
                        pass
        elif check.name == "shaft_bore":
            # A handle must actually take the shaft: measure the radial
            # clearance from the axis instead of trusting the model's report.
            import tempfile

            from lm_optimizer.services.temp_files import temp_prefix

            from lm_optimizer.services.stl_check import bore_clearance

            spec = check.value if isinstance(check.value, dict) else {}
            target = next(
                (name for name in files if name.lower().endswith(".stl")), None
            )
            if not target:
                ok, detail = False, "no .stl artifact"
            else:
                with tempfile.NamedTemporaryFile(
                    "w", prefix=temp_prefix("stl"), suffix=".stl", delete=False,
                    encoding="latin-1", newline="",
                ) as handle:
                    handle.write(files[target])
                    temp_path = Path(handle.name)
                try:
                    levels = [float(z) for z in spec.get("z", [10, 30, 50])]
                    axis = spec.get("axis", [0, 0])
                    clearance = bore_clearance(
                        temp_path,
                        levels,
                        axis=(float(axis[0]), float(axis[1])),
                    )
                    min_radius = float(spec.get("min_radius", 25.0))
                    min_wall = float(spec.get("min_wall", 3.0))
                    problems = []
                    for z, measured in clearance.items():
                        nearest = measured["nearest"]
                        wall = measured["wall"]
                        if measured["inside"]:
                            problems.append(
                                f"z={z:g}: the axis is inside solid material (no socket)"
                            )
                            continue
                        if nearest is None:
                            problems.append(f"z={z:g}: no material around the axis")
                            continue
                        if nearest < min_radius:
                            problems.append(
                                f"z={z:g}: bore radius {nearest:.1f} < {min_radius:g}"
                            )
                        if wall is None or wall < min_wall:
                            problems.append(
                                f"z={z:g}: wall too thin ({wall})"
                            )
                    ok = not problems
                    radii = ", ".join(
                        f"z={z:g}:{m['nearest'] if m['nearest'] is None else round(m['nearest'], 1)}"
                        for z, m in clearance.items()
                    )
                    detail = f"bore radii [{radii}]" + (
                        "; " + "; ".join(problems) if problems else ""
                    )
                except Exception as exc:
                    ok, detail = False, f"cannot measure STL: {exc}"[:200]
                finally:
                    try:
                        temp_path.unlink()
                    except OSError:
                        pass
        elif check.name == "coherent_ending":
            combined = "\n".join(files.values())
            text = re.sub(r"<[^>]+>", " ", combined)
            words = text.split()
            if len(words) < 100:
                ok = False
                detail = f"too short ({len(words)} words)"
            else:
                head = " ".join(words[:60]).lower()
                tail = " ".join(words[-60:]).lower()
                repeated = head == tail
                last_para = text.strip().rsplit("\n\n", 1)[-1].lower()
                has_conclusion = any(
                    marker in last_para
                    for marker in ("conclusion", "summary", "in summary", "to conclude",
                                   "overall", "in closing", "finally")
                )
                ok = not repeated
                detail = (
                    f"words={len(words)} repeated_tail={repeated} "
                    f"conclusion_marker={has_conclusion}"
                )
        elif check.name in ("easy_coverage", "vuln_coverage"):
            spec = check.value if isinstance(check.value, dict) else {}
            patterns = [str(p) for p in (spec.get("patterns") or [])]
            minimum = int(spec.get("min") or 1)
            combined = "\n".join(files.values())
            hits = sum(
                1
                for pattern in patterns
                if re.search(pattern, combined, re.IGNORECASE | re.DOTALL)
            )
            ok = bool(patterns) and hits >= minimum
            detail = f"{hits}/{len(patterns)} classes found (min {minimum})"
        elif check.kind == "custom":
            ok = False
            detail = "custom check did not run (no result recorded)"
        else:
            ok = False
            detail = f"unknown check kind {check.kind}"
        outcomes.append((check, ok))
        if not ok:
            check.detail = detail
            failing.append(check)
            if check.critical:
                critical.append(check)
    from lm_optimizer.benchmarks.scoring import (
        HardGate,
        HardGateEngine,
    )

    groups = _group_scores(task, outcomes)
    # 0..1 in the sandbox result, unrounded to keep the historical values
    # bit-identical; a critical check is a hard gate, not a deduction.
    score = _final_score(task, outcomes, groups)
    score = HardGateEngine.apply(
        score,
        [
            HardGate(
                name="critical check failed",
                passed=not critical,
                max_score_if_failed=0.0,
            )
        ],
        digits=None,
    )
    return AttemptEvaluation(
        score=score, failing=failing, critical=critical, groups=groups
    )


def score_attempt(
    task: SandboxTask,
    files: dict[str, str],
    stdout: str = "",
    stderr: str = "",
    exit_code: int | None = 0,
    custom_results: dict[str, tuple[bool | None, str]] | None = None,
) -> tuple[float, list[SandboxCheck], list[SandboxCheck]]:
    """Evaluate one attempt: (score, failing checks, critical checks).

    Backwards-compatible wrapper around :func:`evaluate_attempt`; callers
    that want the per-group breakdown use the richer form.
    """
    evaluation = evaluate_attempt(
        task,
        files,
        stdout=stdout,
        stderr=stderr,
        exit_code=exit_code,
        custom_results=custom_results,
    )
    return evaluation.score, evaluation.failing, evaluation.critical


def repair_penalty(attempt_index: int) -> float:
    """Score multiplier per attempt (spec 13.4).

    First pass 100%, after one repair 90%, after two repairs 80%.
    """
    return {0: 1.0, 1: 0.9, 2: 0.8}.get(attempt_index, 0.8)


@dataclass
class SandboxResult:
    """Full sandbox run result (spec 13.1/13.4)."""

    task_id: str
    first_pass_success: bool = False
    final_success: bool = False
    repair_count: int = 0
    final_score: float = 0.0
    penalized_score: float = 0.0
    attempts: list[RepairAttempt] = field(default_factory=list)
    artifacts: list[str] = field(default_factory=list)
    critical_failures: list[str] = field(default_factory=list)
    error: str = ""
    #: Absolute path to a collected .blend file, when the task produced one.
    blend_file: str = ""
    #: Blender only: which backend drove Blender ("mcp" or "script").
    execution_backend: str = ""
    #: Blender MCP only: connection outcome (connected / BACKEND_UNAVAILABLE...).
    backend_connection_status: str = ""
    #: Blender MCP only: model tool calls, errors and harness render time.
    tool_call_count: int = 0
    tool_call_errors: int = 0
    render_s: float | None = None
    #: Per-check results from the independent validator.
    validation_results: dict[str, Any] = field(default_factory=dict)
    #: Score per check group for the final attempt (visual / functional /
    #: technical, ...). Empty when the task declares no groups.
    score_groups: dict[str, float] = field(default_factory=dict)
    #: Decode/prefill speed and model load time for the latest attempt.
    generation_tok_s: float | None = None
    prefill_tok_s: float | None = None
    load_s: float | None = None
    #: Total time spent in model calls across all attempts.
    generate_s: float | None = None
    #: Server-reported timing/token counters for the latest attempt.
    ttft_s: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    #: Total size of the model's separate thinking/reasoning channel.
    thinking_chars: int = 0
    #: Tokens and seconds of every model call, split into reading the input,
    #: thinking and answering (see ``token_usage``).
    usage: dict[str, Any] | None = None
    #: ``measured`` when the model produced output that was scored; ``not_measured``
    #: when generation failed or returned nothing, so a 0.0 must not be read as a
    #: quality result.
    status: str = "measured"

    def as_dict(self) -> dict[str, Any]:
        last = self.attempts[-1] if self.attempts else None
        generation = (
            self.generation_tok_s
            if self.generation_tok_s is not None
            else getattr(last, "generation_tok_s", None)
        )
        prefill = (
            self.prefill_tok_s
            if self.prefill_tok_s is not None
            else getattr(last, "prefill_tok_s", None)
        )
        generate_s = (
            self.generate_s
            if self.generate_s is not None
            else round(
                sum(a.generate_s or 0.0 for a in self.attempts),
                2,
            )
        )
        thinking_chars = (
            self.thinking_chars or sum(a.thinking_chars or 0 for a in self.attempts)
        )
        return {
            "task_id": self.task_id,
            "status": self.status,
            "first_pass_success": self.first_pass_success,
            "final_success": self.final_success,
            "repair_count": self.repair_count,
            # A run that never scored (load failure) has no score: report the
            # absence instead of crashing in round(None).
            "final_score": (
                round(self.final_score, 4) if self.final_score is not None else None
            ),
            "penalized_score": (
                round(self.penalized_score, 4)
                if self.penalized_score is not None
                else None
            ),
            "score_groups": (
                {name: round(value, 4) for name, value in self.score_groups.items()}
                if self.score_groups
                else {}
            ),
            "generation_tok_s": generation,
            "prefill_tok_s": prefill,
            "load_s": self.load_s,
            "generate_s": generate_s,
            "ttft_s": self.ttft_s if self.ttft_s is not None else getattr(last, "ttft_s", None),
            "prompt_tokens": self.prompt_tokens if self.prompt_tokens is not None else getattr(last, "prompt_tokens", None),
            "completion_tokens": self.completion_tokens if self.completion_tokens is not None else getattr(last, "completion_tokens", None),
            "thinking_chars": thinking_chars,
            "usage": self.usage,
            # Best attempt, not only the last one: a repair that makes the
            # artifact worse must not hide the model's best result (Qwythos
            # minecraft run, 2026-12-10: attempt 0 scored 0.947, repairs took
            # it to 0.0). Since scoring version 11 final_score is this score
            # too; older rows hold the score of the last attempt.
            "best_score": (
                round(max(a.score for a in self.attempts), 4)
                if self.attempts
                else None
            ),
            "best_attempt": (
                max(self.attempts, key=lambda a: a.score).attempt
                if self.attempts
                else None
            ),
            "attempts": [
                {
                    "attempt": a.attempt,
                    "passed": a.passed,
                    "score": round(a.score, 4),
                    "error": a.error,
                    "self_corrections": a.self_corrections,
                    "duration_s": round(a.duration_s, 1),
                    "generation_tok_s": a.generation_tok_s,
                    "prefill_tok_s": a.prefill_tok_s,
                    "generate_s": a.generate_s,
                    "ttft_s": a.ttft_s,
                    "prompt_tokens": a.prompt_tokens,
                    "completion_tokens": a.completion_tokens,
                    "thinking_chars": a.thinking_chars,
                    "check_details": a.check_details,
                    "failing_checks": list(a.failing_checks),
                }
                for a in self.attempts
            ],
            "artifacts": list(self.artifacts),
            "critical_failures": list(self.critical_failures),
            "error": self.error,
            "blend_file": self.blend_file,
            "execution_backend": self.execution_backend,
            "backend_connection_status": self.backend_connection_status,
            "tool_call_count": self.tool_call_count,
            "tool_call_errors": self.tool_call_errors,
            "render_s": self.render_s,
            "validation_results": self.validation_results,
        }
