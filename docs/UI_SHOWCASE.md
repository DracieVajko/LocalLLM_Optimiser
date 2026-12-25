# UI showcase — every surface and output

LLMOptimiser has one local workspace with several faces: a browser UI, a native
desktop window, a CLI and a versioned REST/WebSocket API. This document maps each
surface to screenshots captured from a real local instance on 2026-12-22 and
describes the outputs the tool produces.

> Screenshots were captured from a live local backend (LM Studio + local SQLite
> history). No credentials or tokens are shown. All images live in
> [`docs/media/`](media/) so they render on GitHub without external hosting.

## Animated tour

[![LLMOptimiser showcase](media/showcase.gif)](media/video/llmoptimiser-showcase.mp4)

- **Video (MP4, ~19 s):** [`media/video/llmoptimiser-showcase.mp4`](media/video/llmoptimiser-showcase.mp4)
- **Poster:** [`media/showcase-poster.png`](media/showcase-poster.png)
- **GIF (README embed):** [`media/showcase.gif`](media/showcase.gif)

The tour walks through Overview → Runs → Sandbox → Models → Model detail →
Compare → Settings → dark mode → Sandbox on a 1280×800 viewport.

## Web UI (`lmoptimiser-web`, default `http://127.0.0.1:8080`)

The Web UI is one self-contained workspace template
(`lm_optimizer/ui/templates/workspace.html`) backed by the local `/api` routes
and a WebSocket for live run progress. It ships light and dark themes, a
command palette (`Ctrl K`), responsive layout down to 390 px, and a zero-violation
axe-core pass on the tested views (WCAG 2.2 A/AA tags).

### Overview

![Overview light](media/screenshots/overview-light.png)

- System snapshot (CPU, GPU, VRAM, loaded models, RAM, disk), time-range and
  model filters, KPI cards (runs, average quality, latency, decode/prefill),
  SVG quality history, model-usage donut, decode-speed bars, and expandable
  per-model run groups with stage averages.

### Runs

![Runs](media/screenshots/runs-light.png)

- Model-grouped history with search, model/status filters, sort, expandable
  run rows (prompt + stage breakdown), CSV/JSON export, star ratings, and a
  **Tidy up** bulk mode for archive/delete.

### Sandbox

![Sandbox](media/screenshots/sandbox-light.png)

- Runs grouped **by model** (pass/fail/not-measured chips per task) or **by
  test** (compare every model that ran the selected test), with artifact
  previews, AI compare and bulk cleanup of failed/not-measured/success runs.

### Models and Model detail

![Models](media/screenshots/models-light.png)

![Model detail](media/screenshots/model-detail-light.png)

- Model cards with load state, parameters, quantisation, decode speed, run
  count and best score. Opening a model shows decode speed by context size,
  quality over time, best configuration, preset export/apply controls and the
  full run table.

### Compare

![Compare](media/screenshots/compare-light.png)

- Run-vs-run comparison (metric deltas, timing breakdown, output diff, score
  history overlay) and AI model compare (blind judge over scores + artifacts),
  selected through the compare tray or directly from Runs/Sandbox.

### Summaries, Ladder, Artifacts

| View | What it shows |
|---|---|
| Summaries | Weighted preferences (speed/quality/context), best-in-category and model ratings. |
| Ladder | Read-only context-ladder evidence: rung speeds, chosen context, recall verdicts; never starts a measurement. |
| Artifacts | Every generated file with preview/open/download/copy-link (HTML, STL/3D, images, text) plus image-endpoint outputs. |

![Ladder](media/screenshots/ladder-light.png)

![Artifacts](media/screenshots/artifacts-light.png)

### Image endpoint, CLI & scripts, MTP, Schedule, System info

![Image endpoint](media/screenshots/image-endpoint-light.png)

- **Image endpoint** — live image/audio/OCR/vision tests against the local
  endpoint (`PRISM_URL`, default `http://127.0.0.1:8101`) with saved outputs.
- **CLI & scripts** — copyable command reference, custom script presets,
  service settings, configuration JSON editor and session diagnostics console.
- **MTP models** — built-in MTP vs draft-model candidates and measured speedups.
- **Schedule** — delayed/daily/weekly jobs with post-actions and quiet hours.
- **System info** — hardware snapshot, backend endpoint health, installed
  models and update check.

![CLI & scripts](media/screenshots/cli-light.png)

### Settings

![Settings](media/screenshots/settings-light.png)

![Settings endpoints](media/screenshots/settings-endpoints-light.png)

- Five tabs: **General** (theme, local-first notes, workspace summary),
  **Endpoints** (LM Studio, image endpoint, Ollama, llama.cpp, Unsloth URLs and
  provider override), **Benchmark defaults** (profile, thresholds,
  repetitions, timeout, output cap, vision model), **Safety & advanced**
  (auto-unload, RAM watchdog, web host/port, hardware overrides) and
  **Shortcuts & about**. Everything saves through `/api/settings`.

### Dark theme and mobile

| Dark theme | Mobile (390×844) | Mobile navigation |
|---|---|---|
| ![Dark overview](media/screenshots/overview-dark.png) | ![Mobile overview](media/screenshots/overview-mobile.png) | ![Mobile nav](media/screenshots/navigation-mobile.png) |

- Dark theme uses a carbon background with signal-lime accents; mobile collapses
  the sidebar into a drawer and stacks cards/forms without horizontal overflow.

## Desktop app

`desktop/` builds `llm-optimiser-desktop.exe` (Rust, pure egui — **no WebView
and no Chromium**). The full workspace UI is implemented natively in Rust and
talks to the local REST API only: Overview, Runs, Sandbox, Models, Summaries,
Compare, Ladder, Image endpoint, Artifacts, CLI & scripts, MTP models, Schedule,
System info and Settings (including endpoint probe toggles for LM Studio,
Unsloth, Ollama and llama.cpp so only one inference endpoint is probed at a
time). It preserves the Web UI's visual language (dark ink sidebar, warm paper
canvas, lime accent, cards, pills, charts) and never opens a browser for its own
UI.

Both surfaces use the same design tokens, vector icon set, type scale and motion
timings; the Web UI sidebar also carries the same probe-endpoint toggles. The
desktop app adds system-font typography, an interface-scale selector
(topbar + Settings → General, 90–200 %, persisted), animated view/hover/chart
transitions and non-blocking background refreshes for endpoint switching. The
Web UI remains the optional surface for headless/SSH systems.

`desktop/README.md` documents build steps, `--probe`, `WEB_UI_PORT` and the
per-user data directory. A prebuilt Windows executable is committed at the
repository root for convenience.

## CLI and API outputs

| Surface | Example | Where it lands |
|---|---|---|
| CLI (`llmoptimiser`, alias `lm-optimizer`) | `llmoptimiser status`, `models`, `optimize`, `lab sandbox`, `skills list` | stdout + `results/` |
| Optimization report | best configuration, tested candidates, gates, winner | `results/<model>-best.md` / JSON |
| Run history | pause/resume checkpoints, score history | `data/optimizer.db` (SQLite), `results/` |
| Sandbox artifacts | `index.html`, `scene.blend`, `preview.png`, `part.stl`, `model.py`, `review.txt` | `results/sandbox/<task>/<run>/` (git-ignored) |
| Ladder reports | context sweep + recall verdict | `results/<model>-ladder.json`, `/api/lab/ladder` |
| MTP evidence | built-in MTP vs draft-model speedups | `/api/lab/mtp`, Web UI MTP view |
| Presets | LM Studio / Ollama / llama.cpp / Unsloth config exports | `lmstudio-presets/`, `ollama-configs/`, `python -m lm_optimizer preset-export` |
| API | REST under `/api/*`, WebSocket `/ws/optimize/{run_id}` | OpenAPI at `/docs` while the server runs |

The sandbox's goal is evidence, not just text: HTML is rendered and checked,
CAD produces a watertight STL, Blender produces a `.blend` plus a
harness-rendered preview, and every artifact stays attached to its run.

## Reproducing the captures

```bash
# 1. Start the API + Web UI on a local port
WEB_UI_PORT=8099 python -m lm_optimizer.web_main

# 2. Capture the views with Playwright (project docs screenshots are from a
#    real local instance at 1440x900, 390x844 mobile, light + dark).
#    The repository does not bundle the capture helper; screenshots in
#    docs/media/screenshots are the committed reference.
```

The committed screenshots were verified during the 2026-12-22 audit:

- all 14 views navigated without console or page errors,
- mobile viewport 390×844: `scrollWidth == innerWidth` (no horizontal overflow),
- axe-core (tags `wcag2a, wcag2aa, wcag21a, wcag21aa, wcag22aa`): 0 violations
  on Overview (desktop + mobile) and Settings (desktop) in light mode,
- command palette (`Ctrl+K`), Settings tabs, theme toggle and model detail
  interactions exercised in Playwright.

## Historical screenshots

Older captures from 2026-10-01/2026-12-08 remain in [`docs/screenshots/`](screenshots/)
for historical context; the current reference UI is this page and the Overview
section of the README.
