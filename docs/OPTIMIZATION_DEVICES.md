# Device footprint and where Rust would actually help

Measured on the development machine (2026-12-10) with the current code. The
point of this document is to separate the real CPU/RAM hot spots from
rewrites that would add complexity without changing what a user feels.

## What exists today

| Piece | Language | Role |
|---|---|---|
| `lm_optimizer/` (CLI, API, Web UI server, scoring, validators) | Python 3.11+ | the engine |
| `lm_optimizer/ui/` | static HTML/CSS/JS | the browser UI, served by FastAPI |
| `desktop/` | Rust (`wry` + `tao`) | a native window that starts and owns the Python server |
| Android | - | **there is no Android variant in this repository** |

The Android question has no target here: no Gradle project, manifest or APK
exists in the repository. The only Android artifact nearby is an unrelated
APK in the user's Downloads folder from another project; analysing it would
be a separate REA task on a separate application, not a variant of this one.

## Measured hot spots

| Path | Measurement | Memory behaviour |
|---|---|---|
| `stl_check.measure_stl` | **6.0 s** for a 12 MB binary STL (240k triangles) | reads the whole artifact into a Python `str` and keeps per-vertex Python objects; a 64 MB mesh is tens of seconds and hundreds of MB |
| `png_stats.measure_png` | **0.09 s** for a 1280x900 screenshot | one decoded frame; fine |
| History JSONL (`sandbox_runs.jsonl`) | 360 KB for ~317 runs, read as whole lines | grows linearly with runs; not a problem yet |
| Python API server | FastAPI + SQLite, no ML libraries imported at startup | the baseline interpreter + framework, not the model |
| Model server (`llama-server`) | gigabytes of weights | **this is the real RAM/CPU consumer on any device** |

So on a device, this application is not what uses the memory - the inference
server is. The app itself is a small orchestrator; the one clearly bad path
is STL measurement, which is both slow and memory-heavy in pure Python.

## Rust candidates, in order of real gain

1. **STL measurement (clear win).** A small Rust crate (streaming binary/ASCII
   parse, triangle area/volume, component count via union-find, watertightness
   from edge counts) would take the 12 MB case from ~6 s to tens of
   milliseconds and keep peak memory bounded by the mesh instead of by Python
   objects. It is the only hot path measured in seconds.
   Distribution options, in order of preference:
   - a standalone `stlcheck` binary the harness calls when present (pure
     Python fallback stays, so installs without Rust keep working),
   - a PyO3 wheel if it should be a hard dependency.
2. **PNG statistics (small win).** 0.09 s is already fine; Rust would be ~10x
   faster but nobody would notice. Only worth it if image checks multiply.
3. **History/JSONL indexing (no win).** SQLite is the main store and the JSONL
   is small; rewriting it in Rust would be complexity for nothing.
4. **The desktop shell is already Rust.** Keep it that way; do not move the
   engine into it.

## Recommendations for low RAM/CPU on devices

- Keep one uvicorn worker (the default) and the static UI: no Node, no build
  step at runtime.
- Keep heavy modules lazily imported (vision, Blender helpers, CAD validators
  are imported inside the functions that need them). This is already the
  pattern; keep it when adding features.
- Stream large artifacts instead of reading them into strings (STL is the
  offender; see the Rust item above).
- Prune runtime data regularly (`results/`, `data/logs`, benchmark cache):
  the repository ships none of it, and old run directories are the largest
  local footprint.
- On small devices, lower the sandbox context and output budgets rather than
  the server's model; the optimizer exposes both as settings.

## What was not verified

Rust is not installed as a Python extension here and no Rust STL parser was
built in this session; the numbers above are the pure-Python baseline that
such a rewrite would have to beat. No Android build exists to benchmark.
