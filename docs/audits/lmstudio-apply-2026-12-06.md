# LM Studio defaults applied after the score audit

Date: 2026-12-06
Scope: installed LM Studio chat models with a validated DB winner.
Source DB (read-only): `data/optimizer.db` of the main checkout.
Defaults target: `~/.lmstudio/.internal/user-concrete-model-default-config/`.

Rule for the winner: newest run with `best_config_id`; if that winner is below
the balanced quality threshold 0.97, the newest winner at or above it is used
instead. Rule for context: `/api/lab/ladder` `chosen_ctx` (90 % speed rule plus
the recall cap). Every write was dry-run first, applied with a backup, and
verified by reading the defaults JSON back.

## Applied

| Model | Run | Quality | Decode (median) | Context | Recall at cap |
| --- | --- | ---: | ---: | ---: | --- |
| google/gemma-4-26b-a4b-qat | `12948ef1` | 0.973 | 6.12 tok/s | 177152 | untested |
| nvidia-nemotron-3.5-bolt-e4b | `78c252af` | 0.987 | 12.21 tok/s | 23552 | fail above 23552 |
| openai-gpt-oss-20b-claude-4.5-opus-heretic-uncensored-i1 | `22aee0c8` | 0.900 | 8.93 tok/s | 65536 | pass |
| qwensploit-v2-9b-cybersecurity-qwen3.5 | `4537a147` | 0.994 | 78.2 tok/s | 8192 | pass |
| qwythos-9b-claude-mythos-5-1m | `a4b30172` | 0.991 | 9.66 tok/s | 32768 | fail at 65536 |
| swift-qwen3.8-27b | `afa900b7` | 1.000 | 6.58 tok/s | 262144 | untested |

The verified defaults now contain (read back from disk):

| Model | ctx | flash | KV on GPU | eval batch | physical batch | parallel | checkpoints | offload ratio |
| --- | ---: | --- | --- | ---: | ---: | ---: | ---: | ---: |
| gemma | 177152 | true | true | 2048 | 512 | 4 | 32 | 0.5 |
| E4B | 23552 | true | true | 2048 | 512 | 4 | 32 | 1 |
| gpt-oss | 65536 | true | true | 2048 | 512 | 4 | 32 | 0.375 (preserved) |
| qwensploit | 8192 | true | true | 2048 | 512 | 4 | 32 | 1.0 |
| qwythos | 32768 | true | true | 256 | 512 | 4 | 32 | not set |
| swift | 262144 | true | false | 2048 | 512 | 4 | 32 | 0.5 (preserved) |

Backups: each file has an `*.optimizer-backup-<timestamp>` copy next to it
(the tool keeps the last 10).

## Notes and honest limits

- **Qwythos:** context is capped at 32768 because the 64K retrieval probe
  failed; 131072 only passed a speed test. Its 43-46 tok/s spikes were not
  used as headline speed.
- **E4B:** the newest winner measured 54.97 tok/s at quality 0.912 (below the
  0.97 balanced threshold), so the 0.987 winner at 12.21 tok/s was applied.
- **gpt-oss:** its only winner is quality 0.900, below the threshold. Applied
  anyway because the user asked to optimise every model, and flagged here.
- **swift:** 262144 is the model maximum and passed the speed ladder at 3.37
  tok/s peak with 4.4 % loss, but the KV cache is on CPU. Real-world speed at
  that context is expected to be low.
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
