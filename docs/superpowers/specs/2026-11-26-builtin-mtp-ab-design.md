# Built-in MTP A/B — design

- Date: 2026-11-26
- Status: proposed (awaiting approval)
- Scope: LM Studio optimizer, CLI + optional post-winner tail

## Intent

Answer one question with evidence: **does the model's built-in MTP
(multi-token prediction) generate faster than MTP off, using the config that
already won the run?**

Two surfaces, one engine:

- **A — post-winner tail in `optimize`**: after the winner is validated, run an
  optional MTP off/on A/B. Additive: it never changes the winner, the run
  status, or the score.
- **B — standalone `lab mtp`**: run the same A/B on demand, using either a
  run's stored winner or a user-supplied config.

No separate draft model is required. Bonsai 2.5 (`-mtp.gguf`) is the first
target; any model with built-in MTP can use the same path.

## Why now

The optimizer already knows the speculative fields, but:

- `speed_search._plan_s1` adds MTP probes only when `caps.has_draft_model` is
  true, and that flag comes from an explicit `speculative_draft_model`. Bonsai
  has MTP inside the model, not a separate draft, so it is skipped.
- `speculative.py::ab_compare` likewise returns `"no local draft"` before it
  even considers MTP.
- `--enable-speculative` is documented as a tail opt-in but has no tail runner
  and is an experimental flag that sets `is_experimental`, which changes RoPE
  handling and scoring semantics.

The existing search behaviour is correct for classic speculative decoding and
stays unchanged. This design adds the missing built-in-MTP tail and a
standalone command.

## Goals

1. Measure MTP off vs on at the winner config: median generation tok/s, TTFT
   (when the server reports it), load outcome, peak VRAM, applied echo config,
   and speedup ratio.
2. Run the tail only when explicitly requested (`--mtp-ab`), after final
   validation and after the final sandbox/artifact steps, so a tail failure can
   never change a completed run.
3. Let `lab mtp` resolve the winner from `--run-id` (program-chosen) or accept
   `--config` (user-chosen), with the same measurement engine.
4. Never require a draft model. If the model ignores `speculative_draft_mtp`,
   say so instead of reporting a fake speedup.
5. Leave a stable JSON artifact plus a concise console table.

## Non-goals

- MTP is **not** a search dimension and cannot become the winner.
- No quality battery by default. A speed A/B does not prove quality is
  preserved; the report says so.
- No automatic model download or draft-model discovery.
- No GUI work.
- No change to `--enable-speculative` / the speed-plan gate in v1.

## Anti-goals

- Loading two models at once.
- Reporting a speedup when the baseline echo shows MTP stayed on.
- Turning a successful run into failed/experimental because the tail failed.
- Hiding a load failure behind a zero speedup.

## Current behaviour and constraints

- `LoadConfiguration` already carries `speculative_draft_mtp`,
  `speculative_draft_max_tokens`, `speculative_draft_min_tokens`,
  `speculative_draft_min_continue_probability`, `speculative_draft_simple`, and
  `speculative_draft_model`; `to_api_params()` sends only supported keys.
- LM Studio's load echo is the source of truth for what was applied. It is
  read by `lm_studio.py::_read_echo_config` / `_config_from_echo`.
- V-cache quantization requires Flash Attention. The baseline must preserve the
  winner's `flash_attention` exactly; if the winner is invalid for MTP, the
  load failure is the honest result.
- Winner in-process: `AdaptiveOptimizer.state.best_config`
  (`ConfigurationResult` with `.config: LoadConfiguration` and
  `.context_length`).
- Winner persisted: `runs.best_config_id` and
  `configurations.config_json` in `data/optimizer.db`.
  `RunRepository.get()` loads configurations; `ConfigurationRepository` can
  fetch by id.
- `--enable-speculative` is in `EXPERIMENTAL_FLAGS`; enabling it marks the run
  experimental (`is_experimental`) and can trigger the RoPE quality guard. The
  new tail must not reuse that flag in v1.

## Approaches considered

### A. Post-winner tail in `optimize` (chosen)

New normal option `--mtp-ab`, default off. The existing `--mtp-test` is
already the granular `--mtp-only` alias, so it is not reused. At the end of the
run, if a winner exists, run the shared A/B and store the report.

- Pro: automatic in an overnight run; uses the exact validated winner; no
  search-space changes; tail failure is contained.
- Con: adds 2–4 model loads at the end; needs a new tail hook.

### B. Standalone `lab mtp` (chosen alongside A)

`lm_optimizer lab mtp --run-id <id>` or
`lm_optimizer lab mtp --model <id> --config <json>`.

- Pro: repeatable at any time; covers a user-chosen config; no need to rerun
  optimization; easy to debug.
- Con: an extra manual step; the orchestrator must call it explicitly.

### C. Extend `--mtp-only` (rejected)

It is a speed-only run mode that creates/resumes a run, not a post-winner
test. Reusing it would blur run semantics and still not use the winner config
cleanly.

## Design

### Shared engine: `lm_optimizer/services/mtp_ab.py`

Dataclasses:

- `MtpProbe`: label, ok, tok_s samples, median tok/s, TTFT median, load
  channel, applied config, echo MTP flag, load time, peak VRAM, error.
- `MtpAbReport`: schema version, model, run id (optional), config dict,
  baseline probe, MTP probe, optional max-token probes, speedup,
  `comparison_valid`, notes, timestamp.

Entry point:

```python
async def run_mtp_ab(
    client,
    model_id: str,
    base_cfg: LoadConfiguration,
    *,
    context: int | None = None,
    max_tokens_variants: tuple[int, ...] = (),
    reps: int = 3,
    probe_tokens: int = 128,
) -> MtpAbReport
```

Flow:

0. **Host exclusivity**: read the loaded instances. If any model other than
   `model_id` is loaded, abort with a clear error and do not load anything.
   The tail and `lab mtp` never evict a model the user has open.
1. `await client.ensure_unloaded(model_id)`; record VRAM before.
2. **Baseline**: copy `base_cfg`; set `speculative_draft_mtp=False`; clear
   `speculative_draft_simple` and `speculative_draft_model`; set context to
   `context if context is not None else base_cfg.context_length`. Load via
   `control_adapter.load_with_channel` (REST by default; CLI when
   `gpu_ratio` is set). Read the applied echo. If the echo says MTP is still
   on, mark the comparison invalid and stop before claiming a speedup.
3. Probe baseline `reps` times; unload in `finally`.
4. **MTP on**: same config with `speculative_draft_mtp=True`; clear the
   classic draft fields; verify echo; probe; unload.
5. **Optional max-token variants**: for each `n` in
   `max_tokens_variants`, same as MTP on plus
   `speculative_draft_max_tokens=n`; load/probe/unload.
6. Compute medians, TTFT where available, peak VRAM delta, and
   `speedup = mtp_median / baseline_median` only when both probes succeeded and
   the comparison is valid.

Load channel: `LoadConfiguration.to_api_params()` drops `gpu_ratio`, so the
engine must not call `client.load_model()` directly when the winner uses CLI
offload. `control_adapter.load_with_channel` already chooses REST vs CLI; the
CLI path needs the speculative flags added (see the pending decision in
"Builder-check resolutions"). The report records `load_channel` and the full
applied config per probe; the top-level `config` is the requested config.

Probe: fixed neutral prompt, `temperature=0.3`,
`max_output_tokens=probe_tokens`; reuse `_stats.tokens_per_second` and
`estimated_ttft_ms` when present. The prompt and token count are constants in
`mtp_ab.py`, exposed as command options.

Failure handling: every load/probe failure is recorded in the report and
returns normally. If an unload fails, stop the remaining probes (never stack a
second load on a loaded model). The engine never raises for an expected load
failure.

### A — `optimize --mtp-ab`

- Add `--mtp-ab` to the optimize command (default off). It is a normal option,
  not an experimental flag, so it does not set `is_experimental` or alter
  RoPE/scoring. Do not add a `--mtp-test` alias: that name is already the
  granular `--mtp-only` mode. `--mtp-ab --mtp-only` is allowed but the tail
  only runs if that mode produces a winner.
- Persist the intent in `benchmark_params["mtp_ab"]` (bool `true`), not only in
  the in-memory `advanced_settings`: `advanced_settings` is not persisted and
  is empty after `run_repo.get()`.
- Hook at the very end of the run, after the final sandbox and scheduled
  artifact test, only when `state.best_config` exists:

```python
if self.state.best_config and (self.state.run.benchmark_params or {}).get("mtp_ab") is True:
    await self._run_mtp_ab(self.state.best_config)
```

- `_run_mtp_ab` calls `run_mtp_ab`, replaces
  `run.benchmark_params["mtp_ab"]` with `report.to_dict()` (a dict, not a
  bool), saves the run, writes `results/mtp-ab-<safe-model>-<run_id>.json`,
  logs an `MTP_AB` event, and prints a small table. No winner -> log and skip.
  Exception -> warning + `error` dict in `benchmark_params`; run status
  untouched.
- Resume semantics: if `benchmark_params["mtp_ab"]` is a dict with `schema`,
  the tail already ran and is skipped; if it is `true`, the tail runs when the
  resumed run first completes. Repeating is `lab mtp`'s job; no automatic
  rerun in v1.
- Context for the tail is `winner.context_length` (the tested outer context),
  never `config_json.context_length` alone. The report records both the
  requested and applied context.

### B — `lm_optimizer lab mtp`

Options:

- `--run-id <uuid>`: resolve `run.get_best_config()` (the DB repository loads
  configurations); `--model` optional but must match if given.
- `--config <path>`: JSON object parsed into `LoadConfiguration`; requires
  `--model`.
- Exactly one of `--run-id` / `--config`.
- `--context`: optional override; default `winner.context_length` for
  `--run-id`, or `config.context_length` for `--config`. If neither exists,
  exit 2 with guidance; never guess a context.
- `--max-tokens 3,8`: optional; default empty (off vs on only).
- `--reps` default 3; `--probe-tokens` default 128.
- `--output` default `results/mtp-ab-<safe-model>-<timestamp>.json`.
- `--json`: machine-readable output only.

Exit code: 0 when the report was produced and the comparison is valid; 1 when
the winner/config cannot be resolved or the comparison is invalid; 2 for CLI
usage errors (Typer default).

Winner resolution details:

- `run_repo.get(run_id)` -> `best_config_id`; fetch the
  `configurations` row; parse `config_json` into `LoadConfiguration`.
- If no winner or no config row: clear error telling the user to run
  optimization first or pass `--config`.

### Report schema (v1)

```json
{
  "schema": 1,
  "created_at": "2026-11-26T12:00:00",
  "model": "ternary-bonsai-2.5-27b",
  "run_id": "afa900b7-...",
  "config": {"context_length": 8192, "flash_attention": true, "...": "..."},
  "probe": {"reps": 3, "tokens": 128, "temperature": 0.3},
  "baseline": {"ok": true, "mtp": false, "load_channel": "REST",
               "applied_config": {"context_length": 8192, "speculative_draft_mtp": false},
               "tok_s_median": 2.50, "ttft_ms_median": 1200.0,
               "peak_vram_mb": 5600, "echo_mtp": false,
               "samples": [2.4, 2.5, 2.6]},
  "mtp": {"ok": true, "mtp": true, "load_channel": "REST",
          "applied_config": {"context_length": 8192, "speculative_draft_mtp": true},
          "tok_s_median": 3.10, "ttft_ms_median": 1180.0,
          "peak_vram_mb": 5700, "echo_mtp": true,
          "samples": [3.0, 3.1, 3.2]},
  "max_tokens": [{"value": 3, "...": "same probe shape"}],
  "speedup": 1.24,
  "comparison_valid": true,
  "notes": ["quality not measured"]
}
```

Stable keys are part of the contract; extra fields may be added.

### MTP hint

The command prints a warning when neither the model id/name nor a known model
path contains `mtp` (case-insensitive), but still runs: the explicit opt-in is
the decision, and the echo is the evidence. No hard block, no downloads.

## Tests

- `tests/test_cli_load_mtp.py`: CLI arg construction for MTP off/on/max/min/
  probability, `--gpu`, `--context-length`, `--parallel`; control adapter
  forwards the config.
- `tests/test_mtp_ab.py`: fake loader/client; baseline/MTP loads; median and
  speedup; baseline echo still MTP on -> invalid; MTP load failure; unload
  failure stops subsequent probes; max-token variants; gpu_ratio not applied
  -> invalid; foreign model aborts; JSON schema round-trip.
- `tests/test_cli_lab_mtp.py`: Typer `CliRunner`; `--run-id` resolves a stored
  winner; `--config` requires `--model`; missing both is a usage error; exit
  codes.
- `tests/test_optimizer_mtp_tail.py`: monkeypatch the engine; `--mtp-ab` runs
  after the final steps; no winner skips; tail exception leaves status
  unchanged; `benchmark_params["mtp_ab"]` is stored.
- No real model loads in tests.

Targeted:

```text
pytest tests/test_cli_load_mtp.py tests/test_mtp_ab.py tests/test_cli_lab_mtp.py tests/test_optimizer_mtp_tail.py -q
```

Full suite after the current model queue is idle.

## Orchestrator (local-only, not shipped)

- For future queues, add `--mtp-ab` to the Bonsai optimize command in
  `.local-tools/overnight_rerun.py`.
- For the current queue, Bonsai optimize runs without it; after it completes,
  run `lm_optimizer lab mtp --run-id <bonsai-run-id>` (surface B).
- One model load at a time; wait for the queue to be idle.

## Rollout

1. CLI load MTP flags (`lms_cli.cli_load` + `control_adapter`) + tests.
2. Shared engine + unit tests.
3. Surface A (`--mtp-ab` + tail hook) + tests.
4. Surface B (`lab mtp`) + tests.
5. Docs: `docs/cli/` command reference and `CHANGELOG.md`.
6. Verify on Bonsai 2.5 (`-mtp`) after the current queue; compare with the
   existing quality/speed winner.

## Builder-check resolutions

1. **Load channel / `gpu_ratio`**: resolved — support CLI too. The engine
   uses `control_adapter.load_with_channel` (REST by default, CLI when
   `gpu_ratio` is set). Extend `lms_cli.cli_load` with an optional
   `load_config` and emit the CLI-supported speculative flags
   (`--speculative-draft-mtp` / `--no-speculative-draft-mtp`,
   `--speculative-draft-max-tokens`, `--speculative-draft-min-tokens`,
   `--speculative-draft-min-continue-probability`, `--parallel`) alongside
   `--gpu` and `--context-length`; Flash Attention and batch settings remain
   REST-only (same limitation as the optimizer's existing CLI channel) and are
   recorded as not applied. The engine reads the applied echo from the loaded
   instance after either channel and records `load_channel` +
   `applied_config`. If a requested `gpu_ratio` is not applied, the comparison
   is marked invalid.
2. **`--mtp-test` collision**: settled. It is already the granular
   `--mtp-only` alias; the new flag is `--mtp-ab` only.
3. **Persistence**: settled. `benchmark_params["mtp_ab"]` is a bool before
   the tail and the report dict after. The hook reads it; a resumed run skips
   when it is already a dict.
4. **Context**: settled. `ConfigurationResult.context_length` is
   authoritative; `--context` overrides; `--config` without a context requires
   `--context`.
5. **Echo**: settled. Baseline must echo `False`, MTP must echo `True`;
   missing/false makes the comparison invalid. Each probe stores
   `applied_config` and `load_channel`.
6. **Classic draft fields**: settled. Both arms clear
   `speculative_draft_simple` and `speculative_draft_model`; only
   `speculative_draft_mtp` (and optional max tokens) differs.
7. **Host exclusivity**: settled. If a model other than the target is loaded,
   abort with a clear error; never evict a model the user has open.

## Decisions made here (builder may correct)

- New normal flag `--mtp-ab` instead of reusing `--enable-speculative`, to
  avoid `is_experimental` side effects.
- Default measurement is off vs on only; max-token variants are opt-in.
- No quality battery in v1; the report explicitly says quality was not
  measured.
- Artifacts live in `results/`, consistent with other lab outputs.
