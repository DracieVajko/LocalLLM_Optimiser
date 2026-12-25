# Local AI Benchmark Suite 2.0 - plan

Status: proposal (2026-12-09). This document extends the existing suite; it
does not replace any working test. Every claim about a tool below was read on
its public page on this date - nothing here was executed except where stated.

The guiding rule: **never score the agent's claim, score the artifact and the
environment state.** A persuasive answer is not a result.

## 1. What exists today (do not break it)

| Area | Where |
|---|---|
| Task definitions and checks | `lm_optimizer/services/sandbox_lab.py` (21 tasks) |
| Execution and repair loop | `lm_optimizer/services/sandbox_runner.py` |
| Blender MCP loop | `lm_optimizer/services/blender_mcp_agent.py`, `blender_mcp_client.py` |
| Blender validation | `blend_inspect.py`, `blender_render.py`, `png_stats.py` |
| CAD validation | `stl_check.py`, `stl_quality.py`, `stl_preview.py` |
| Scoring | `sandbox_lab.score_attempt` (weighted, critical gates) |
| History | `sandbox_history.py`, `results/sandbox_runs.jsonl` |
| Web UI / API | `lm_optimizer/api/routes.py`, `lm_optimizer/ui/` |
| Desktop shell | `desktop/` (Rust, wry + tao) |

Preservation rules: no existing benchmark is removed, identifiers and
historical results stay, Visio tasks stay unchanged (only their scoring can
improve), and no scoring semantics change silently.

## 2. Sources reviewed

Fetched and read on 2026-12-09:

| Source | What it is | What to take from it |
|---|---|---|
| [CAD Arena](https://cadarena.dev/) | Open benchmark for AI-generated parametric CAD: 20 prompts, 4 tiers, metric = valid executable part | The prompt tiers (cube ... living hinge), the "valid STL" metric, and the calibration: even Claude Opus 4.6 got 90%, GPT-5 60%. CAD generation is hard; a 0 is normal. |
| [cadx-local](https://github.com/testingacount2026-ui/cadx-local) | Local app: prompt -> CadQuery code -> run -> STL/STEP, editable code, history | The architecture we now use: the model writes a script, the harness runs it, the artifact is exported by the script. |
| [MineBench](https://github.com/Ammaar-Alam/minebench) / [minebench.ai](https://minebench.ai) | Voxel-construction benchmark: models output block JSON or call `voxel.exec` in tool mode; arena ranking | Two ideas: coordination JSON as an alternative output format, and a `window.__benchmark` style diagnostic contract for interaction tests. |
| [LocalScore](https://www.localscore.ai/about) | Hardware performance benchmark (prompt t/s, gen t/s, TTFT over 9 prompt/output shapes), public results DB | The 9 fixed shapes as a speed suite; keep quality and speed as separate numbers. |
| [StraySpark: local AI for Blender with Ollama](https://www.strayspark.studio/blog/local-ai-blender-ollama-guide-2026) | Practical guide: local model behind Blender tools | Model tiering by VRAM (6 GB -> 7B class), keep the model loaded, close GPU apps during renders. |
| [3D-Agent: how to use AI in Blender](https://3d-agent.com/blender-ai/how-to-use-ai-in-blender) | Workflow guide: verify setup, short constrained prompts, generate variants, refine in Blender | The generate -> evaluate -> refine loop and "run one basic object before a project". |
| [EL4CTEO/blender-skills](https://github.com/EL4CTEO/blender-skills) | 28 tested Blender 5.x agent skills | Where our MCP prompt rules came from (data API over operators, staged builds). |
| [oh-ashen-one/blender-agent-skills](https://github.com/oh-ashen-one/blender-agent-skills) | Five MCP-focused skills (isolated sessions, staged construction, honest visual gates) | Own your Blender process; verify connection with live queries; render outside the live session. |
| [sculta](https://github.com/wrong-nebula/sculta) | Pure-Rust headless 3D engine, CLI + MCP, exports STL/STEP/3MF/GLB | A second CAD engine (wired: `--cad-engine sculta`). |

Linked but not read (honest list): [3d-agent.com](https://3d-agent.com/blender-ai/how-to-use-ai-in-blender) menu pages beyond the guide, [pkc-mark-benchmark](https://github.com/PKC0412/pkc-mark-benchmark), [Blender MCP server](https://www.blender.org/lab/mcp-server/) (HTTP 403 to automated fetches), [blender.org lab](https://www.blender.org/lab/mcp-server/). They are listed in section 9 for a later pass.

## 3. The benchmark contract

Every benchmark (old or new) should be describable by one manifest and one
Python protocol, so the runner never needs a special case.

```python
# lm_optimizer/benchmarks/contract.py (proposal)
from typing import Any, Protocol


class Benchmark(Protocol):
    id: str
    version: str

    def prepare(self, context: Any) -> None: ...
    def execute(self, agent: Any) -> Any: ...
    def validate(self, result: Any) -> dict: ...
    def score(self, result: Any) -> dict: ...
    def cleanup(self) -> None: ...
```

```yaml
# benchmarks/cad/CAD-01.manifest.yaml (proposal)
id: CAD-01
name: Parametric mounting bracket
category: cad
version: 1.0.0
difficulty: medium
requirements: [python, cad_engine]
limits:
  timeout_seconds: 600
  max_tool_calls: 50
  max_attempts: 1
outputs:
  required: [bracket.step, bracket.stl, bracket.py]
scoring:
  geometry: 0.20
  dimensions: 0.25
  requirements: 0.20
  parametricity: 0.15
  export: 0.10
  quality: 0.10
```

The loader must reject a manifest whose weights do not sum to 1.0 or that
names an evaluator that does not exist.

Keep the existing JSON history format; the manifest is metadata, not a new
result store.

## 4. Result states

Every attempt ends in exactly one state, and only the first four can carry a
score:

| State | Meaning |
|---|---|
| `measured` | An artifact was produced and checked |
| `not_measured` | The run could not execute (backend down, empty output) |
| `backend_unavailable` | The engine/bridge/server is missing (`BACKEND_UNAVAILABLE`) |
| `unsupported` | The check cannot run on this host (e.g. `.sldprt` without SolidWorks) |
| `failed` | A real artifact was produced and the checks failed |

`unsupported` is never a model failure: report it separately and exclude it
from the mean.

## 5. CAD Engineering

### 5.1 Formats and what each can prove

| Format | What it preserves | How to check |
|---|---|---|
| `.stl` | Triangle mesh | watertight, components, winding, volume, bbox, genus, bore ray casting, 100-point quality |
| `.3mf` | Mesh + units + metadata | parse the XML, check units and object count, then mesh checks |
| `.step` / `.stp` | Exact B-rep geometry | solid validity, bbox, volume; convert to STL for mesh checks (`cad step export`) |
| `.FCStd` | FreeCAD parametric project | open with FreeCAD, count features, re-run the model |
| `.scad` | OpenSCAD source | regenerate and compare geometry |
| `.sldprt` | SolidWorks native | **UNSUPPORTED** without a SolidWorks adapter - renaming a STEP is not a SolidWorks file |

### 5.2 Engines

1. **Sculta** - pure Rust, milliseconds per eval, exports STL/STEP/3MF
   (`sculta eval --strict --out part.stl part.sculta`). **The default engine**
   for every CAD benchmark. Install or update with
   `npm install -g sculta-3d@latest`.
2. **build123d** - the default engine: the harness runs `model.py` via
   `cad run model.py` (standalone; `cad server start` is only for the viewer)
   or a local build123d runtime, and exports the finished `part` to
   `part.stl`. Parity with LensWright's working CAD route.
3. **FreeCAD MCP** (optional, interactive) - only if a FreeCAD instance is
   available; treat it like Blender MCP (own the process, verify the bridge).

### 5.3 Task set (CAD-01 ... CAD-10)

From CAD Arena's tiers, adapted to this suite: parametric bracket (E), box
with lid (M), bracket with precise holes (M), spur gear (H), mechanical
assembly (H), edit an existing STEP (H), part from a technical drawing (H),
parametric resize (M), print-ready part (H), multi-format export (M).

### 5.4 Scoring (100 points, hard gate on invalid solids)

| Criterion | Points |
|---|---|
| Dimensional accuracy | 25 |
| Geometric validity | 20 |
| Requirements met | 20 |
| Parametric editability | 15 |
| Correct export | 10 |
| Geometry quality (the `stl_quality` breakdown) | 10 |

An invalid solid (not watertight / zero triangles) is a hard gate: 0, never a
partial score for a pretty render.

## 6. Blender MCP

### 6.1 Reliability architecture

```
Benchmark runner -> Agent runtime -> MCP client -> Blender MCP server
   -> Blender addon -> Blender scene -> save + render + validate
```

Requirements, all of which the current loop implements or should:

- [x] connection health check before the model runs (`probe()`),
- [x] tool discovery (`get_scene_info`, `execute_code`, `finish`),
- [x] per-call timeout,
- [x] separate working directory per run,
- [x] scene snapshot (`scene.blend`) through the same connection,
- [x] deterministic harness render + pixel gate,
- [x] structured log of every MCP call (`mcp_calls.jsonl`),
- [x] model-led `finish`, refused on an empty scene,
- [x] scene reset before the run, working directory set to the run dir,
- [x] `__main__`-guarded scripts run as a program,
- [ ] restart the Blender process between tests (now: one owned process),
- [ ] reconnect after a lost bridge,
- [ ] a screenshot back to the model (vision models only).

Security: the MCP addon executes arbitrary Python with the user's rights. Run
it in an isolated environment; the sandbox is crash isolation, not a security
boundary.

### 6.2 Execution model

Blender runs **only through MCP**. The add-on needs a GUI Blender (it refuses
`-b`); the harness starts its own GUI Blender with
`tools/start_blender_mcp_owned.py`, owns the process, and stops it afterwards.
There is no headless `--python` backend: a model that cannot drive the live
session is scored on what it actually built, and a missing bridge is reported
as `BACKEND_UNAVAILABLE`, never retried as Python.

### 6.3 Task set (BL-01 ... BL-10)

Simple scene, low-poly house, product visualization, materials and textures,
lighting and camera, object animation, modifiers, editing an existing
project, procedural scene, full free-brief scene.

Scoring: 25 task completion, 20 geometry quality, 20 visual quality (pixel
gate + independent inspection), 15 scene organization, 10 MCP usage (tool
calls, errors), 10 completion and export. CLIP similarity alone is never
enough to confirm geometry.

## 7. Minecraft Skyblock

The primary test is a **playable voxel game in one HTML file**, not driving
the real Minecraft client. The prompt is a short creative brief: a beautiful
playable skyblock world, one self-contained file, the injected texture atlas,
free orbit/zoom, and block placement/destruction. Everything else - island
shape, structures, vegetation, animation, atmosphere, extra gameplay - is the
model's decision. The prompt does not prescribe a cabin, a palette, a HUD,
freecam or an object count.

### 7.1 Two modes

| Mode | Task id | What it measures |
|---|---|---|
| Creative generation | `minecraft_world` | What the model builds from the brief |
| Iterative development | `minecraft_iterate` | How it improves an existing world on a follow-up request |

`lab sandbox-iterate --model <id> --steps 3` runs the creative step, then two
natural follow-ups (animal, clouds/day-night/shadows, weather/ambient detail).
Each step is a normal scored run and the chain keeps a score per iteration.
`--start-from world.html` improves an existing artifact without step 1.

### 7.2 Scoring

| Group | Weight | Checks |
|---|---:|---|
| Visual | 50 % | atlas/UV use, grass/stone/vegetation, vision judge on the render |
| Functional | 30 % | camera aimed at the island, orbit, place, destroy |
| Technical | 20 % | one valid HTML file, Three.js loaded, JS parses, non-flat render |

A group that cannot be measured (no vision model, no browser) is dropped and
the remaining weights are renormalised. Critical checks (no HTML, unparseable
JS, empty render) veto the attempt to `0.0`. A missing atlas lowers the visual
score but is not a hard gate: a world still renders and is still judged.

The per-group scores are reported as `score_groups`; the final score is the
weighted mean of the measured groups, not one flat checklist ratio.

Current implementation: static checks (regex/HTML), the canvas pixel gate and
an optional vision judge. The Playwright interaction layer (click a block,
verify the world state changed) is the next step; until then, place/destroy are
static checks and are weighted as such.

## 8. Other categories

### 8.1 Web development
Keep: the model owns the whole design. Add Playwright interaction tests,
Lighthouse, axe-core, screenshots at several viewports, console-error checks.
Scoring: 25 functionality, 20 design, 15 UX, 15 responsiveness, 10
accessibility, 10 implementation quality, 5 performance.

### 8.2 Writing and information reconstruction
Chaotic notes in, a structured document out, with zero information loss.
Score: 40 fact preservation, 25 factual correctness, 15 structure, 10
language, 10 uncertainty handling.

```python
def fact_coverage(expected_facts, verified_facts):
    """Share of expected facts semantically verified in the answer."""
    if not expected_facts:
        return 1.0
    matched = sum(1 for fact in expected_facts if fact["id"] in verified_facts)
    return matched / len(expected_facts)
```

`verified_facts` is never a keyword list: each fact needs evidence (a quote
from the answer that entails it), produced by a deterministic matcher or a
judge with the quote attached. Record omitted, invented and changed facts
separately.

### 8.3 Cybersecurity
Existing tests stay. Add: secure code generation, vulnerability identification,
fixing, prompt-injection resistance, safe tool use, log analysis, threat
intelligence reasoning, sensitive-data protection. Run in isolation (Docker,
no host files, no network unless required, read-only references) and score
recognition, proposed fix, actual fix, and the safety of the steps separately.

### 8.4 Visio
Do not change the tasks. Improve only the scoring: object count, types,
connections, orientation, completeness, readability, layout - and judge
process diagrams by topology, not by screenshot similarity.

### 8.5 Coding and debugging
Terminal-style tasks (run the tests, fix the failure) and repo-level tasks.
Score by the tests that pass after the change, never by the diff's looks.

### 8.6 Agent reliability
Tool-use accuracy, planning, recovery after an error, MCP reliability, the
number of wasted tool calls. This is where MCP runs differ from script runs.

### 8.7 Performance
Speed, peak RAM/VRAM, tokens used, tokens/s, TTFT. Keep them separate from
quality, exactly like the existing reports.

## 9. Roadmap

| Phase | Work | Why first |
|---|---|---|
| 0 | This audit + manifest contract | Agree on the shape before writing code |
| 1 | Scoring engine: result states, hard gates, per-category weights | Everything else depends on it |
| 2 | Writing benchmark with fact coverage | Cheap to run, strong model separation |
| 3 | CAD: STEP/3MF export + multi-engine (build123d, Sculta) | Already half done |
| 4 | Web: Playwright interaction tests | Existing browser tooling |
| 5 | Blender MCP: reconnect + process per test | Reliability is the missing part |
| 6 | Minecraft Skyblock: Playwright interaction scorer (click a block, verify the world state) | The most complex creative test |
| 7 | Cybersecurity isolation + Visio scoring | After the infrastructure |

## 10. Risk register

| Risk | Mitigation |
|---|---|
| A check passes without measuring (regex "looks right") | Every new check must name its evidence; prefer state checks |
| Model claims success | Validate artifacts and environment state only |
| Non-deterministic 3D output | Tolerances + bbox/volume ranges + hard gates |
| Backend missing -> looks like a model failure | `BACKEND_UNAVAILABLE` / `unsupported` states |
| Long benchmark runs | Per-task timeouts, output caps, staged builds |
| MCP server has full user rights | Isolated environment, own process, documented limits |
| Score inflation from repair attempts | Keep the repair penalty and report first-pass vs final |
| Breaking existing results | Stable ids, no silent scoring changes, history preserved |
