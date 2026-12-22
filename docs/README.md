# Docs map

| Path | What it is |
|---|---|
| `UI_SHOWCASE.md` | Every UI surface (Web UI, desktop shell, CLI/API), screenshots, animated tour and output formats. |
| `ARCHITECTURE.md` | Layers, module map and data flow of the whole system. |
| `CONFIGURATION.md` | Every environment variable, its default and what it influences. |
| `TROUBLESHOOTING.md` | Symptoms, real causes and the fixes that worked. |
| `CONTRIBUTING.md` | How to contribute a change (and what the bar is). |
| `DEVELOPMENT.md` | Development setup, checks, repository layout. |
| `OPTIMIZATION_METHOD.md` | The full search strategy: phases, gates, failure taxonomy. |
| `OPTIMIZATION_STRATEGY.md` | Why the strategy is shaped that way. |
| `PARAMETERS.md` | The load/inference parameter reference. |
| `LM_STUDIO_DEFAULTS.md` | Per-model load-defaults file: layout, verified echo test, field mapping and safety rules for persisting a winner. |
| `UNSLOTH_DESKTOP.md` | Unsloth Desktop integration: connection, endpoints, request rules, live verification and limits. |
| `UNSLOTH_STUDIO.md` | Unsloth Studio control surface: CLI, OpenAI API, settings in the app DB, recommended values and how to run the same llama.cpp outside the app. |
| `RASPBERRY_PI_ENGINES.md` | Raspberry Pi 5 engine inventory and measured results (openset-llm, llama.cpp, LiteRT-LM, mote). |
| `ENGINES.md` | Every inference engine the optimiser can test, its default endpoint, and how to change anything it accepts. |
| `BENCHMARK_SUITE_2.md` | The extension plan: benchmark contract, CAD/Blender/Minecraft/Web/Writing/Cyber/Visio designs, sources and roadmap. |
| `SCORING_ENGINE.md` | Scoring audit and architecture: result states, evidence contract, hard gates, reliability, migration. |
| `OPTIMIZATION_DEVICES.md` | Measured hot spots (STL, PNG, history) and where a Rust rewrite would actually help; device RAM/CPU guidance. |
| `metrics_semantics.md` | What every metric means, how medians vs means are computed, and which values are estimates. |
| `MEASUREMENT_CONTAMINATION.md` | How a polluted machine invalidates a measurement. |
| `EXAMPLE_RESULTS.md` | Real output examples, including the current verification snapshot and a historical reference run. |
| `AI_COMPARE_PROMPT.md` | Copy-paste prompt for an external AI model comparison. The built-in UI version is documented in the README. |
| `benchmarks/` | The published benchmark: prompts, acceptance checks, frontier artifacts and the failure analysis. |
| `benchmarks/previews/` | Two real screenshots (frontier vs local) so the visual difference is visible without running anything. |
| `screenshots/` | Historical UI screenshots from 2026-10-01; the current reference UI is documented in the README. |
| `audits/`, `reviews/`, `archive/` | Historical audit trails. Useful for provenance, not for current setup. |
| `specs/LM_STUDIO_OPTIMISER_MASTER_SPEC_SK.md` | **Master product + implementation specification** (the "Delete after everything from this folder is done" folder, archived here). Sections are referenced from the implementation as "spec §N". |
| `agents/OPENCODE_MASTER_PROMPT_LM_STUDIO_OPTIMISER_SK.md` | Agent prompt for a fresh audit/plan pass over the repository. Use it when the code has drifted from the spec, or for a new contributor. |
| `research/lmstudio-api-deep-dive.txt` | Raw research notes on the LM Studio API surface: REST v1 endpoints, SDK-only parameters (K/V cache quantization, CPU threads, mmap, draft model), MTP/speculative decoding, and community benchmark data for 6 GB class hardware. |
| `specs/2026-10-19-llm-judge-design.md` | LLM-as-judge design (Tasks 1-11 of the judge plan). |
| `specs/2026-10-15-auto-run-design.md` | Auto-run orchestration design. |
| `specs/2026-10-02-multi-backend-design.md` | Multi-backend (LM Studio / Ollama) design. |
| `superpowers/plans/` | Implementation plans with step-by-step task lists. |

## How the spec maps onto the code

| Spec section | Implementation |
|---|---|
| §5.2 / §5.3 load + inference parameters | `lm_optimizer/domain/models.py::LoadConfiguration`, `lm_optimizer/services/host/lm_studio.py` (capability discovery and accepted-key probe) |
| §5.4 MTP / speculative decoding | `LoadConfiguration.speculative_draft_*`, `lm_optimizer/services/benchmark.py::_extract_mtp_metrics`, `BenchmarkMetrics.draft_*` |
| §5.5 requested vs applied config | `lm_optimizer/services/host/lm_studio.py` (load echo), `lm_optimizer/services/orchestration/optimizer.py` (generation.load_verification) |
| §8 Context Explorer | `lm_optimizer/services/context_explorer.py`, CLI `lm-optimizer ctx` and `lm-optimizer lab context-explorer` |
| §9 failure taxonomy | `lm_optimizer/domain/models.py::ConfigurationStatus`, `lm_optimizer/services/context_explorer.py::PointVerdict` |
| §11 real measurement | `lm_optimizer/services/benchmark.py` (server TTFT / prompt / decode split) |
| §12 Quality Lab | `lm_optimizer/services/quality_lab.py`, CLI `lm-optimizer lab quality-lab` |
| §13 Sandbox Lab | `lm_optimizer/services/sandbox_lab.py` (tasky + kritériá + repair loop + security), `lm_optimizer/services/sandbox_runner.py` (izolovaný workdir, allowlist, timeout) |
| §14 Model Duel | `lm_optimizer/services/duel.py`, CLI `lm-optimizer lab duel` |
| §15 Fast/Detailed | `lm_optimizer/cli/main.py` (profily), `tools/granular_suite.py` (rýchly subset) |
| §16 Model Recommender | `lm_optimizer/services/recommender.py`, `lm_optimizer/services/community_benchmarks.py` (community DB s confidence A–D), CLI `lm-optimizer lab recommend` |
| §21 database model | `lm_optimizer/database/repositories.py`, `lm_optimizer/storage/` |

## Not yet implemented (honest list)

### Still genuinely missing

- **Open-web research sandbox**: the closed-package research task ships
  with primary/technical/outdated/conflicting/irrelevant sources; the
  agentic open-web variant would need network access and a query budget.
- **KV cache quantization / CPU threads / mmap search** - impossible on this
  LM Studio build over REST (probed: 400 `unrecognized_keys`); they are
  recorded as runtime facts instead.
- **llama.cpp as an inference backend**: the client exists in
  `lm_optimizer/backends/llamacpp/` and `--backend llama-cpp` reaches it, but
  no live `llama-server` instance has been verified by this repository.

### Implemented since the first version of this list

- **Artifact retention**: `apply_retention()` prunes old sandbox run
  directories, keeping the newest N (default `keep_last_10`).
- **SHA256 model hashing**: `lm-optimizer lab hash-model` and
  `lab hash-all` compute and cache the GGUF hash.
- **HuggingFace catalogue discovery**: `lm-optimizer lab catalogue-sync`
  adds GGUF entries as confidence-D priors; a local measurement upgrades them.

### Deliberate limits

- **Blender renders and pixel checks**: the model's deliverable is a `.blend`
  file; the harness renders one deterministic preview (fixed engine, samples,
  resolution and seed) to reject an empty or flat frame, then validates the
  `.blend` structurally (mesh count, height variety, footprint, camera, light,
  camera framing). The render settings are part of the check, documented in
  `lm_optimizer/services/blender_render.py`.
- **A validator that is not installed cannot validate.** If Node.js, Blender
  or a browser is missing, the affected check reports that it could not run
  - it never counts as a pass.
