# Built-in MTP A/B (`lm_optimizer lab mtp`)

An additive, post-winner comparison of **MTP off vs MTP on** for a model with
built-in multi-token prediction (e.g. `ternary-bonsai-2.5-27b`). No separate
draft model is needed. The test never changes the run winner, score, or status.

## Two entry points

1. **Automatic tail during optimization** — `lm_optimizer optimize <model> --mtp-ab`.
   After final validation, the final sandbox and the scheduled artifact test,
   the winner config is measured twice and the report is stored in
   `run.benchmark_params["mtp_ab"]` plus `results/mtp-ab-<model>-<run>.json`.
2. **Standalone command** — documented below. Use it to repeat the test or to
   test a user-supplied config without rerunning optimization.

## Usage

```bash
# Use the winner stored in an existing run
python -m lm_optimizer lab mtp --run-id <run-uuid>

# Use your own config
python -m lm_optimizer lab mtp --model ternary-bonsai-2.5-27b --config winner.json

# Add max-draft-token variants and a custom output
python -m lm_optimizer lab mtp --run-id <run-uuid> --max-tokens 3,8 \
  --output results/mtp-ab-bonsai.json
```

Exactly one of `--run-id` / `--config` is required. `--config` additionally
requires `--model`; the JSON must be a `LoadConfiguration` object.

| Option | Default | Meaning |
|---|---|---|
| `--run-id` | — | Run whose `best_config_id` supplies the winner config |
| `--config` | — | JSON file with a user-chosen load configuration |
| `--model` | run's model | Required with `--config`; overrides the model id |
| `--context` | winner/config context | Override the context length; required if neither has one |
| `--max-tokens` | none | Comma-separated extra MTP max-draft-token probes, e.g. `3,8` |
| `--reps` | 3 | Probe repetitions per arm |
| `--probe-tokens` | 128 | Generated tokens per probe |
| `--output` | `results/mtp-ab-<model>-<timestamp>.json` | Report path |
| `--json` | off | Print the JSON report only, no table |

## What is measured

- **Baseline**: the winner config with `speculative_draft_mtp=False`.
- **MTP on**: the same config with `speculative_draft_mtp=True`.
- Optional `max_tokens` variants reuse MTP on plus
  `speculative_draft_max_tokens=<n>`.
- Both arms clear `speculative_draft_simple` and `speculative_draft_model`, so
  the comparison is built-in MTP, not classic speculative decoding.
- Each arm loads, runs `reps` probes against a fixed prompt, records median
  generation tok/s, TTFT where available, peak VRAM and the applied echo, then
  unloads before the next arm.

## Validity rules

The load echo is the source of truth:

- baseline must echo `speculative_draft_mtp=False`,
- MTP arm must echo `speculative_draft_mtp=True`,
- both probes must succeed with a measurable tok/s,
- any requested `gpu_ratio` must actually be applied,
- no foreign model may be loaded when the test starts.

If a rule fails, `comparison_valid` is `false`, `speedup` is `null`, the reason
is in `notes`, and the command exits with code **1**. There is no fake speedup.

## Load channel and settings

REST is used by default. When the winner has a `gpu_ratio`, the CLI channel
(`lms load --gpu ...`) is used and the supported MTP/parallel flags are passed
through. Flash Attention and batch settings are REST-only; in CLI mode they are
not applied and the report says so. If the model id/name does not contain
`mtp`, a warning is printed but the test still runs — the explicit opt-in is
the decision and the echo is the evidence.

## Exit codes

| Code | Meaning |
|---:|---|
| 0 | Report produced and comparison valid |
| 1 | Winner/config missing, comparison invalid, or a probe/load failed |
| 2 | Usage error (missing/duplicate options, unreadable config, bad `--max-tokens`) |

## Report

`results/mtp-ab-*.json` (schema `1`) contains `model`, `run_id`, requested
`config`, `probe` settings, `baseline`, `mtp`, optional `max_tokens`, `speedup`,
`comparison_valid` and `notes`. Each probe records `load_channel`,
`applied_config`, `echo_mtp`, tok/s samples and any warnings. The report states
`quality not measured`: a speed A/B does not prove quality is preserved.
