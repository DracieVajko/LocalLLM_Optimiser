# LM Studio defaults applied after the score audit

Date: 2026-12-06
Scope: installed LM Studio chat models with a validated DB winner.
Source DB (read-only): `data/optimizer.db` of the main checkout.
Defaults target: `~/.lmstudio/.internal/user-concrete-model-default-config/`.

Rule for the winner: newest run with `best_config_id`; if that winner is below
the balanced quality threshold 0.97, the newest winner at or above it is used
instead. Rule for context: `/api/lab/ladder` `chosen_ctx` (90 % speed rule plus
the recall cap), reduced after a live check when the context only added load
time. Every write was dry-run first, applied with a backup, and verified by
reading the defaults JSON back.

## Live verification (2026-12-06 21:36-22:05)

The "Decode (median)" column below is the stored median from the optimize run,
measured at that run's (small) context. It is history, not today's speed. A
live probe at the applied defaults, one clean load per model, with a fixed
short prompt and 160 output tokens, measured:

| Model | Applied ctx | Live decode | TTFT | Load time |
| --- | ---: | ---: | ---: | ---: |
| nvidia-nemotron-3.5-bolt-e4b | 23552 | 55.98 tok/s | 0.38 s | 37.7 s |
| gemma-4-26b-a4b-qat | 177152 | 6.95 tok/s | 1.52 s | 131.2 s |
| gemma-4-26b-a4b-qat | 65536 | 7.35 tok/s | 1.34 s | 17.4 s |
| gemma-4-26b-a4b-qat | 32768 | 7.55 tok/s | 1.45 s | 72.2 s* |
| swift-qwen3.8-27b | 262144 | 4.68 tok/s | 6.32 s | 91.5 s |
| swift-qwen3.8-27b | 131072 | 3.64 tok/s | 7.42 s | 51.1 s |
| swift-qwen3.8-27b | 65536 | 4.83 tok/s | 4.94 s | 12.7 s |
| qwythos-9b-claude-mythos-5-1m | 32768 | 7.08 tok/s | 1.07 s | 62.1 s |
| openai-gpt-oss-20b (i1-Q4_K_S) | 65536 | 4.12 tok/s | 7.07 s | 83.8 s |
| qwensploit-v2-9b | 8192 | 6.69 tok/s | 3.98 s | 54.8 s |

\* Load times are noisy on this laptop (disk cache and memory state); the
17-131 s spread at similar contexts is not a reliable ranking.

Two conclusions changed the applied context:

- **gemma:** 177152 and 65536 deliver the same decode speed, but 177152 cost
  131 s of load. Changed to **65536**.
- **swift:** 262144 delivers no speed gain over 65536 and costs 91 s of load.
  Changed to **65536**.

The user's own observations (E4B about 50 tok/s, swift 2.5-4 tok/s, gemma about
1.5 tok/s on real content) agree with these measurements: E4B and swift match,
and gemma's 7.5 tok/s is only for a 27-token prompt -- with long prompts its
prefill dominates and 1.5 tok/s is plausible. A short probe cannot reproduce
long-prompt behavior, so no context is claimed to fix it.

One stored number looks unreliable: qwensploit's optimize winner claims 78.2
tok/s, but the live probe measured 6.69 tok/s at the same 8192 context. It was
left applied (quality 0.994) and is flagged here rather than silently trusted.

Each dry run ran before its write, for all six models, and showed exactly the
keys and values that were then applied (plus the backup path, with no write).
The applied diff, checkable against the backups below: gemma `contextLength`
128000 -> 177152, later corrected to 65536 after the live check; E4B 32000 ->
23552; gpt-oss 131072 -> 65536; qwensploit
`contextLength` 8192 and `offloadRatio` 1.0 plus the missing
flash/KV-offload/batch/checkpoint/parallel defaults on a four-field preset;
qwythos `contextLength` 256000 -> 32768 plus flash/KV-offload/batch/checkpoint/
parallel; swift `contextLength` 4096 -> 262144, later corrected to 65536, and
`offloadKVCacheToGpu` true -> false.

## Applied

| Model | Run | Quality | Decode (median) | Context | Recall at cap |
| --- | --- | ---: | ---: | ---: | --- |
| google/gemma-4-26b-a4b-qat | `12948ef1` | 0.973 | 6.12 tok/s | 65536 | untested |
| nvidia-nemotron-3.5-bolt-e4b | `78c252af` | 0.987 | 12.21 tok/s | 23552 | fail above 23552 |
| openai-gpt-oss-20b-claude-4.5-opus-heretic-uncensored-i1 (i1-Q4_K_S) | `22aee0c8` | 0.900 | 8.93 tok/s | 65536 | pass |
| qwensploit-v2-9b-cybersecurity-qwen3.5 | `4537a147` | 0.994 | 78.2 tok/s | 8192 | pass |
| qwythos-9b-claude-mythos-5-1m | `a4b30172` | 0.991 | 9.66 tok/s | 32768 | fail at 65536 |
| swift-qwen3.8-27b (Q2_K) | `afa900b7` | 1.000 | 6.58 tok/s | 65536 | untested |

The verified defaults now contain (read back from disk):

| Model | ctx | flash | KV on GPU | eval batch | physical batch | parallel | checkpoints | offload ratio |
| --- | ---: | --- | --- | ---: | ---: | ---: | ---: | ---: |
| gemma | 65536 | true | true | 2048 | 512 | 4 | 32 | 0.5 |
| E4B | 23552 | true | true | 2048 | 512 | 4 | 32 | 1 |
| gpt-oss | 65536 | true | true | 2048 | 512 | 4 | 32 | 0.375 (preserved) |
| qwensploit | 8192 | true | true | 2048 | 512 | 4 | 32 | 1.0 |
| qwythos | 32768 | true | true | 256 | 512 | 4 | 32 | not set |
| swift | 65536 | true | false | 2048 | 512 | 4 | 32 | 0.5 (preserved) |

Backups from this apply, one per model, next to each defaults file (the tool
keeps the last 10):

| Model | Defaults file | Backup timestamp |
| --- | --- | --- |
| gemma | `gemma-4-26b-a4b-qat.json` | `20261206T173542Z` |
| E4B | `NVIDIA-Nemotron-3.5-Bolt-E4B-Q4_K_M.gguf.json` | `20261206T173543Z` |
| gpt-oss | `OpenAI-gpt-oss-20B-Claude-4.5-Opus-Heretic-Uncensored.i1-Q4_K_S.gguf.json` | `20261206T173544Z` |
| qwensploit | `Qwen3.5-9B-Claude-3xMerge-UNCENSORED-heretic.Q4_K_M.gguf.json` | `20261206T173545Z` |
| qwythos | `Qwythos-9B-Claude-Mythos-5-1M-Q4_K_M.gguf.json` | `20261206T173546Z` |
| swift | `Swift-Qwen3.8-27B-Q2_K.gguf.json` | `20261206T173547Z` |

Each file is `<defaults file>.optimizer-backup-<timestamp>`. The context
corrections added gemma `20261206T210543Z` and swift `20261206T210546Z`
backups, so the values from before the correction remain recoverable too.

## Notes and honest limits

- **Qwythos:** context is capped at 32768 because the 64K retrieval probe
  failed; 131072 only passed a speed test. Its 43-46 tok/s spikes were not
  used as headline speed.
- **E4B:** the newest winner measured 54.97 tok/s at quality 0.912 (below the
  0.97 balanced threshold), so the 0.987 winner at 12.21 tok/s was applied.
- **gpt-oss (user override):** its only winner is quality 0.900, below the
  0.97 balanced threshold, so applying it is a deviation from the winner rule.
  The user explicitly asked to optimise every model. Reversible: the pre-write
  defaults are in
  `OpenAI-gpt-oss-20B-Claude-4.5-Opus-Heretic-Uncensored.i1-Q4_K_S.gguf.json.optimizer-backup-20261206T173544Z`.
- **swift:** the KV cache is on CPU. 262144 passed the speed ladder but gave
  no live speed gain and a 91 s load, so 65536 is applied (12.7 s load). Only
  the Q2_K quant was touched by this apply.
- **gemma / swift:** recall at the chosen context was never tested, so the
  context is not a recall guarantee.
- Load defaults do not include GUI-only settings (threads, KV-cache
  quantization); the tool preserves them.

## Not applied

| Model | Reason |
| --- | --- |
| qwen4-35b-a3b | no optimizer run in the DB at all; needs an optimize batch |
| recursivesi/flint | has a winner but is not installed in LM Studio |
| mirothinker-v1.5-30b-q2ks-mixed-autoround | has a winner but is not installed in LM Studio |

Starting optimize runs for the models without a winner needs explicit
approval; nothing was started here.
