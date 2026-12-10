# Minecraft skyblock benchmark

This page describes the task; the prompt itself lives in code so the two can
never disagree. The canonical text is
`MINECRAFT_BASE_PROMPT` in `lm_optimizer/services/sandbox_lab.py`, and
`python tools/export_all_prompts.py` writes an editable copy of every prompt,
including this one, into `tasks/minecraft_world.*.txt`.

## Two modes

| Mode | Task id | What it measures |
|---|---|---|
| Creative generation | `minecraft_world` | What the model builds from a short brief |
| Iterative development | `minecraft_iterate` | How it improves an existing world on a follow-up request |

The creative brief is deliberately short: one self-contained HTML file, the
Three.js CDN, the texture-atlas handshake, free orbit/zoom and block placement
and destruction. Everything else - island shape, structures, vegetation,
animation, atmosphere, extra gameplay - is the model's decision. The prompt
does not prescribe trees, a cabin, a waterfall or any object count.

The runtime needs a texture the model cannot see while generating it, so the
atlas layout stays in the prompt; that is a protocol, not a design checklist.
Each block face must sample the injected atlas with UVs; flat-coloured cubes
still score, but lower.

## Iterative development

```powershell
python -m lm_optimizer.cli.main lab sandbox-iterate --model <model-id> --steps 3
```

Step 1 is the creative world. Steps 2..n take the previous `index.html`, strip
the injected atlas blob back to the placeholder, and ask for a complete updated
file. The default follow-ups are the natural ones: an animal that walks and
eats grass, clouds, a day/night cycle and shadows, then weather and ambient
details. Pass `--instruction "..."` (repeatable) to use your own. Pass
`--start-from world.html` to improve an existing file without a creative step.

Every step is a normal sandbox run: same acceptance checks, its own row in
`results/sandbox_runs.jsonl`, and a score after each iteration. The chain
summary is written to `results/sandbox-iterate-*.json`.

## What the score means

The checks are grouped, and the final score is the weighted mean of the groups:

| Group | Weight | What belongs there |
|---|---:|---|
| Visual | 50 % | texture atlas use, terrain materials, vegetation, vision judge on the render |
| Functional | 30 % | camera aimed at the island, orbit, place and destroy blocks |
| Technical | 20 % | single valid HTML file, Three.js loaded, JS parses, non-flat render |

A group that could not be measured (for example no vision model configured) is
dropped and the remaining weights are renormalised. A critical check (no HTML,
unparseable JS, empty render) still vetoes the attempt to `0.0`.

The per-group scores are reported as `score_groups` next to `final_score`, so a
beautiful world with a simple builder and an ugly feature-complete one are
distinguishable instead of collapsed into one number.

## Run locally

```powershell
# Creative only
python -m lm_optimizer.cli.main lab sandbox --task minecraft_world --model <model-id>

# Creative + two follow-ups
python -m lm_optimizer.cli.main lab sandbox-iterate --model <model-id> --steps 3
```

Artifacts: `results/sandbox/<task>/<timestamp>_<model>/index.html`, plus the
vision render when a browser and a vision model are available.
