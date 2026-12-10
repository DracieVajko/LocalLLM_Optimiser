# Frontier benchmarks

> This page documents the original frontier benchmark run. The live task
> definitions and weights are in `lm_optimizer/services/sandbox_lab.py`; the
> current check reference is
> [`scoring_reference.md`](scoring_reference.md). Where the two disagree, the
> code and `scoring_reference.md` are authoritative.

This folder contains the reproducible **frontier-model benchmarks** used to
compare local LM Studio models against hosted frontier models on the same tasks.
Only the frontier/agent artifacts and results are committed here; local model
results are kept outside git (they are machine-specific).

Tasks and their docs:

| Task | Doc |
|---|---|
| `email_write` | prompt in `benchmarks/compare/prompts/email_write.txt` |
| `minecraft_world` | this page |
| `company_website` | prompt in `benchmarks/compare/prompts/company_website.txt` |
| `blender_city` | [blender_city.md](blender_city.md) |
| `deep_research_report` | [deep_research.md](deep_research.md) |
| `deep_research_online` | [deep_research_sources.md](deep_research_sources.md) |

The comparison tooling and the current score table live in
[`benchmarks/compare/`](../../benchmarks/compare/README.md) and `SCOREBOARD.md`.

## Task: Minecraft-style voxel world

Two modes share one artifact format and one acceptance harness:

| Mode | Task id | What it measures |
|---|---|---|
| Creative generation | `minecraft_world` | What the model builds from a short brief |
| Iterative development | `minecraft_iterate` | How it improves an existing world on a follow-up request |

The prompt is a short creative brief: a beautiful, playable Minecraft skyblock
world in one self-contained HTML file, Three.js r160 from the pinned CDN, the
injected Pixel Perfection atlas (placeholder handshake and per-face UVs), free
orbit and zoom, and block placement and destruction. Everything else - island
shape, structures, vegetation, animation, atmosphere, gameplay - is the model's
decision. The prompt does not prescribe objects or counts.

The exact text lives in
`lm_optimizer/services/sandbox_lab.py` (`MINECRAFT_BASE_PROMPT`,
`MINECRAFT_TECHNICAL_CONTRACT`) and is exported by
`python tools/export_all_prompts.py`; see
[`prompts/system/minecraft_world_prompt.md`](../../prompts/system/minecraft_world_prompt.md).

### Task maturity

Not every task's number deserves the same trust. `GET /api/lab/sandbox-tasks`
returns a `status` per task:

| Status | Meaning |
|---|---|
| `verified` | Ground truth is checked and the checks are known to distinguish (email, calendar, language, chaos notes, research). |
| `calibrating` | The harness is real but the task has not been calibrated over many model outputs (web, Minecraft, Blender, CAD, security review). |
| `experimental` | The reference answer or scoring has known gaps - use it as a signal, not a ranking (vision tasks). |

### Score groups

| Group | Weight | What belongs there |
|---|---:|---|
| Visual | 50 % | atlas/UV use, grass/stone/vegetation, vision judge on the render |
| Functional | 30 % | camera aimed at the island, orbit, place, destroy |
| Technical | 20 % | one valid HTML file, Three.js loaded, JS parses, non-flat render |

The final score is the weighted mean of the measured groups. A group that
cannot be measured (no vision model, no browser) is dropped and the remaining
weights renormalise. A critical failure (no HTML, unparseable JS, empty render)
vetoes the attempt to `0.0`. The breakdown is stored as `score_groups` next to
`final_score`.

### Historical artifact

The committed artifact in
[`deepseek_agent/minecraft_world/`](../../benchmarks/deepseek_agent/minecraft_world/)
was produced by an older prompt (flat-colour voxels, automatic orbit, no
player controls) and is kept only as a rendering reference. It is not a
result of the current benchmark and its 1.0 is not comparable with current
runs.

### Textures and license

The committed example uses **Pixel Perfection** by Hugh "XSSheep" Rutland,
licensed **CC BY-SA 4.0**. Only 19 basic block textures are included; they are
packed into a 5x4 atlas and embedded as a base64 data URI so the artifact stays
a single file. Attribution and the full license are in
[`deepseek_agent/minecraft_world/textures/pixel_perfection/`](../../benchmarks/deepseek_agent/minecraft_world/textures/pixel_perfection/):

- [NOTICE.md](../../benchmarks/deepseek_agent/minecraft_world/textures/pixel_perfection/NOTICE.md)
- [LICENSE-CC-BY-SA-4.0.txt](../../benchmarks/deepseek_agent/minecraft_world/textures/pixel_perfection/LICENSE-CC-BY-SA-4.0.txt)
- [ATLAS.md](../../benchmarks/deepseek_agent/minecraft_world/textures/pixel_perfection/ATLAS.md)

The texture work is CC BY-SA 4.0; the surrounding code stays under the
repository's MIT license. The original Minecraft textures are **not** used.

A procedural atlas (`deepseek_agent/minecraft_world/texture_atlas.js`) remains
available as an asset-free alternative for models that should generate their
own textures.

## Acceptance criteria (same harness for every model)

The check list is the `checks` tuple of `MINECRAFT_WORLD_TASK` in
`lm_optimizer/services/sandbox_lab.py`; each check carries its weight, group
and a model-facing hint. The groups and weights are described above.

The static web validator also verifies that the HTML parses, has a title, lang
and viewport, inline JS syntax, and no external scripts or missing assets.
Textures, vegetation and polish are scored in the visual group; a missing
atlas lowers that score but is not a hard gate, because the world still
renders and is still judged.

## Frontier result (DeepSeek V4.1 Flash agent)

The 1.0 below for `minecraft_world` is a historical result of the old
auto-orbit prompt and is **not** comparable with current runs.

| Task | Score | Pass | Artifact |
|---|---:|---|---|
| `minecraft_world` (historical) | **1.0** | yes | [index.html](../../benchmarks/deepseek_agent/minecraft_world/index.html) |
| `company_website` | **1.0** | yes | [index.html](../../benchmarks/deepseek_agent/company_website/index.html) |
| `email_write` | **1.0** | yes | [email.txt](../../benchmarks/deepseek_agent/email_write/email.txt) |
| `blender_city` (historical, script backend) | **1.0** | yes | [build_scene.py](../../benchmarks/deepseek_agent/blender_city/build_scene.py) |

Full table: [frontier_comparison.md](frontier_comparison.md).

The Blender row is historical: it was produced under the removed Python-script
backend. Blender is now MCP-only, so that score is not comparable with current
runs. The `.blend` it produced was opened in background Blender and structurally
validated (60+ meshes, height variety, footprint, camera, light).

The Minecraft page was verified in a real browser: Three.js loaded, the canvas
rendered 21 draw calls / 35,844 triangles, the centre pixel was grass green, and
the console had no errors.

![Minecraft-style skyblock preview](minecraft_world_preview.png)

The preview above is a headless Chromium screenshot of the committed
`minecraft_world/index.html` (1280x720), not an illustration.

## Reproduce

Score the committed artifacts with the same harness:

```powershell
python tools/agent_benchmark.py --tasks minecraft_world,company_website,email_write,blender_city
```

Run the same task against a local model:

```powershell
python -m lm_optimizer.cli.main lab sandbox --task minecraft_world --model <model-id>
```

Customise the scene while keeping the same skyblock base:

```powershell
python -m lm_optimizer.cli.main lab sandbox --task minecraft_world ^
  --model <model-id> --scene "fewer trees, a lighthouse and a bigger pond"
```

`--custom-prompt "..."` replaces the whole prompt when you need full control.
Keep the base grass/dirt/stone island and (optionally) water in the brief if you
want all static checks to pass.

Regenerate the frontier-only report:

```powershell
python tools/bakeoff_report.py --frontier-only --out-dir docs/benchmarks
```

## Notes

- The Minecraft scene loads Three.js r128 from jsDelivr, so the page needs
  network access for the library; everything else is inside the file.
- Local model scores (LM Studio, RTX 3060 6 GB) are intentionally **not**
  committed. They remain in `results/` and in the desktop comparison files.
