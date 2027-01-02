# LLMOptimiser

[![ci](https://github.com/DracieVajko/LocalLLM_Optimiser/actions/workflows/ci.yml/badge.svg)](https://github.com/DracieVajko/LocalLLM_Optimiser/actions/workflows/ci.yml)
[![python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![license](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![sponsor](https://img.shields.io/badge/sponsor-GitHub-ea4aaa?logo=github)](https://github.com/sponsors/DracieVajko)

**Finds the settings with which an AI model runs best on your own computer,
and lets you compare models on real tasks.**

![The overview page of LLMOptimiser](docs/media/screenshots/app-overview.png)

![One run with its output, charts and table](docs/media/screenshots/app-results.png)

## Download and use

You do not need Python or any other tool to run LLMOptimiser. You do need a
program that runs the models; [LM Studio](https://lmstudio.ai) is the one that is
tested best.

1. **Download** the package for your system from
   **[Releases](https://github.com/DracieVajko/LocalLLM_Optimiser/releases/latest)**:

   | System | File |
   |---|---|
   | Windows 10/11 | **`llmoptimiser-windows-x86_64-setup.exe`** (installer), or `llmoptimiser-windows-x86_64.zip` without installing |
   | Mac with Apple Silicon | **`llmoptimiser-macos-arm64.dmg`** (disk image), or `llmoptimiser-macos-aarch64.tar.gz` |
   | Mac with Intel | **`llmoptimiser-macos-x86_64.dmg`** (disk image), or `llmoptimiser-macos-x86_64.tar.gz` |
   | Linux (Ubuntu 22.04 or newer, Debian) | **`llmoptimiser-linux-amd64.deb`**, on ARM `llmoptimiser-linux-arm64.deb`; or `llmoptimiser-linux-x86_64.tar.gz` / `llmoptimiser-linux-aarch64.tar.gz` |

2. **Windows installer:** open it and follow the steps. It installs for you only,
   needs no administrator rights and adds LLMOptimiser to the Start menu.
   **Mac disk image:** open it and drag LLMOptimiser to Applications.
   **Linux package:** `sudo apt install ./llmoptimiser-linux-amd64.deb`; it adds
   LLMOptimiser to the application list and the `llmoptimiser` command. To update,
   install a newer `.deb` from Releases the same way.
   **Archives:** unpack the whole archive and keep its files together.
3. **Start** LLMOptimiser from the Start menu, or `LLMOptimiser.exe` (Windows ZIP),
   `LLMOptimiser.app` (Mac) or `llmoptimiser` (Linux package; `./llmoptimiser` from the archive). The program is not signed with a paid certificate, so
   the first start needs one extra step:
   * Windows, for the installer or the program: *More info* > *Run anyway*.
   * Mac: `xattr -dr com.apple.quarantine LLMOptimiser.app` in Terminal.
4. In LM Studio, **download a model** and turn on the local server (Developer >
   Start server). LLMOptimiser then shows the model on the **Models** page.
5. Open **Best settings**, choose the model and press **Start**. The program tries
   many settings and keeps the fastest one that still answers well; a search can be
   stopped at any time. The same search runs from the
   [command line](#6-quick-start).
6. To compare what models can do, press **New run** and choose a model and a task.

**Start menu / application list:** the Windows installer adds it; otherwise run
`Add to Start menu.cmd` (Windows ZIP) or `./install.sh` (Linux); on a Mac, move the app to Applications.
**Update:** the window looks for a new version on GitHub once a day. When there is
one, click *Update to ...* at the top; the program updates and starts again. The
daily check can be turned off in *Settings > Shortcuts & about*.
**A virus scanner warns you:** see [Virus scanners](#virus-scanners).
**Remove:** *Windows Settings > Apps > LLMOptimiser*, `sudo apt remove llmoptimiser`
(Linux package), move the app to the Bin (Mac), or delete the program folder. Your results are kept separately in
`%LOCALAPPDATA%\LLMOptimiser` (Windows),
`~/Library/Application Support/LLMOptimiser` (Mac) or
`~/.local/share/llmoptimiser` (Linux); delete that folder too if you do not want
them any more.

The interface is in English, Slovak, Czech, German, Polish, Hungarian, Ukrainian,
Spanish and French; it follows your system and can be changed in *Settings > General*. Your models, prompts and results stay on your
computer. The program contacts the internet for update and component version
checks, to install a component, to look up models on Hugging Face, and in tasks
that need web research.

### Let an AI agent do it

Claude, OpenCode, Codex and other AI programs can set up LLMOptimiser, test your models and
explain the results. Give your agent this:

> Set up LLMOptimiser on this computer. Follow the section "For the agent" in
> https://github.com/DracieVajko/LocalLLM_Optimiser/blob/main/docs/AI_AGENTS.md
> Tell me what you found and ask me before you change the settings of a program.

What it can and cannot do: [`docs/AI_AGENTS.md`](docs/AI_AGENTS.md).

### Virus scanners

New programs without a paid signature are sometimes flagged by mistake. Do not turn
your scanner off. Instead:

* download only from [Releases](https://github.com/DracieVajko/LocalLLM_Optimiser/releases/latest),
* compare the file with its `.sha256` (Windows: `Get-FileHash <file>`),
* report a false alarm to the maker of the scanner; for Microsoft Defender at
  [microsoft.com/wdsi/filesubmission](https://www.microsoft.com/wdsi/filesubmission).

The checksum shows that the download is complete. It is stored next to the package,
so it does not replace a signature.

## What it does

LLMOptimiser measures instead of guessing. It talks to your local
inference server ([LM Studio](https://lmstudio.ai), Unsloth Desktop, Ollama,
llama.cpp), sweeps the settings the server exposes over REST, and keeps the
fastest configuration that still passes a fixed quality suite. It also runs a
model sandbox - reproducible tasks with real acceptance checks (HTML, CAD/STL,
Blender MCP, vision) - so two models can be compared on the same prompt and the
artifacts inspected. The workspace ships as a full native desktop app (pure Rust / egui), an optional
browser Web UI for headless/SSH machines (`API/server`), and a CLI; it bundles
48 CAD / 3D-modeling agent skills.

- 🔍 **Probes what your server actually accepts** - unknown load keys are
  rejected before a model loads, so the capability list is measured, not assumed.
- ⚡ **Finds the fastest configuration that still passes quality gates** -
  context length, flash attention, KV placement, batch sizes, with the evidence
  attached to every result.
- 🧪 **24 sandbox tasks** - web, research, security, writing, vision, CAD and
  Blender; each one has real checks, and a run that was not measured is never
  reported as `0.0`.
- 🧱 **3D work that is validated, not just generated** - Blender MCP sessions
  with tool-call logs, pixel-checked renders, camera-framing checks, and CAD
  STL parts measured for watertightness, topology and actual shaft clearance.
- 📊 **A workspace for everything** - the native desktop app (and the optional Web UI) covers run history, per-model and per-test views,
  artifact previews (including 3D STL previews), and a blind AI compare.
- 🔒 **Local-first** - no data leaves your machine; the only network calls are
  the ones you configure.

The project does **not** promise a speed-up. It reports what it measured on
your hardware, with the evidence attached.

| Frontier model (DeepSeek V4.1 Flash) | Local model (Nemotron E4B) |
|---|---|
| ![](docs/benchmarks/previews/deepseek/company_website.png) | ![](docs/benchmarks/previews/nemotron-e4b/company_website.png) |
| ![](docs/benchmarks/previews/deepseek/minecraft_world.png) | ![](docs/benchmarks/previews/nemotron-e4b/minecraft_world.png) |

Real `company_website` and `minecraft_world` captures from the committed
artifacts - same prompt, same checks. More in
[`docs/benchmarks/previews/`](docs/benchmarks/previews/README.md).

From source (needs Python 3.11+):

```bash
git clone https://github.com/DracieVajko/LocalLLM_Optimiser.git
cd LocalLLM_Optimiser
pip install -e ".[dev]"
llmoptimiser status                        # is LM Studio reachable?
llmoptimiser optimize <model-id>           # search the best configuration
llmoptimiser lab sandbox --task cad_shovel_handle --model <model-id>
llmoptimiser-web                           # http://127.0.0.1:8080
# `lm-optimizer` / `lm-optimizer-web` remain compatible aliases.
```

---

## 1. Introduction

A local model on the same GPU can differ by 2x in tokens per second depending
on context length, flash attention, KV-cache placement and batch sizes. Those
settings are also the ones that decide whether a 27B model fits into 6 GB of
VRAM at all.

This tool automates that search:

* **Probes** what your LM Studio build actually accepts (unknown keys are
  rejected without loading, so probing is safe).
* **Benchmarks** candidate configurations on your machine - load time,
  generation time, time to first token, memory.
* **Validates** quality with a fixed suite, so the fastest configuration that
  breaks the output never wins.
* **Explains** every result: which configuration won, which ones failed, and
  why.
* **Persists** the winner into LM Studio's per-model load defaults (with a
  backup), so the next load uses it.

Everything runs against a local LM Studio instance. No data leaves your
machine.

## Start here

| I want to... | Read |
|---|---|
| install and run the first command | [Prerequisites](#4-prerequisites) · [Installation](#5-installation-from-source) · [Quick start](#6-quick-start) |
| see what the tool can do | [Main capabilities](#2-main-capabilities) · [Sandbox tasks](#13-sandbox) |
| use the browser UI | [Web UI](#14-web-ui) |
| understand a score or a failure | [Reading the numbers](#16-reading-the-numbers) · [`docs/benchmarks/scoring_reference.md`](docs/benchmarks/scoring_reference.md) |
| see real outputs | [`docs/EXAMPLE_RESULTS.md`](docs/EXAMPLE_RESULTS.md) · [`SCOREBOARD.md`](SCOREBOARD.md) · [`docs/benchmarks/previews/`](docs/benchmarks/previews/README.md) |
| work on the code | [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md) · [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · [`CONTRIBUTING.md`](CONTRIBUTING.md) |
| let an AI agent test my models | [`docs/AI_AGENTS.md`](docs/AI_AGENTS.md) |
| fix a problem | [Troubleshooting](#17-troubleshooting) · [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) |

## 2. Main capabilities

| Area | What it does | Measured or estimated? |
|---|---|---|
| Hardware detection | GPU name/VRAM, RAM, swap, CPU threads, per-drive free space; Apple Silicon reports unified memory honestly (no fake VRAM) | **Measured** (via `nvidia-smi` / `psutil` / OS APIs) |
| Load-parameter probe | Sends every candidate key to the server, records which are accepted (400 = rejected, no model loaded) | **Measured** (server response) |
| Speed search | Context length × flash attention × KV placement × batch sizes | **Measured** (server timing) |
| Quality suite | 6 fixed tests (instruction following, structured JSON, coding, arithmetic reasoning, Slovak translation, hallucination resistance) with hard gates | **Measured** (test output) |
| Model fit | Whether a model file fits the free VRAM, based on file size and bits per weight | **Estimated** (labelled as such) |
| Sandbox tasks | 22 built-in tasks across text, web, research, security, Blender and vision, scored by file/keyword/structure checks and pixels for visual output | **Measured** (checks and pixels) |
| AI compare | Blind two-pass LLM judge reviews scores **and** output evidence, validates quotes against hard gates, and reports score/output conflicts | **Judged** over measured results |
| Model bake-off | One model at a time, load time separated from generation time, per-task reports | **Measured** |
| Frontier comparison | Same prompt for a hosted model, imported and scored with the same checks | **Measured** for the artifact, **not** for the provider's own hardware |

## 2a. How this compares to other LLM benchmark tools

The closest project in spirit is
[llm-optimizer](https://github.com/bentoml/llm-optimizer) (BentoML): it also
searches inference configurations, but for a different job.

| | LLMOptimiser | llm-optimizer (BentoML) |
|---|---|---|
| Target runtime | Consumer/local servers: LM Studio, Unsloth Desktop, Ollama, llama.cpp | Datacenter serving frameworks: vLLM, SGLang |
| What is searched | Load configuration (context, flash attention, KV placement, batches) with quality gates | Server/client parameters (parallelism, batching, concurrency) |
| Quality | Fixed quality suite plus artifact checks - the fastest broken config never wins | Performance metrics only (TTFT, ITL, throughput) |
| Model capability | 22 sandbox tasks with real artifacts (HTML, STL, `.blend`, images), pixel and geometry checks | None |
| Hardware | Measured on your machine; fit is estimated from file size | Estimated from GPU TFLOPS tables, or measured |
| Multi-GPU | Out of scope | Tensor/data parallel sweeps |
| Output | SQLite history, Markdown reports, Web UI with artifact previews | JSON results + interactive Pareto dashboard |

Their strengths that this project does not have: theoretical estimation
without running a benchmark, SLO constraints (`ttft:p95<500ms`), multi-GPU
parallelism sweeps and a polished Pareto dashboard. Our strengths that they do
not have: local-runtime focus, quality validation, and a sandbox that actually
looks at what the model produced (a rendered page, a CAD solid, a Blender
scene) instead of only at how fast it produced it.

## 3. Supported systems

Only combinations that are actually exercised are listed. "CI" means the full
test suite runs there; it does **not** mean a live LM Studio session was
verified there.

| System | Status | Notes |
|---|---|---|
| Windows 10/11 + NVIDIA (CUDA) | **Verified live** | Live runs exist; no machine-specific numbers are part of the repository |
| Windows + CPU only | Coded and unit-tested | No physical CPU-only run was recorded |
| Linux x64 / ARM64 | Tests in CI (x64); the package is started on a build server without Python | No live LM Studio run recorded here |
| macOS Apple Silicon / Intel | Tests in CI (Intel); the packaged engine is started on both | No live LM Studio run and no check of the window on a real Mac recorded here |
| AMD GPU | **Not verified** | No ROCm/Vulkan run was recorded; treat every number as unverified |
| LM Studio (Developer server) | **Verified live** | The only fully supported inference backend |
| Ollama | **Beta** | Client implemented against the documented API, mock-tested only - see [§8](#8-ollama-support-and-its-actual-status) |
| llama.cpp | **Reachable, unverified** | `lm-optimizer --backend llama-cpp` now returns a client (phase 2 was a hard error before); the client and the config translator exist, but no live `llama-server` was exercised by this repository, so treat every result as unverified |
| Unsloth Desktop | **Supported** | Inference through the authenticated API at `http://127.0.0.1:8888`; `unsloth-managed` additionally starts its own headless `unsloth run` server per load configuration (records the exact launch command). Unsloth owns loading, so the served context is reported and a requested config stays `UNKNOWN` - see [§8a](#8a-unsloth-desktop) |

Hardware compatibility is described generically; the repository does not keep
machine-specific records.

## 4. Prerequisites

* **Python 3.11+** - only for running from source; the packages contain everything.
* **LM Studio** with the Developer server enabled (default port `1234`).
* A downloaded model in LM Studio (GGUF).
* **Unsloth Desktop** (optional alternative backend): create a key in
  Settings → API and set `UNSLOTH_API_KEY` (or paste it into the Web UI
  settings). See [8a](#8a-unsloth-desktop-inference-only).
* **Node.js** - optional, only needed to validate JavaScript in sandbox output.
* **Blender 5.2+** - optional, needed for the `blender_city` sandbox task and for
  rendering 3D scenes.
* **uv** - optional, runs the CAD tasks and installs MCP for Blender. Both are one
  click in *Settings > Components*.
* **Autodesk Fusion** - optional, needed for the `fusion_...` tasks.
* **Blender MCP (MCP-Link)** - optional, for live Blender control from the LLM.
  See `docs/BLENDER_MCP.md` and run `python -m lm_optimizer blender-mcp`.
* A Chromium-based browser (Chrome or Edge) - optional, needed for pixel-level
  checks of rendered HTML.

Everything else (SQLite, the web UI, the reports) ships with the repository.

## 5. Installation from source

```bash
git clone https://github.com/DracieVajko/LocalLLM_Optimiser.git
cd LocalLLM_Optimiser

python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

pip install -e ".[dev]"
```

The install creates the primary console commands `llmoptimiser` (CLI) and
`llmoptimiser-web` (browser UI), plus the backwards-compatible aliases
`lm-optimizer` and `lm-optimizer-web`. Everything also runs without installed
scripts as `python -m lm_optimizer` and `python -m lm_optimizer.web_main`.

You can also use the exact lockfile with `uv`:

```bash
uv sync --extra dev
uv run llmoptimiser status
```

Optional launchers for Windows (`.bat`) and Linux/macOS (`.sh`) are in the
repository root (`start.bat`, `start.sh`). The desktop window is
built from [`desktop/`](desktop/); ready-made packages are in Releases.

### Add LLMOptimiser to the OS launcher and search

Register the app once per user so typing **LLMOptimiser** in the operating
system's search/launcher opens the native desktop app directly (build
`desktop/` first; there is no browser/WebView fallback):

```bash
llmoptimiser install-app
# or without installed scripts:
python -m lm_optimizer install-app
```

* **Windows** — creates a Start Menu shortcut (`LLMOptimiser.lnk`), so Windows
  Search / Start finds it by name; add `--desktop-shortcut` for a Desktop
  shortcut as well. A hidden launcher puts the project virtualenv Python on
  `PATH` before starting `llm-optimiser-desktop.exe` (the full native egui UI;
  no WebView, no browser).
* **macOS** — creates `~/Applications/LLMOptimiser.app`, indexed by Spotlight
  and visible in Launchpad.
* **Linux** — creates
  `~/.local/share/applications/llmoptimiser.desktop` plus an icon under
  `~/.local/share/icons/hicolor/scalable/apps/llmoptimiser.svg`, so it appears
  in the application launcher/menu search.

Use `--dry-run` to see what would be written. Remove the entries (without
touching model files or history) with:

```bash
llmoptimiser uninstall-app
```

Verify the installation:

```bash
llmoptimiser --version
llmoptimiser status --quick
llmoptimiser skills list            # 48 bundled CAD / 3D modeling skills
```

## 6. Quick start

```bash
# 1. Is LM Studio reachable, and what does this build accept?
lm-optimizer status

# 2. Which models are downloaded, and how big are they?
lm-optimizer models

# 3. What fits into my VRAM?
lm-optimizer recommend --vram 6

# 4. Benchmark one model across candidate configurations.
lm-optimizer benchmark qwen3.8-9b-distill --context 8192 --style balanced

# 5. Search for the best configuration (speed first, then quality validation).
lm-optimizer optimize qwen3.8-9b-distill --profile balanced

# 6. Run the sandbox suite and compare two models on the same task.
lm-optimizer lab sandbox --task company_website --model qwen3.8-9b-distill
lm-optimizer lab bakeoff --models all --tasks email_write,company_website
```

The web UI is the same functionality with a browser front end:

```bash
python -m lm_optimizer.web_main      # http://127.0.0.1:8080
```

## 7. Connecting LM Studio

1. Start LM Studio and enable the **Developer server** (Developer tab →
   "Start Server"). It listens on `http://127.0.0.1:1234` by default.
2. Check the connection:

   ```bash
   lm-optimizer status
   ```

3. Point the tool at a different server or port if needed:

   ```bash
   lm-optimizer status --base-url http://127.0.0.1:1235
   # or permanently, in .env:
   # LM_STUDIO_BASE_URL=http://127.0.0.1:1235
   ```

Two LM Studio settings **cannot** be changed over REST and must be set in the
GUI:

* **KV-cache quantization** (K/V cache type) - the tool reads the current
  value out of LM Studio's per-model defaults file and records it with every
  run, so a Q4 run and a Q8 run never get mixed up.
* **CPU thread pool size** - recorded the same way.

**Keep "Keep Model in Memory" OFF** while a run is in progress. With it on,
LM Studio does not release the model, the next run cannot get the slot, and
the tool stops fail-closed instead of measuring against a polluted machine.

The tool refuses to score a *remote* LM Studio instance, because the numbers
would describe someone else's hardware.

## 8. Ollama support and its actual status

Ollama is a **beta** backend, not a finished feature:

* The client (`lm_optimizer/backends/ollama/`) implements discovery
  (`/api/tags`), details (`/api/show`), generation (`/api/generate`),
  metrics and the unload protocol.
* It is covered by mocked-HTTPX tests. **No live Ollama server was exercised
  by this repository's test suite.**
* The CLI exposes it explicitly:

  ```bash
  lm-optimizer --backend ollama models
  lm-optimizer ollama-probe --model <tag>
  lm-optimizer ollama-export --model <tag> --param num_ctx=4096 -o best.modelfile.md
  lm-optimizer ollama-apply --file best.modelfile.md --as <tag>:opt --yes
  ```

* The live checklist for a first real run is in
  [`docs/OLLAMA_LIVE_CHECK.md`](docs/OLLAMA_LIVE_CHECK.md).

llama.cpp is **not** usable yet: `lm_optimizer/backends/llamacpp/` contains a
`llama-server` process manager, but no command reaches it. Treat it as
unfinished work, not as a supported backend.

## 8a. Unsloth Desktop

Unsloth Desktop is supported as an inference provider for the benchmark,
sandbox, quality and compare workflows. It serves an authenticated,
OpenAI-compatible `llama-server` API at `http://127.0.0.1:8888`
(`/v1/models`, `/v1/props`, `/v1/chat/completions`).

* Create an API key in **Unsloth → Settings → API** and provide it as the
  `UNSLOTH_API_KEY` environment variable or in the Web UI settings (the stored
  key is masked; the settings API never returns it in clear text).
* **Unsloth owns model loading.** Load the model in the Unsloth app first. The
  tool never applies a load config and never unloads your model.
* Because the load config cannot be applied, benchmark and sandbox reports
  show the context Unsloth actually reports and mark the configuration
  verification as `UNKNOWN` - never `MATCH`.
* **Real TTFT and decode speed:** Unsloth's OpenAI endpoint returns no
  `timings`, so the client streams the reply and times the first delta and the
  decode window itself. TTFT is therefore measured, not guessed. Prompt
  tok/s is derived from the total time minus generation and is labelled
  estimated; token counts come from the server `usage` when present.
* **Explicit request policy:** every request sends `enable_tools: false`, and
  an explicit reasoning mode is forwarded as the template's
  `enable_thinking` switch - a server default can neither enable tools nor
  force reasoning into a benchmark prompt.
* **Managed mode (`unsloth-managed`)** starts a private headless
  `unsloth run --api-only --disable-tools` server per load configuration on a
  free port, records the exact launch command in the run manifest, and stops
  the process tree afterwards. That is what makes a real context ladder
  possible against Unsloth.
* **Load-config optimize through the app** is still refused: the `optimize`
  command exits with code 2 and points at `benchmark` / `sandbox` (or the
  managed backend) instead.

```bash
lm-optimizer --backend unsloth models
lm-optimizer --backend unsloth benchmark <loaded-model> --context 4096 --repetitions 1
lm-optimizer --backend unsloth-managed lab sandbox --task cad_shovel_handle --model <hf-id>
```

The backend can also be selected with `BACKEND=unsloth` or
`provider_override=unsloth` in the Web UI settings. The endpoint can be
changed with `UNSLOTH_BASE_URL` or the `unsloth_url` setting. Details and the
live verification: [`docs/UNSLOTH_DESKTOP.md`](docs/UNSLOTH_DESKTOP.md).

## 9. Hardware detection

`lm-optimizer status` and the `lab recommend` workflow report:

* GPU name, count and VRAM - via `nvidia-smi` where available, with graceful
  degradation when it is not.
* System RAM, swap usage and per-drive free space.
* Apple Silicon: unified memory is reported as such; there is no separate
  VRAM number to pretend.
* A model-fit table based on **file size and bits per weight** - not on the
  parameter count. A 27B model at Q1_0 fits a 6 GB card; the same model at Q4
  does not.

When `nvidia-smi` is missing, the tool says so instead of guessing.

## 10. Running benchmarks

The benchmark suite is the **sandbox**: small tasks with acceptance checks.

Core set (used for model comparisons):

| Task | What it proves |
|---|---|
| `email_write` | Instruction following - reasoning leakage shows up immediately |
| `company_website` | Visual HTML: layout, responsiveness, a real render |
| `minecraft_world` | 3D: a scene is actually drawn (pixel check, not page text) |
| `blender_city` | A dense city driven through Blender MCP (or the Blender CLI), validated and pixel-checked |
| `cad_shovel_handle` | A precise CAD part: STL topology plus a measured 50 mm shaft socket |
| `deep_research_report` | Long-form synthesis with citations |

Extended tasks (`calendar_event`, `web_fetch_brief`, `web_search`,
`deep_research_online`, `deep_research_agent`, `research_synthesis`,
`cad_mounting_plate`, `blender_product`, vision tasks, ...) are available for
targeted questions; see
[`docs/BENCHMARK_TESTS_DETAIL.md`](docs/BENCHMARK_TESTS_DETAIL.md).

```bash
# one model, one task, with the repair loop
lm-optimizer lab sandbox --task blender_city --model prism-ml/bonsai-27b

# a matrix, one model at a time
lm-optimizer lab bakeoff --models qwen3.8-9b-distill,prism-ml/bonsai-27b \
    --tasks email_write,company_website,blender_city --context 4096
```

Results land in `results/bakeoff/runs.jsonl` (git-ignored) with load time,
generation time, tokens, tokens per second and the sandbox score per task.
Single-task runs in `results/sandbox_runs.jsonl` also record decode/prefill
speed, generation time, time to first token, prompt/completion token counts and
the size of the separate thinking channel.

**Vision tasks follow the model capability.** A model whose LM Studio metadata
reports `capabilities.vision: false` never shows vision tasks or their failed
rows in the workspace. The history file keeps the rows; only the model view is
filtered, so no evidence is silently deleted.

**Two rules keep the numbers honest:**

* **One model at a time.** The model gate (`MODEL_GATE_MAX_LOADED_MODELS`,
  default 1) makes sure only the model under test is loaded.
* **A run that was not measured is not a zero.** If generation failed or
  returned nothing, the row is `not_measured` - never `0.0`.
* **Configurable output cap.** Each task has its own budget for thinking plus
  answer. `--max-output-tokens` on `lab sandbox` / `sandbox-all` /
  `sandbox-matrix`, the `sandbox_max_output_tokens` setting (Web UI) and the
  API field raise it (0 = task default, max 65536). When a reasoning model
  spends the whole budget thinking, the client hands its reasoning back as an
  assistant turn and asks for the final answer, so the cap ends the thinking
  instead of cancelling the whole generation.

The same model, task, prompt and settings is the same test: re-running it
replaces the previous row instead of piling up duplicates. Two runs only count
as different tests when the prompt or the settings (including KV-cache
quantization) differ.

## 11. Model comparison

The same prompt can be given to a local model and to a hosted one, and both
results are scored with the same checks:

```bash
# export the prompts for a hosted assistant
python tools/export_prompts.py --desktop

# import an answer and score it with the local checks
python tools/compare_models.py --provider chatgpt --task minecraft_world --clipboard

# score the newest local bake-off runs as well
python tools/compare_models.py --tasks all --include-bakeoff
```

Outputs land in `results/compare/` (`comparison.md`, `comparison.csv`,
`gallery.html`, `visuals/`). HTML pages are captured with headless Chrome
(SwiftShader), so a Three.js scene renders without a GPU.

Only the frontier artifacts under `benchmarks/compare/` are committed. Local
runs and scores stay in `results/`, which is git-ignored.

## 12. Optimisation recommendations

```bash
lm-optimizer recommend --vram 6          # what fits, and which config to try
lm-optimizer lab recommend               # model recommendations from local data
lm-optimizer fit qwen3.8-9b-distill      # max-context ladder per KV-cache path
lm-optimizer ctx qwen3.8-9b-distill      # context sweep with quality validation
```

`lab recommend` prefers measurements from this machine over community priors.
Fit is decided by file size and bits per weight, and MoE models are estimated
from their *active* parameters.

The full search strategy (prepare → speed → frontier → quality → recovery →
final validation → optional context phase) is documented in
[`docs/OPTIMIZATION_METHOD.md`](docs/OPTIMIZATION_METHOD.md).

## 13. Sandbox

A sandbox task gives a model a prompt, an isolated working directory and a
set of acceptance checks. On failure the model gets a generic hint (never the
check name, expected value or solution) and its own file, and may try again.
`--retakes` says how often: `none` is one take, `improve` (the default) goes on
while the score rises, a number allows that many.

Before every hand-in the model looks at its own work: the file, what the browser
reported and, if it can see, a picture of the page. It may correct it up to three
times. That is not a retake, and it is told nothing about the scoring.

Vision tasks do not get a repair attempt: a perception question has no honest
repair path.

The sandbox command runner is crash/hang isolation, **not a security
sandbox**: model code runs in a subprocess with a timeout, minimal environment
and temp cwd, but with the user's rights. Do not run untrusted models on a
machine you would not let them modify.

```bash
lm-optimizer lab sandbox --task company_website --model <model-id>
lm-optimizer lab sandbox-all --model <model-id> --tasks email_write,company_website
```

What the checks look at:

* **Files** - required artifacts exist.
* **Structure** - HTML parses, has a title, a viewport, a single `h1`, a media
  query, no external scripts or styles, labelled inputs, `alt` attributes.
* **JavaScript** - parsed with `node --check`. Module sources are parsed as
  modules, because some Node versions silently accept a broken `.js` file
  that contains module syntax. If Node is not installed, the JavaScript is
  reported as **not validated** - never as valid.
* **Pixels** - rendered pages are screenshotted and measured (blank/flat
  detection), so a black canvas cannot score as a finished page.
* **Blender** - the `.blend` is validated independently of the model's own
  report: mesh/material/collection counts, camera framing (`world_to_camera_view`
  over the mesh bounds), and a deterministic harness render whose pixels are
  measured (blank, flat or almost-all-background frames fail). Blender runs
  through MCP only; there is no Python-script backend.

Without a running Blender MCP bridge, a Blender task reports
`BACKEND_UNAVAILABLE` - it never silently falls back to Python.

The task definitions live in
[`lm_optimizer/services/sandbox_lab.py`](lm_optimizer/services/sandbox_lab.py);
the checks and their semantics are described in
[`docs/benchmarks/scoring_reference.md`](docs/benchmarks/scoring_reference.md).

### Built-in tasks (31)

| Group | Tasks |
|---|---|
| Writing / text | `email_write`, `calendar_event`, `chaos_notes`, `language_puzzle` |
| Web | `company_website`, `minecraft_world` |
| Research | `research_synthesis` |
| Security | `security_code_review`, `security_web_bugs`, `security_memory_bugs`, `security_log_attack`, `security_hidden_orders` |
| Thinking | `thinking_network_rules`, `thinking_code_trace`, `thinking_logic_shifts` |
| CAD | `cad_mounting_plate`, `cad_shovel_handle`, `cad_text_plate` |
| Autodesk Fusion | `fusion_mounting_plate`, `fusion_shovel_handle` (experimental) |
| Blender | `blender_city`, `blender_product` |
| Vision | `vision_describe`, `vision_counting_coins`, `vision_data_budget_chart`, `vision_logic_penrose_triangle`, `vision_ocr_prescription`, `vision_objects_living_room`, `vision_dense_market_street`, `vision_dense_city_traffic`, `vision_ui_confluence_page` |

List the exact set on your install with `GET /api/lab/sandbox-tasks`; the
Web UI Sandbox page and the run dialog read the same endpoint.

### AI compare

The **Compare → AI model compare** view gives a judge model the deterministic
scores *and* the actual output excerpts for two whole models. It runs two
passes: per-task verdicts with verbatim evidence, then an overall synthesis.
Hard gates (critical failure or no viewable output) override the judge, and
score/output/judge disagreements are shown explicitly. The judge cannot be one
of the two candidates.

The page needs a local judge model that is not a candidate. The older
copy-paste workflow for an external AI is still documented in
[`docs/AI_COMPARE_PROMPT.md`](docs/AI_COMPARE_PROMPT.md).

## 13a. 3D and CAD

What does the 3D modeling? **Blender** - this project does not ship a 3D engine
of its own. The sandbox drives a live Blender session over MCP; the CAD tasks
are validated from the STL geometry itself.

### Blender backend (`blender_city`, `blender_product`)

Blender has exactly one backend: **MCP**. The model issues JSON tool calls
(`get_scene_info`, `execute_code`, `finish`) into a live Blender session through
the Blender MCP add-on; the harness saves `scene.blend` and renders
`preview.png` through the same connection. The model never writes a
`build_scene.py` file, and nothing is executed headless.

If the bridge is unavailable the run is reported as `BACKEND_UNAVAILABLE`; it
is never silently re-run as Python.

Every MCP session is logged (`mcp_calls.jsonl`: tool, arguments size, response
size, error, duration, harness flag), starts from an empty scene, and gets the
real scene counts after every code block. `finish` is refused while the scene
has no mesh, camera or light. The final `.blend` is validated independently:
mesh/material/collection counts, camera framing, and a deterministic rendered
preview checked for real content.

### CAD tasks (`cad_mounting_plate`, `cad_shovel_handle`)

By default the model writes `model.py` (build123d, PEP 723 header). The harness
runs it in its own process with [uv](https://docs.astral.sh/uv/) and build123d (or
a build123d that is already installed) and exports the finished `part` to
`part.stl`. The first run downloads build123d, which takes a few minutes; this
happens before the model is asked and is not part of its time. If the model defines `part` without calling
`export_stl`, the harness still exports it. `--cad-engine sculta` selects the
optional [Sculta-Pipe](https://github.com/wrong-nebula/sculta) script engine
when its binary is installed (`sculta eval --strict --out part.stl part.sculta`).
The result is measured with the standard library, never from the model's claims:

* watertightness, connected components, winding, volume, bounding box, genus,
  and a 100-point quality breakdown,
* for parts that take a shaft, the radial bore clearance at several depths
  (ray casting from the axis: the 50 mm shovel shaft must fit 100 mm deep, and
  a solid block fails),
* the part must start at Z=0, not float above it, and a socket without a grip
  above it is not a handle.

A missing CAD runtime or sculta binary is reported as `BACKEND_UNAVAILABLE`
(`not_measured`), never as a model quality `0.0`. Blender and CAD tools are also
available over the local API: `/api/blender/status|scene|execute|screenshot|import|export`
and `/api/3d/formats` (ported from LensWright's bridge; Blender import/export
handles the Blender 3.x/4.x/5.x operator differences).

Binary STLs are read byte-exactly. An STL artifact opens in the Web UI as an
isometric 3D SVG preview with its measured stats, not as raw text.

### Autodesk Fusion tasks (`fusion_mounting_plate`, `fusion_shovel_handle`)

The same two parts, built by the model in a running Fusion through the
[MCP server that Autodesk ships with it](https://www.autodesk.com/products/fusion-360/blog/introducing-the-fusion-mcp-opening-fusion-to-ai-powered-workflows/).
The exported STL is measured by the same checks. They are separate tasks, so a
result from Fusion is never mixed with a result from build123d.

1. In Fusion open *Preferences > General > API* and turn on *Fusion MCP Server*.
2. Open a design. The model works in it, so use an empty one.
3. *Settings > Components > Connections* shows *Connected*. Start the test.

These tasks are marked experimental: they were tested against a stand-in for the
Fusion server, not yet with a real Fusion session.

**Security:** the Fusion server has no password. While it is on, any program on
your computer can use it. LLMOptimiser connects only to addresses on this computer.

**Shapr3D and other programs:** a program is one entry in
`lm_optimizer/services/cad_apps.py`; its connection and its tests follow from it.
Shapr3D is prepared there and shown as planned, because its makers have not released
a server yet. When they do, the address can be set with `LM_CAD_SHAPR3D_URL`.

### Optional external engines

* [Sculta](https://github.com/wrong-nebula/sculta) - a pure-Rust headless 3D
  engine with a CLI and MCP server; not bundled here, but it fits as another
  execution backend for the CAD/Blender tasks.

### Ladder results (Blender context)

| Model | Max context | Speed | Notes |
|-------|-------------|-------|-------|
| google/gemma-4-12b-qat | 262144 | 3.6–6.0 tok/s | full ladder PASS |
| google/gemma-4-26b-a4b-qat | 177152 | 2.1–7.4 tok/s | 262144 FAIL (server crash) |
| mirothinker-30b | 262144 | 10.5–14.4 tok/s | full ladder PASS |
| nvidia-nemotron-3.5-bolt-e4b | n/a | n/a | engine crash (llama-server) |
| openai-gpt-oss-20b | n/a | n/a | LM Studio guardrail (~14 GB) |
| nvidia-nemotron-3.5-bolt-74b-a9b | n/a | n/a | engine crash / OOM |

## 14. Web UI

```bash
llmoptimiser-web                     # after installation
python -m lm_optimizer.web_main      # equivalent, no install needed
# http://127.0.0.1:8080
```

Pages: **Overview** (system snapshot, live status, model groups), **Runs**
(filter/search, bulk actions, compare, export), **Sandbox** (by model or by
test, artifacts, AI compare), **Models** and **Model detail** (per-model runs,
analytics, best config), **Summaries**, **Compare** (run-vs-run or AI model
compare), **Ladder** (context-ladder evidence), **Image endpoint**, **Artifacts**,
**CLI & scripts**, **MTP models**, **Schedule**, **System info**, and **Settings**
(General, Endpoints, Benchmark defaults, Safety & advanced, Shortcuts & about).
A command palette (`Ctrl+K`) searches runs and pages; light/dark themes and a
390 px mobile layout are supported. Everything the API exposes is under a single
`/api` prefix; a websocket streams progress. If LM Studio is down, the read-only
pages still render and show an error banner.

![Workspace overview](docs/media/screenshots/overview-light.png)

| Sandbox | Compare |
|---|---|
| ![Sandbox](docs/media/screenshots/sandbox-light.png) | ![Compare](docs/media/screenshots/compare-light.png) |
| **Model detail** | **Settings** |
| ![Model detail](docs/media/screenshots/model-detail-light.png) | ![Settings](docs/media/screenshots/settings-light.png) |
| **Dark theme** | **Mobile** |
| ![Dark overview](docs/media/screenshots/overview-dark.png) | ![Mobile](docs/media/screenshots/overview-mobile.png) |

Every screen, output format and the animated tour are documented in
[`docs/UI_SHOWCASE.md`](docs/UI_SHOWCASE.md).

The desktop app is [`desktop/`](desktop/): a full **pure-Rust / egui** front-end
(`llm-optimiser-desktop.exe`) with its own native UI — Overview, Best settings, Runs, Sandbox,
Models, Summaries, Compare, Ladder, Image endpoint, Artifacts, CLI & scripts,
MTP models, Schedule, System info and Settings. It starts the local API server
when needed; there is **no WebView, no embedded browser and no button that sends
you to a browser UI**. Both the native window and the optional Web UI read the
same design tokens (ink sidebar, warm paper canvas, lime signal accent, cards,
pills, charts), the same Lucide-style vector icons, type scale and motion
timings, so they look identical in light and dark themes. The native app adds
system-font typography (Segoe UI / Georgia / Consolas on Windows, with
cross-platform fallbacks), an **interface scale** selector in the topbar and
Settings → General (90–200 %, `Ctrl +` / `Ctrl −` / `Ctrl 0`, persisted in
`ui_state.json`) and animated transitions. **Per-endpoint probe toggles**
(LM Studio / Unsloth / Ollama / llama.cpp) live in the sidebar footer and
Settings → Endpoints (and mirror in the Web UI sidebar); switching is
optimistic and runs in a background worker, so slow probes never freeze the
window. The Web UI in a browser remains an optional surface for headless or
SSH-only systems; the CLI stays a separate, optional interface.

**Security model:** the UI has no user accounts and is meant for loopback use.
It binds `127.0.0.1` by default. Binding to another interface requires both
`LM_OPTIMIZER_ALLOW_REMOTE=1` and `LM_OPTIMIZER_API_TOKEN`; mutating
requests from non-loopback clients must then send `X-API-Token`. Put an
authenticating reverse proxy in front of it for anything wider. See
[`SECURITY_AUDIT_REPORT.md`](SECURITY_AUDIT_REPORT.md).

## 15. History and configuration

* **Runs** are stored in SQLite (`data/optimizer.db`), resumable through
  checkpoints. Pause and resume keep the same run id.
* **Reports** are written as Markdown per model (`results/<model>-best.md`).
* **The winner can be persisted into LM Studio**: `lm-optimizer lab
  save-default <run-id>` merges the validated configuration into LM Studio's
  per-model defaults file, after backing the previous file up. Unknown keys
  (CPU threads, KV-cache quantization, mmap) and prediction presets are
  preserved, and a malformed file is never overwritten.
* **Configuration** comes from environment variables or `.env`. The full
  reference - every setting, its default and what it influences - is in
  [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md).

## 16. Reading the numbers

Four words in a report mean something narrower than they look:

| Term | Means | Does **not** mean |
| --- | --- | --- |
| `measured` | The attempt produced an artifact that was scored | Every metric was directly timed; TTFT and prompt tok/s carry a `*_source` of `measured` or `estimated` |
| `not_measured` | The run could not be executed (HTTP 500, empty completion, missing Blender) | The model is bad at the task; it was never scored |
| `PARTIAL_MATCH` | Some winner settings were written but the echo did not confirm every field | The configuration is fully applied and verified |
| Quality score | Passed deterministic heuristic checks (structure, JSON, keywords, hidden behavioural tests for coding) | The probability the answer is correct in general |

* `quality` compares runs of the **same** model and profile. Do not compare it
  between models or across optimizer versions.
* `not_applicable` (vision without an `mmproj` projector) and `experimental`
  (vision tasks) are excluded from the primary mean.
* Runs created before metric capture show `—` for speed/time fields; the value
  was never stored, so it is not invented. New runs record the metrics above.
* A higher recomputed final score than the selected winner is printed as a
  `NOTE:` in the report; the winner is still the median of its validation.

## 17. Troubleshooting

Short answers for the most common problems; the long version is in
[`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md).

| Symptom | Cause | Fix |
|---|---|---|
| `status` cannot connect | Developer server off | Start it in LM Studio (Developer tab) |
| Every run waits ~1 h and fails | A model is still loaded (Keep Model in Memory on) | Turn it off; `lm-optimizer host-watch` shows what is loaded |
| `blender_city` fails with "blender executable not found" | Blender is not installed | Install Blender, or set `BLENDER_PATH` |
| JavaScript is reported as "not validated" | Node.js is missing | Install Node.js, or accept that the check cannot run |
| A score is `0.0` right after a failure | The run was not measured | Check the run status (`not_measured` is not a quality score) |
| Reports do not appear | The run is in a different working directory | Results are written relative to the current directory |

## 18. Development and testing

```bash
pip install -e ".[dev]"

python -m pytest -q                    # the whole suite (mock-based)
python -m pytest -q -m unit            # fast unit suite
python -m pytest -q -m integration     # integration/tooling suite
python -m ruff check lm_optimizer tests --select F821   # undefined names
python -m mypy lm_optimizer             # type check
```

The suite runs on Windows, Ubuntu and macOS in CI (`.github/workflows/ci.yml`)
and needs Node.js for the JavaScript validation tests. The exact test count
moves with the code - the CI log is the source of truth, not this README.

The version lives in exactly one place: `lm_optimizer/__init__.py`. The
package metadata, the FastAPI app and the run records all read it from there.

Layout of the repository: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).
Contribution guide: [`docs/CONTRIBUTING.md`](docs/CONTRIBUTING.md).
Development setup in detail: [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md).

## Sponsoring

Sponsoring keeps this project alive and honest - it pays for the hardware
matrix (different GPUs, small-VRAM cards, Apple Silicon), the benchmark
infrastructure, and the time that goes into new model support and bug fixes.

```bash
# one-time
gh sponsor create @DracieVajko
# monthly
gh sponsor create --interval monthly @DracieVajko
```

Whatever you choose: bug reports, a failing CI run on a platform I do not own,
or a pull request with a regression test are worth just as much as money.

## License

MIT - see [`LICENSE`](LICENSE).

## Documentation

| Document | What it covers |
|---|---|
| [`docs/UI_SHOWCASE.md`](docs/UI_SHOWCASE.md) | Every UI surface, screenshots and output formats |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | Layers, module map, data flow |
| [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) | Every setting, its default and its effect |
| [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) | Symptoms, causes, fixes |
| [`docs/CONTRIBUTING.md`](docs/CONTRIBUTING.md) | How to contribute a change |
| [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md) | Development setup and checks |
| [`docs/OPTIMIZATION_METHOD.md`](docs/OPTIMIZATION_METHOD.md) | The search strategy in detail |
| [`docs/metrics_semantics.md`](docs/metrics_semantics.md) | What every metric means |
| [`docs/EXAMPLE_RESULTS.md`](docs/EXAMPLE_RESULTS.md) | Real historical and current output examples |
| [`SCOREBOARD.md`](SCOREBOARD.md) | Model scoreboard and pixel-verdict results |
| [`docs/benchmarks/previews/`](docs/benchmarks/previews/README.md) | Reference screenshots: frontier vs local |
| [`docs/benchmarks/README.md`](docs/benchmarks/README.md) | The published benchmark task and acceptance checks |
| [`docs/benchmarks/scoring_reference.md`](docs/benchmarks/scoring_reference.md) | Every sandbox check, weight and critical gate |
| [`docs/AI_COMPARE_PROMPT.md`](docs/AI_COMPARE_PROMPT.md) | Copy-paste prompt for an external AI comparison |
| [`docs/README.md`](docs/README.md) | Full documentation index |

## Showcase

[![LLMOptimiser UI showcase](docs/media/showcase.gif)](docs/media/video/llmoptimiser-showcase.mp4)

A 21-second tour through the workspace (Overview → Runs → Sandbox → Models →
Model detail → Compare → Settings → dark mode). The GIF is embedded above and
plays on GitHub; the higher-quality MP4 is in
[`docs/media/video/llmoptimiser-showcase.mp4`](docs/media/video/llmoptimiser-showcase.mp4).

| Overview | Model detail |
|---|---|
| ![Overview](docs/media/screenshots/overview-light.png) | ![Model detail](docs/media/screenshots/model-detail-light.png) |
| **Sandbox** | **Compare** |
| ![Sandbox](docs/media/screenshots/sandbox-light.png) | ![Compare](docs/media/screenshots/compare-light.png) |
| **Settings** | **Dark theme** |
| ![Settings](docs/media/screenshots/settings-light.png) | ![Dark theme](docs/media/screenshots/overview-dark.png) |

All pictures show the real interface with invented data (desktop 1440×900 and
mobile 390×844). The complete surface-by-surface documentation — Web UI, desktop
shell, CLI/API, artifacts and outputs — is in
[`docs/UI_SHOWCASE.md`](docs/UI_SHOWCASE.md).
