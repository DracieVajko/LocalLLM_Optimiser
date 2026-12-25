# Blender MCP Integration — LLMOptimiser

## Overview
Models can generate 3D scenes in Blender. The LLMOptimiser can benchmark
and score these scripts via the `blender_city` sandbox task and the `code_runner`
subprocess harness. For live control, the optimizer connects to Blender directly
via TCP (port 9876) — **no separate MCP-Link server is needed**.

## Prerequisites
1. **Blender 4.2+** installed ([blender.org/download](https://www.blender.org/download/))
2. **blender-mcp add-on** installed in Blender (auto-installable via
   `uvx mcp-for-blender install-addon`)
3. **LM Studio** running with the local server enabled (port 1234)

## Seamless setup (one command)
```bash
python -m lm_optimizer blender-mcp --apply
```
This auto-detects Blender, the MCP add-on and LM Studio, and prints the status.
If the add-on is missing, it attempts to install it automatically via `uvx`.

## How it works
- The `blender-mcp` add-on (ahujasid's, MIT license) starts a TCP server on
  port 9876 inside Blender.
- LLMOptimiser connects directly to this socket and sends JSON commands:
  `execute_code`, `get_scene_info`, `get_viewport_screenshot`, `ping`, etc.
- No separate MCP-Link server, no config files, no copy-paste.

## Bridge variants

- `BLENDER_MCP_BACKEND=auto` (default): use the **stdio bridge**
  (`lm_optimizer/services/blender_mcp_stdio.py`, a Python port of the Cindy
  `blender-mcp` plugin worker) when a local `mcp-for-blender` executable is
  found, otherwise talk directly to the add-on TCP socket.
- `BLENDER_MCP_BACKEND=stdio`: spawn `mcp-for-blender` (resolved from
  `BLENDER_MCP_EXE`, PATH, `~/.local/bin` or the `uv` tool directory) and
  expose its 12 tools - including `get_addon_status`, `look`, `search_assets`,
  `import_asset` and the generators. Telemetry is disabled in the child.
- `BLENDER_MCP_BACKEND=socket`: legacy direct TCP client on `127.0.0.1:9876`.

See [BLENDER_MCP_REVERSE_ENGINEERING.md](BLENDER_MCP_REVERSE_ENGINEERING.md)
for the full protocol trace of the Cindy plugin and `mcp-for-blender`.

Asset and generator tools need network access; the sandbox enables them only
when a task sets `network_allowed=True`. Offline benchmark tasks keep
`get_addon_status`, `look`, `execute_code`, `get_scene_info`, `finish` and the
skill tools.

## How the optimizer uses Blender

There is exactly one execution backend: **MCP**. The model drives the live
Blender session with JSON tool calls (`get_scene_info`, `execute_code`,
`finish`). Every call, its arguments, the response, errors and durations are
recorded in `mcp_calls.jsonl`; the harness snapshots `scene.blend` and renders
`preview.png` through the same connection at the end.

If the bridge is unavailable the run reports `BACKEND_UNAVAILABLE` instead of
falling back to anything else. The model never writes or runs a Python script.

The produced `.blend` is validated independently of the model's own report
(`blend_inspect.py`): meshes, materials, collections, camera, light, height
variety, footprint, and whether the camera actually frames the scene
(`world_to_camera_view` over the mesh bounding boxes). The harness also renders
one deterministic preview (fixed engine, samples, resolution, seed) and checks
its pixels - a blank, flat or almost-entirely-background frame fails the task.
Execution metrics (turns, tool calls, errors) and artifact quality are scored
separately.

## text-to-cad (recommended for real CAD)
For manufacturable 3D models, use [text-to-cad](https://github.com/earthtojake/text-to-cad):
```bash
uv tool install cad --python 3.13
cad run model.py          # build (standalone; no server needed)
# cad server start        # only for the interactive viewer
cad model export <id> model.glb  # export
cad run render.py         # render (Cycles)
```
This produces STEP/STL/3MF/GLB files from build123d Python scripts, with
Blender rendering via `cad run render.py` (auto-provisions bpy 5.2.3).

## Blender agent skills and further reading

The MCP prompt already carries the craft rules that matter for a sandbox run
(staged builds, data-API geometry, scene verification, no in-session renders).
For interactive agents, these external skill collections go deeper:

| Resource | What it is |
|---|---|
| [EL4CTEO/blender-skills](https://github.com/EL4CTEO/blender-skills) | 28 tested Blender 5.x agent skills (modeling, UVs, PBR, rigging, animation, export, QA). MIT. Install per agent with `npx @el4cteo/blender-skills --agent <claude\|codex\|opencode\|...>`. |
| [oh-ashen-one/blender-agent-skills](https://github.com/oh-ashen-one/blender-agent-skills) | Five MCP-focused skills: isolated MCP sessions on their own port, staged scene construction, honest visual gates, voxel dioramas, rig verification. MIT. |
| [Blender MCP server (Blender Lab)](https://www.blender.org/lab/mcp-server/) | Blender's own MCP server project. |

They are now bundled, together with CAD/engineering/rendering skills, in
[`skills/`](../skills/README.md) (45 MIT-licensed skills, provenance in
`skills/SOURCES.json`). A sandbox model can load them at run time with the
harness tools `{"tool": "list_skills"}` and
`{"tool": "read_skill", "name": "blender/blender-core"}`; people can browse
them with `lm-optimizer skills list|search|show`. The distilled craft rules in
`MCP_SYSTEM_SPEC` remain the always-present baseline.

## Blender bridge API (LensWright parity)

The direct bridge from LensWright lives in
`lm_optimizer/services/blender_bridge.py` and is exposed under `/api`:

- `GET /api/blender/status` — `ping` + `get_addon_info` (never fails when
  Blender is offline; returns `connected: false` with a reason)
- `GET /api/blender/scene`, `GET /api/blender/objects`
- `POST /api/blender/execute` — runs `bpy` code; requires `confirm=true`
- `POST /api/blender/screenshot` — writes a viewport PNG and returns it
- `POST /api/blender/import|export` — STEP/STL/OBJ/GLB/PLY/FBX/USD/SVG/3MF,
  trying the Blender 3.x/4.x/5.x operator locations in order
- `GET /api/3d/formats` — supported CAD/3D formats and runtimes

Blender validation (`blend_inspect.py`) now resolves Blender through the same
shared locator as rendering (`find_blender()`), so Program Files installs are
found even when `blender` is not on `PATH`.

## Troubleshooting
- **Blender MCP not detected**: Start Blender with the MCP add-on enabled.
  The add-on's server starts automatically when Blender opens.
- **EEVEE compute shaders fail** (`HW_UNSUPPORTED`): Use Cycles at low samples (16–32)
  instead. The `cad run render.py` flow uses Cycles by default.
- **Model loading guardrail**: LM Studio refuses large models (>14 GB). Adjust
  guardrails in LM Studio Settings → Advanced.
- On Windows, use forward slashes in file paths inside Python scripts.
- For headless rendering, ensure `blender` is on PATH or set `BLENDER_PATH`.

## Honest limits
- Modelling a real product is the slowest step for an agent.
- The agent does not have your taste — use the gates and references.
- Final renders: 5–8 s/frame on RTX 4090; 1–2 h for a 30 s film.
- macOS and Linux are untested for the optimizer itself.
