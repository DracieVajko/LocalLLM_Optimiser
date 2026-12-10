# Blender city benchmark

Task id: `blender_city`. Blender runs **only through MCP** - there is no
Python-script backend.

The model drives a live Blender session with JSON tool calls and builds a dense
low-poly city from a fixed map excerpt. The harness saves `scene.blend` and
renders one deterministic preview for validation; the deliverable is the
openable `.blend` file.

## Prompt

The exact text is `BLENDER_CITY_MCP_PROMPT` in
`lm_optimizer/services/sandbox_lab.py`; the MCP protocol is prepended to it at
run time. The task body:

```text
Using MCP tool calls, build a dense low-poly city in the live Blender scene
from the map excerpt below. Each character is one 4 m cell and the grid is
12 x 12 cells.

MAP (rows top to bottom):
##..##..##..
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
............

Legend: '#' is a city block that must contain 2-4 separate buildings, '.' is a
street (keep it clear of buildings, 2 cells wide), '~' is a river running
across the city, 'P' is a park with trees.

Requirements:
- Build the entire grid, not a subset: at least 60 buildings total.
- Every building is a mesh object with real geometry and a material.
- Scale: one cell is 4 m; ordinary buildings 4-8 m wide and 8-24 m tall.
- Streets are flat strips on the ground, never cubes.
- Vary the heights: at least 3 landmark towers of 20 m or more.
- The park needs at least 4 trees (trunk plus foliage).
- The river must be a separate flat mesh, not a hole in the ground.
- One ground plane under everything.
- A sun light and one camera framing the city from above at an angle.
- Before finish, check [HARNESS SCENE]: if meshes < 60, there is no camera or
  light, or camera_sees is 0, keep building instead of finishing.
```

## Acceptance checks

| Check | What it verifies | Weight | Critical |
|---|---|---:|---|
| `blend_runs` | the saved `.blend` opens in Blender | 2.0 | yes |
| `blend_is_binary` | real `.blend` (zstd/gzip accepted) | 2.0 | yes |
| `blend_min_size` | `.blend` > 16 KB | 1.0 | yes |
| `blend_has_camera` / `blend_has_light` | a camera and a light exist in the opened file | 1.0 each | - |
| `city_mesh_count` | at least 60 mesh objects in the opened file | 2.0 | yes |
| `city_height_variety` | at least 3 meshes >= 15 m, tallest >= 15 m | 1.5 | - |
| `city_footprint` | city spans at least 40 m | 1.0 | - |
| `camera_frames_scene` | camera actually sees the meshes (bounds projection) | 1.5 | - |
| `harness_preview_content` | the harness render is not blank/flat | 1.5 | yes |

All structural checks open `scene.blend` in a separate Blender process
(`lm_optimizer/services/blend_inspect.py`); no check greps model prose or
Python source. Source-text checks (`is_python_code`, `saves_blend`,
`script_defines_scene`, `no_render`, ...) were removed with the script backend.

## Run

```powershell
python -m lm_optimizer.cli.main lab sandbox --task blender_city --model <model-id>
```

The MCP bridge must be running (the app's Blender panel starts it, or use
`tools/start_blender_mcp_owned.py`). Without a bridge the run is reported as
`BACKEND_UNAVAILABLE` - never silently re-run as Python.

Artifacts: `scene.blend`, `mcp_calls.jsonl`, `debug.json`, and the copied
`results/blends/<model>/blender_city/<timestamp>.blend` path shown in the web
UI.

## Historical result

The committed DeepSeek V4.1 Flash `build_scene.py` scored 1.0 under the removed
script backend. It is kept as a reference artifact, not as a current result.
