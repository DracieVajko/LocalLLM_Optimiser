---
name: llmoptimiser
description: Benchmark, optimise and stress-test local LLMs on the user's own hardware - sweep the settings an inference server exposes, keep the fastest configuration that still passes a quality suite, and run sandbox tasks to compare models with real artifacts. Use when tuning local model speed, comparing models, or investigating a slow local LLM.
---

# LLMOptimiser

Measures instead of guessing: it talks to a local inference server (LM Studio,
Unsloth Desktop, Ollama), sweeps what the server actually accepts and keeps the
fastest configuration that still passes a fixed quality suite.

## When to use

- "Make my local model faster", "which settings should I use?".
- "Compare these two models on the same task."
- Investigating slow generation, OOM at long context, or a broken local server.

## Entry points

```bash
lm-optimizer                      # CLI
lm-optimizer-web                  # local web UI (FastAPI backend + static UI)
```

The package is `lm_optimizer`; the web UI lives under `lm_optimizer/ui/static`.

## Tools over MCP

`python -m lm_optimizer agent doctor` checks this computer; `agent integrate <program> --write`
registers the MCP server. Prefer its tools over the command line: see `docs/AI_AGENTS.md`.

## Cautions

- It changes nothing inside the model server by itself, but a sweep loads and
  unloads models many times - the machine will be busy for a while.
- Benchmarks are hardware-specific: never quote a number from another machine.
- A configuration that is fast but fails the quality suite must be reported as
  rejected, not as the winner.

## For agents working in this repository

`AGENTS.md` at the project root has the conventions and the test commands.
