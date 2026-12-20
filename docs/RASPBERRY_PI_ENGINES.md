# Raspberry Pi 5 engines - what was tested, what stayed

Measured 2026-12-18/19 on a freshly reinstalled Pi 5 (Debian 13 trixie,
4x Cortex-A76, 8 GB RAM, Tailscale 100.109.224.38). The same 4-task suite as
the PC runs (`sk_short`, `code`, `long_context`, `reasoning_off`, 1 warmup +
2 measured runs) was sent from the PC, 3 rounds per engine, all engines on
the **same model**: Gemma-4-E2B-it Q4_0.

## Result: ik_llama.cpp wins

| Engine | Source | Avg latency | Avg tok/s | reasoning | code |
|---|---|---:|---:|---:|---:|
| **ik_llama.cpp** | built on the Pi | **8.86 s** | **9.92** | 6/6 | 6/6 |
| llama.cpp (upstream) | built on the Pi | 13.52 s | 5.97 | 6/6 | 6/6 |
| mote | prebuilt gemma-pi5 + MTP head | 14.17 s | 9.11 | 6/6 | 6/6 |
| LiteRT-LM 0.20.1 | pip litert-cli[lm] | 19.02 s | 4.62 | 0/6 | 6/6 |

Accuracy: the reasoning task has a checkable answer (5 minutes) and the code
task was executed - `fibonacci(0..10)` compared with the expected list.
LiteRT answered "500 minút" in all 6 measured reasoning runs.

**Kept:** ik_llama.cpp (`~/engines/ik_llama.cpp/build/bin/llama-server`) and
the shared model `~/models/gemma-e2b/gemma-4-E2B-it-Q4_0.gguf` (2.9 GB).
**Removed:** mote, LiteRT-LM (venv + model), upstream llama.cpp build, the
MTP head. Toolchain kept: `~/pi-venv` (cmake/ninja from pip) and
`~/pi-engine.sh` (start one engine at a time, mmap, no `--mlock`).

## How the engines were run

All servers: mmap, **no `--mlock`**, one engine at a time, `-t 4`, `-c 4096`,
`-fa on`:

- ik_llama.cpp: port 8092, `--jinja` is required for the Gemma chat template.
- upstream llama.cpp: port 8091.
- mote: port 8090, `LD_LIBRARY_PATH=~/mote/gemma-pi5/bin`, MTP draft head with
  `--spec-type draft-mtp --spec-draft-n-max 3`.
- LiteRT-LM: port 9379, `litert lm serve`, model imported from
  `litert-community/gemma-4-E2B-it-litert-lm`.

Ports 8090-8092 and 9379 were used for the tests; production ports were not
touched. Note that a container stack already listens on 127.0.0.1:8091 (ntfy),
so bind tests to the Tailscale address or another port.

## Current state of the machine

- ik_llama.cpp runs as the user service `ik-llama.service` on
  `100.109.224.38:8020` (enabled, user linger on, so it survives logout and
  reboot). Odysseus reaches it at `http://100.109.224.38:8020/v1`.
- Model compatibility measured on the Pi (ik_llama.cpp, 4096 ctx, q8_0 KV):

  | Model | Size | Avg latency | Avg tok/s | Verdict |
  |---|---:|---:|---:|---|
  | Gemma-4-E2B Q4_0 | 2.9 GB | 8.86 s | 9.92 | production |
  | Gemma-4-E4B Q4_K_M | 5.0 GB | 25.80 s | 3.87 | works, slow |
  | Bonsai-27B Q1_0 | 3.6 GB | 158.48 s | 1.29 | runs, too slow and wrong |
  | Qwythos-9B Q4_K | 5.4 GB | - | 2.04 | starved for RAM, unreliable |

- No production LLM services after the reinstall (the old 8020 gemma-3 and
  8030 openset-llm services are gone). The earlier rule still applies if they
  are restored: **never delete gemma-3**.
- Disk: 44 GB free.
- No NPU: LiteRT's `--backend npu` option exists but there is no hardware for it.

## Other Pi-specific engines found (not tested)

| Engine | What it is | Why not tested |
|---|---|---|
| geistlib | BitNet engine | BitNet models only - not the same model |
| bitnet.cpp | Microsoft 1.58-bit | BitNet models only |
| openset-llm | llama.cpp fork with ternary patches | its model (Ternary-Bonsai) differs; measured 84.79 s avg before the reinstall |

Sources: Raspberry Pi news (LiteRT + Gemma), `github.com/mkturkcan/mote`,
`github.com/geisten/geistlib`, `github.com/ikawrakow/ik_llama.cpp`.
