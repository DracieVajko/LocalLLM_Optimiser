# Scoring reference

`tests/test_scoring_reference.py` is the source of truth for the sandbox
scoring system. It runs the committed frontier artifacts ("must score 1.0")
and tiny synthetic bad artifacts ("must score low / be vetoed") through the
same harness used by `lab sandbox`.

Run it with:

```powershell
python -m pytest tests/test_scoring_reference.py -v
```

## Reference table (verified 2026-11-10)

| Case | Score | Pass | Critical failures |
|---|---:|---|---|
| `minecraft_world` good artifact | **1.000** | yes | — |
| `minecraft_world` empty completion | **not measured** | no | — (no run to score) |
| `minecraft_world` prose instead of HTML | **0.000** | no | `html_document` |
| `minecraft_world` wrong content (no Three.js) | **<0.6** | no | — |
| `minecraft_world` external asset (`.png`) | **<1.0** | no | negative check fails |
| `minecraft_world` JS syntax error (duplicate function) | **0.000** | no | `js_parses` |
| `minecraft_world` blank canvas | **0.000** | no | `renders_content` (blank) |
| `minecraft_world` single-colour canvas | **0.000** | no | `renders_content` (flat) |
| `company_website` good artifact | **1.000** | yes | — |
| `company_website` empty completion | **not measured** | no | — |
| `company_website` JS syntax error (unbalanced paren) | **0.000** | no | `js_parses` |
| `company_website` JS body without a form | **<1.0** | no | `has_contact_form` |
| `email_write` good artifact | **1.000** | yes | — |
| `email_write` without Subject | **0.000** | no | `has_subject` |
| `blender_city` valid artifacts | **1.000** | yes | — |
| `blender_city` broken Blender run | **0.000** | no | `blend_runs`, `blend_is_binary`, `blend_min_size`, `city_mesh_count` |

## Audit findings fixed

1. **Critical failures were not a veto.** A Blender run that failed every
   artifact check still kept a high weighted score (about 0.71) because the
   regex checks passed. Critical checks now zero the score.
2. **Empty HTML could score 0.5 on the web task.** Negative checks ("no
   external scripts/styles") are satisfied by an empty file. `html_not_empty`
   is now a critical check (at least 50 characters).
3. **Regex checks matched prose.** A page saying "no Three.js, no voxels"
   passed `has_threejs`/`has_voxel_cubes`. The checks now require real code
   constructs (`<script src=...three...js>`, `BoxGeometry(`, `InstancedMesh(`,
   `grass:`, `stone:`, `water:`, `PerspectiveCamera`, `.lookAt(`,
   `requestAnimationFrame(`).
4. **`blend_runs` was not scored.** A Blender crash could be hidden by a
   stale `scene.blend` from a previous attempt. `blend_runs` is now a critical
   custom check, and `blend_is_binary`/`blend_min_size` remain critical.
5. **`blender_city_bridge` wrote the script to the wrong artifact.** Its
   artifact list started with `scene.blend`, so the runner wrote the Python
   text there and executed the wrong file. The list now starts with
   `build_scene.py`. (The bridge and skyblock Blender tasks were later removed;
   `blender_city` is the only Blender task.)
6. **Prompt/scoring mismatch.** The prompt asked for first-person controls and
   block editing while the intended output is an automatic orbit scene. The
   prompt now asks for an orbiting camera and the check is `has_camera`.
7. **A page with broken JavaScript scored 1.0.** `minecraft_world` and
   `company_website` were checked only by regexes, so an HTML file whose inline
   script does not parse still earned full marks while rendering nothing. Both
   tasks now run every inline script through `node --check` (`js_parses`,
   critical). Import maps and JSON script blocks are skipped. Real examples
   caught this way: a duplicate `generateWorld` function (Nemotron 74B
   minecraft), an unbalanced parenthesis (gpt-oss company site), a Python-style
   keyword argument `getTerrainHeight(x, y: 0, z)` (Bonsai minecraft) and a
   stray `...` spread (Swift company site).
8. **Prose in `index.html` passed the HTML checks.** The qwen 9B company-site
   artifact was ten lines of reasoning that *described* a viewport tag and a
   media query, and still scored 0.81 because the regexes matched the
   description. `html_document` (critical) now requires the file itself to
   start with `<!DOCTYPE html>` or `<html>` after optional comments.
9. **`has_table_or_grid` was too literal.** A page using
   `display: grid` or `grid-template` in CSS failed. Both forms now count.
10. **`has_subject` rejected legitimate wording.** The prompt says "Subject
    line"; the check demanded the exact string `Subject:` at byte 0, so
    `Subject line: ...` and a leading `**` failed. The pattern now accepts
    `Subject`/`Subject line` with `:` or `-` after optional leading
    non-word characters. A reasoning dump before the email still fails, which
    is intended.
11. **Blender syntax errors were only found by running Blender.** A model
    script with an `IndentationError` cost a full headless render before
    failing. `is_python_code` is now a critical check on all Blender tasks, so
    the syntax error is reported instead.
12. **A non-run was scored 0.00.** Twelve rows showed a 0.00 after 0.1-0.8 s
    (four tasks in one second) because the engine never loaded but the harness
    wrote an empty artifact and scored it. `SandboxResult.status` is now
    `measured` / `not_measured`; empty completions and generation exceptions
    are `not_measured` with a `None` score and are excluded from every mean.
13. **A blank canvas scored 1.00.** Bonsai's minecraft page was 100 % dark and
    gpt-oss's was a single flat tone; both scored 1.00 because only the HTML
    text was checked. `renders_content` (critical) screenshots the artifact and
    measures the pixels: `blank` (>= 97 % dark) and `flat` (one tone) fail.
    The e4b, 74b and DeepSeek scenes still pass, so the check is not a blanket
    penalty.
14. **`load_s` was a 30.0 fallback.** 39 of 50 bake-off rows showed exactly
    30.0 s, which is `LOAD_RESPONSE_TIMEOUT_S` (server loaded the model but
    never answered), not a measurement. Those rows now record `load_s=null`
    and `load_measured=false`.
15. **`research_synthesis` could never reach 1.00.** Every model capped at
    0.867 = 6.5/7.5 because `mentions_unknown` only accepted "not
    stated/provided/mentioned". It now accepts "not specified", "not covered",
    "unclear", "unknown", "insufficient", "cannot be determined" and "the
    sources do not say/state/specify/answer/cover".
16. **A pure white frame counted as content.** `renders_content` accepts
    anything that is not blank/flat; a 3D task now additionally requires the
    verdict `ok` (sd >= 6), so a page with a near-uniform canvas fails. A pure
    white image is classified `flat` (mean 255, sd 0, one tone) and is covered
    by `tests/test_png_stats.py`.
17. **`deep_research_report` kept the narrow gap-wording regex.** It now uses
    the same broad pattern as `research_synthesis`, so "not specified" is
    accepted there too.
18. **`email_and_calendar` rejected "Subject line:".** It now shares
    `email_write`'s pattern (`Subject` / `Subject line`, `:` or `-`).
19. **`creative_3d_voxel_island` never parsed its JavaScript.** `js_parses` now
    also checks `.js` artifacts with `node --check`, and the task treats it as
    critical.
20. **The two report tasks had no render check.** A page whose text exists but
    renders blank could still score on text alone; both now run
    `renders_content`.

## What the reference does not prove

Static regex checks cannot prove that the page is visually correct or that the
3D scene matches the prompt. `js_parses` proves the script is syntactically
valid, not that it runs without a runtime error. The committed example is
additionally verified by a headless Chromium screenshot
(`minecraft_world_preview.png`, captured through
`tools/html_shot.py` so asynchronous scene building finishes first) and a real
Blender run (120 frames + `scene.blend`), which cover the visual side. Use
`tools/compare_models.py` to put those visuals side by side.

## Scoring version 10

- `language_puzzle`: a wrong answer costs its share of the score. Before, one
  wrong word of twelve made the whole test 0.
- `research_synthesis`: `mentions_unknown` is gone, because the task never asks
  for a list of gaps. `resolves_conflict` replaces it: the answer has to say
  that the two sources measured different hardware.
- Picture tasks: `**three** dogs` counts like `three dogs`,
  "impossibility" like "impossible", and the prescription may be copied as it
  is written (`CETRIZINE`).
- `llmoptimiser lab rescore` judges stored text answers again by these rules,
  without a model. It copies the history first, and every changed row keeps its
  old result in `before_rescore`. `--dry-run` only lists the changes.
