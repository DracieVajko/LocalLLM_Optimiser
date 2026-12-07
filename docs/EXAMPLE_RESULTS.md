# Example results

These are real outputs from this repository on the reference machine
(RTX 3060 Laptop 6 GB, 31 GB RAM, LM Studio with KV cache + 8 threads).
They are examples of what the tooling produces, not marketing claims.

## Current verification snapshot (2026-12-07)

- `python -m pytest -q`: **2152 passed, 2 deselected** (includes the Unsloth
  client, provider wiring, honesty-guard and streaming-metrics tests).
- `python -m ruff check --select F401,F811,F821 lm_optimizer tests`: clean.
- Most recent full CI before this documentation pass: run `47510201212`,
  green on Ubuntu, macOS and Windows, including the inline workspace-script
  lint.
- Real visual examples: [`benchmarks/previews/`](benchmarks/previews/README.md)
  (frontier vs local `company_website` and `minecraft_world` screenshots).
- Model tables: [`../SCOREBOARD.md`](../SCOREBOARD.md) and
  [`benchmarks/model_failures.md`](benchmarks/model_failures.md).

### Unsloth inference provider (2026-12-07)

- Provider `unsloth` is wired end to end (CLI, Web UI settings, API) and the
  full suite above covers it. Optimize refuses Unsloth with exit code 2
  (phase B); benchmark and sandbox report the context Unsloth actually serves
  with `UNKNOWN` verification.
- **Live check pending: no sk-unsloth key.** `UNSLOTH_API_KEY` is not set in
  this environment and no model was loaded in Unsloth Desktop, so
  `python -m lm_optimizer models --backend unsloth` and a benchmark against a
  loaded model were **not** run. No Unsloth generation tok/s or TTFT numbers
  are claimed here.
- Expected once a key is available: the loaded model is listed, generation
  tok/s and TTFT are reported, and the report says the applied context is the
  one Unsloth reports (`UNKNOWN` verification).

### Metric capture check (2026-12-06)

A real `language_puzzle` run on `nvidia-nemotron-3.5-bolt-e4b` through the Web
API recorded every field the UI now expects:

| Field | Value |
|---|---:|
| Decode | 58.5 tok/s |
| Prefill | 2776.7 tok/s |
| Load | 9.1 s (warm run; first run 27.7 s) |
| Generation | 18.3 s |
| TTFT | 0.157 s |
| Prompt / completion tokens | 435 / 512 |
| Separate thinking channel | 0 chars (model put its reasoning in the content; raw reply kept in `model_output.txt`) |

The reasoning-off call recorded 2.33 s generation and 0 thinking characters.
This confirms the metrics are captured for failed runs too, not only for
passes.

### Unsloth Desktop live check (2026-12-07)

Unsloth's authenticated API on `127.0.0.1:8888`, key kept outside the repo.
The load verification is `UNKNOWN` with the note that Unsloth manages loading.

| Model | Served context | Benchmark | Avg generation |
| --- | ---: | --- | ---: |
| Qwensploit-V2-9B-CyberSecurity-Qwen3.5 | 8192 | 9/9 PASS | 17.0 tok/s |
| Qwen4-35B-A3B (UD-IQ2_XS) | 64000 | 7/9 PASS (failed reasoning_word_problem, long_context) | 5.4 tok/s |

Unsloth returns no `timings`, so TTFT and decode speed are measured by
streaming the reply; prompt tok/s is derived and labelled estimated.

### Score audit and LM Studio apply (2026-12-06)

- `docs/audits/score-audit-2026-12-06.md` cross-checked all 272 stored sandbox
  rows against their artefacts: 67 high-outlier-unviewable, 16
  low-outlier-with-substantive-output and 80 pruned-but-scored findings (per
  score kind), 0 code-fix findings. No history row was rewritten.
- `docs/audits/lmstudio-apply-2026-12-06.md` records the six installed models
  whose audited winners were written into LM Studio load defaults, with
  backups and read-back verification. Qwythos is capped at 32768 (64K recall
  failed); gpt-oss is applied at quality 0.900 as an explicit override.
- Ladder view: read-only, fed by `/api/lab/ladder`; new measurements stay on
  the header New run button.

## Historical reference run (2026-10-25/26)

The sections below are kept as a real historical reference. Some commands and
numbers predate the current scoring version; use the current verification above
when you need today's state.

## 1. Test suite (historical)

```
$ python -m pytest tests/ lm_optimizer/tests/ -q
1315 passed, 1 warning in 131.49s
```

Static checks:

```
$ python -m compileall -q lm_optimizer      # clean
$ ruff check lm_optimizer/services/optimizer.py ... --select E9,F63,F7,F82,F821
All checks passed!
```

## 2. Speed @16K vs @4096 (median generation tok/s)

Measured with `--preset quick --speed-only --context <N>`.
Different LM Studio settings between the two columns: the 4096 column has
KV cache + 8 threads enabled, so compare rows within a column, not across.

| Model | @16K | @4096 |
|---|---:|---:|
| mirothinker 30B | 14.82 | 18.28 |
| qwen coder 30B | 12.51 | 12.32 |
| gpt-oss-20b heretic | 3.50 | 8.38–10.50 |
| gemma-4-26b | 12.31 | 10.45 |
| qwen3.6-35b MoE | 9.87 | 9.84 |
| bonsai 27B | 11.00 | 9.14 |
| swift q2_k | 3.33 | 3.32 |
| swift q4_k_s | 2.25 | 2.71 |
| swift q3_k_m | 1.92 | 2.01 |
| qwen3.8-9b | 11.63 | 6.49–8.78 |
| flint 40B | load failed | 8.91 (11/12 passed) |

## 3. Reasoning sweep (5 levels, 8K context)

`--reasoning-only --max-context 8192`; generation tok/s per level.

| Level | swift q2_k | swift q4_k_s |
|---|---:|---:|
| off | 3.42 | 2.58 |
| low | 3.41 | 2.54 |
| medium | 3.37 | 2.56 |
| high | 3.34 | 2.36 |
| xhigh | 3.29 | 2.22 |

Note: these runs predate the 2026-10-26 quality fix, so their stored
`quality=1.000` had `0/0 checks` and must not be read as correctness evidence.
Re-run with the current code to get real checks.

## 4. Implementation verification (persisted run invariants)

```
$ python tools/verify_runs.py --since 2026-10-25T03:44:00
[PASS] 5fb0a2d9 prism-ml/bonsai-27b    completed_no_validated_winner
[PASS] d49f51ac prism-ml/bonsai-27b    completed_no_validated_winner
16/16 checks passed, 0 failed
```

Checked per run: `resolved_settings`, preset match, `speed_floor` block,
probe cap, stage skips, explicit no-winner path, positive contexts.

## 5. Speed-floor edge cases (measured, bonsai)

| Case | Flags | Result |
|---|---|---|
| Floor enforced | `--min-generation-tok-s 999` | `NO_CONFIG_MEETS_SPEED_FLOOR`, fastest candidate kept as diagnostic |
| Floor disabled | `--min-generation-tok-s 999 --no-enforce-min-generation-speed` | `enforced=false`, no forced no-winner reason |
| Custom stage + cap | `--preset custom --stage speed --max-speed-probes 5` | exactly 5 probes, `selected_stages=["speed"]` |

## 6. Known reporting caveats

- Speed-only runs save a "NO WINNER" report (no quality evidence) named
  `*-failed-*.md`. That is intentional honesty, but the filename is easy to
  misread.
- The heuristic quality score is not an intelligence benchmark. Only trust it
  when `checks_total > 0`.
