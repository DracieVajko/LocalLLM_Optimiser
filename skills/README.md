# Agent skills — CAD and 3D modeling

48 agent skills (`SKILL.md` files with their references, scripts and assets)
for computer-aided design, Blender scene building, rendering, simulation and
manufacturing checks. Loaded by `lm_optimizer.services.skills` and exposed to
the Blender MCP agent through the `list_skills` / `read_skill` tools and to
people through `lm-optimizer skills`.

## Layout

| Folder | Skills | What they cover | Source |
|---|---|---|---|
| `original/` | 1 | `blender-studio`: studio-in-a-folder product film method | This repository |
| `blender/` | 28 | Blender 5.x core, modeling, materials, rigging, animation, rendering, export, QA — plus 45 headless Blender tools | [EL4CTEO/blender-skills](https://github.com/EL4CTEO/blender-skills) (MIT) |
| `blender-agent/` | 5 | Isolated MCP sessions, staged scene construction, visual gates, voxel dioramas, rig verification | [oh-ashen-one/blender-agent-skills](https://github.com/oh-ashen-one/blender-agent-skills) (MIT) |
| `cad/` | 8 | `cad` (build123d parametric modeling), `build123d`, `sculta` and `fusion` (short rules added to the tests of that engine), `engineering-drawing`, `fea`, `print3d`, `sendcutsend` | MIT (see `SOURCES.json`) |
| `modeling/` | 4 | Blender Python integration, Geometry Nodes, hard-surface modeling, rigging/animation | Installed agent skills (MIT) |
| `render/` | 1 | Photoreal Cycles renders of CAD models and products | Installed agent skill (MIT) |
| `simulation/` | 1 | URDF/SRDF/MJCF robot and world descriptions | Installed agent skill (MIT) |

`SOURCES.json` records the exact upstream URL, commit and licence for every
group. Every bundled skill is MIT licensed; the licence files sit next to the
groups they cover.

## Use it

```bash
# list every skill (id, category, description)
lm-optimizer skills list

# filter by keyword and show categories
lm-optimizer skills search "hardsurface bevel"
lm-optimizer skills search "build123d"

# print one skill's SKILL.md and its bundled files
lm-optimizer skills show blender/blender-core
lm-optimizer skills show cad/cad
```

In Python:

```python
from lm_optimizer.services.skills import get_skill, read_skill, search_skills

skill = get_skill("blender/blender-staged-scene-construction")
text = read_skill("cad/cad", max_chars=6000)
```

Inside a Blender MCP session the model can call:

```json
{"tool": "list_skills"}
{"tool": "read_skill", "name": "blender/blender-core"}
```

The agent reads the skill from this folder; no network access is needed.

## Provenance and refresh

The third-party groups were copied with their reference files and scripts:

```bash
git clone --depth 1 https://github.com/EL4CTEO/blender-skills /tmp/el4cteo-skills
cp -r /tmp/el4cteo-skills/skills/. skills/blender/
cp /tmp/el4cteo-skills/LICENSE skills/blender/LICENSE

git clone --depth 1 https://github.com/oh-ashen-one/blender-agent-skills /tmp/ashen-skills
cp -r /tmp/ashen-skills/<skill-dir> skills/blender-agent/
```

Update the commit hashes in `SOURCES.json` when refreshing. Only `SKILL.md`,
`references/`, `scripts/`, `agents/` and licence files are needed — do not copy
the demo/asset folders from the upstream repositories.
