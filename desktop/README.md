# Desktop app (Rust / egui)

`desktop/` builds the native LLMOptimiser application. The whole workspace UI is
implemented in Rust with egui — there is no WebView, no embedded browser and no
"open Web UI" redirect. The Python engine is started as a local REST API server
and the native window reads/writes it over loopback HTTP. The window opens first;
`src/engine.rs` then uses, in this order: a running engine of the same version, the
packaged engine in `engine/` next to the program, the repository `.venv`, a Python
on `PATH` that has the package. The engine log is `logs/engine.log` in the
per-user folder below.

## What is in the window

All views from the workspace are native pages:

| View | Content |
|---|---|
| Overview | system snapshot, filters, KPI cards, quality chart, model-usage donut, decode bars, runs by model |
| Best settings | start, follow and stop a search for the fastest settings of one model |
| Runs | search/filter/sort table, run detail window |
| Sandbox | pass/fail KPIs, sandbox runs table, task detail |
| Models | model cards and per-model detail with analytics and run tables |
| Summaries | model ratings and average score/decode |
| Compare | run-vs-run metric comparison |
| Ladder | context-ladder rungs and recall evidence |
| Image endpoint | live Prism tests and saved outputs |
| Artifacts | sandbox artifacts and image/audio endpoint outputs |
| CLI & scripts | command reference and settings snapshot |
| MTP models | built-in MTP and draft-model candidates |
| Schedule | scheduled jobs and quiet hours |
| System info | hardware snapshot, selected endpoint health, installed models, update check |
| Settings | General, Endpoints, Benchmark defaults, Safety & advanced, Components (install, update, locate programs), Shortcuts & about |

### Endpoint probe toggles

When several inference servers run at once (for example LM Studio and Unsloth),
only one endpoint should be probed. **Settings → Endpoints** has exclusive
**Probe target toggles** for LM Studio, Unsloth Desktop, Ollama and llama.cpp;
the same compact toggles are in the sidebar footer. Selecting one sets
`provider_override` through `/api/settings`, so `/api/status` and
`/api/lab/loaded-models` query only that endpoint and the sidebar shows only its
health. Switching is optimistic and performed on a background thread (with a
spinner and toast), so slow endpoint probes never block the UI.

### Language, motion and first steps

The window is in nine languages. **Settings → General** has the choice of the
language, the theme and the motion; each follows the system until it is chosen.
Texts are written in English in the code as `tr("…")` or `trf!("… {}", value)`;
the translations are in `lm_optimizer/ui/static/i18n/<language>.json`, which the Web UI
uses too. `tests/test_i18n.py` fails when a language misses a text that Slovak has.
`cargo test` fails on a text without a translation. Three first steps are shown on
**Overview** until there is a result or they are hidden.

### Best settings

The page calls `POST /api/optimize`, reads `/api/optimize/{id}/progress` every two
seconds and stops with `/cancel`. The limits (quality 0.9–1.0, context from 2048)
are those of the engine. Closing the window stops the engine and the search.

### Visual parity, icons, scaling and motion

The native window mirrors the Web UI's `workspace.html` token sheet exactly
(same light/dark palette, radii, type scale, Lucide-style stroke icons and
motion timings). Icons are drawn as vectors in Rust, not font glyphs, so they
stay sharp at any DPI. On Windows the app loads Segoe UI, Georgia (display
serif) and Consolas from the system fonts, with macOS/Linux fallbacks.

**Interface scale** is in the topbar (percentage menu) and **Settings →
General → Appearance** (90, 100, 110, 125, 150, 175, 200 %), with `Ctrl +`,
`Ctrl −` and `Ctrl 0` shortcuts. The choice and the light/dark theme persist in
`%LOCALAPPDATA%\LLMOptimiser\ui_state.json` (or the platform equivalent).

View changes fade/slide in, sidebar items and buttons animate hover/active
states, charts animate in, and the topbar refresh/probe spinners plus toast
notifications animate. All API loading (`refresh`, endpoint switching, settings
saving, Prism tests) runs off the UI thread with a channel back to the frame
loop.

## Requirements

- Rust (the GNU Windows target works with MinGW-w64; Linux and macOS use the default toolchain).
- An engine: the repository `.venv`, or a Python on `PATH` with the package installed. Release packages bring their own (see `packaging/`).
- Linux native window packages: `libxkbcommon-dev libwayland-dev libx11-dev libxi-dev libgl1-mesa-dev`.

## Where runtime files go

The server's `data/`, `results/` and `logs/` never appear next to the exe in
Downloads or on the Desktop:

1. `LM_OPTIMIZER_HOME` if set,
2. the repository root when the exe runs from a checkout (a parent folder has
   `pyproject.toml` and `lm_optimizer/`),
3. otherwise one per-user app folder:
   `%LOCALAPPDATA%\LLMOptimiser` (Windows),
   `~/Library/Application Support/LLMOptimiser` (macOS),
   `~/.local/share/llmoptimiser` (Linux).

## Build

Windows:

```powershell
# From this directory. On Windows with the GNU toolchain, put MinGW on PATH:
#   $env:PATH = "<mingw64>\bin;" + $env:PATH
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

Linux / macOS:

```bash
./build.sh
```

The CI `desktop` job builds all three platforms and attaches the binaries to
the run as artifacts. Complete packages come from `.github/workflows/release.yml`;
a tag `v<version>` publishes them.

## Run

```powershell
.\target\release\llm-optimiser-desktop.exe            # native window
$env:WEB_UI_PORT = "8090"; .\target\release\llm-optimiser-desktop.exe

# Headless self-check: which server owns the port?
.\target\release\llm-optimiser-desktop.exe --probe
# port=8080 open=true ours=None   -> another program owns 8080, the app refuses it
# port=8090 open=true ours=Some("1.11.0")
```

## Add it to the OS search / launcher

From the repository root, register the app in the current user's launcher:

```bash
python -m lm_optimizer install-app            # or: llmoptimiser install-app
```

Windows gets a Start Menu shortcut (`LLMOptimiser`), macOS a
`~/Applications/LLMOptimiser.app` bundle and Linux an XDG `.desktop` entry.
Build the native desktop binary first; the launcher opens it directly.
`uninstall-app` removes the entries.
