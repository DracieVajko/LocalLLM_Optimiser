# `lab mtp-models` — design (short)

- Date: 2026-11-27
- Status: proposed (awaiting approval)

## Intent

Give the user one CLI command that answers: **which models are on this PC,
which of them support built-in MTP, and which already have an A/B result**, so
they can manually pick the next model to test. The command itself must not load
any model or start any test.

## Chosen approach

CLI only: `python -m lm_optimizer lab mtp-models`.

Rejected: GUI card/API (conflicts with the user's active OpenDesign WebUI work)
and bulk auto-testing (user explicitly chose "list + I pick").

## Data sources

1. `lms ls --json` — authoritative list of models currently on disk: `modelKey`,
   `path`, `sizeBytes`, `architecture`.
2. MTP capability: `~/.lmstudio/.internal/gguf-metadata-cache.json` field
   `metadata.supportsMtp`, keyed by absolute GGUF path. That cache was cleared
   at the user's request; the preserved copy at
   `.local-tools/cache-backup-20261127/gguf-metadata-cache.json` is used as a
   fallback. GGUF files themselves do not expose a direct MTP metadata key, so
   the cache/backup is the only reliable source. If neither file exists, MTP is
   reported as `unknown`, never guessed.
3. Existing A/B reports: `results/mtp-ab-*.json` — `model`, `speedup`,
   `comparison_valid`, `created_at`.
4. Suggested config: best measured configuration in `data/optimizer.db` for
   that model that has a `gpu_ratio` (CLI channel), if any.

## Output

Table columns: `model`, `on disk`, `size GB`, `MTP`, `tested`, `speedup`,
`recommendation`, `next command`.

- `MTP`: `yes` / `no` / `unknown`.
- `recommendation`: `keep MTP on` when a valid report has speedup > 1,
  `keep MTP off` when < 1, `not tested` otherwise.
- `next command`: for an on-disk MTP model without a valid report, emit
  `lab mtp --model <id> --config <path>`; if a DB config with `gpu_ratio`
  exists, write it to `data/mtp-configs/<safe-model>.json` and point to it.
  No command is emitted for `unknown` or off-disk models.

Options: `--json` (machine-readable), `--all` (include historical/off-disk
models). Default shows on-disk models only.

## Constraints

- No model loads, no Prism/GPU checks, no network.
- Never touch LM Studio cache files (read-only).
- Skip known-bad models from local notes: `thinkingmachines/inkling-2-mini`
  (system freezes) and `nvidia-nemotron-3.5-bolt-74b-a9b` (not installed).
- One model at a time remains a rule for the actual test, not this listing.

## Files

- Modify: `lm_optimizer/cli/lab.py` (new command + helper).
- Create: `lm_optimizer/services/mtp_models.py` (pure data collection/format).
- Test: `tests/test_mtp_models.py` (fake `lms ls`, fake cache/report files).

## Tests

- Parses cache paths and matches them to `lms ls` model keys by absolute path.
- Falls back to the backup cache when the live cache is missing.
- Reports `unknown` when neither cache exists.
- Reads existing reports and derives the recommendation/speedup correctly.
- Emits a config file and command only for on-disk MTP models.
- Honours `--json` and `--all`.
