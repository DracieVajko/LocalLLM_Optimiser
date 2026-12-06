# Unsloth Desktop as an inference provider (phase A) — design

Date: 2026-12-06

## Intent

Use models loaded in Unsloth Desktop for this optimizer's benchmark, sandbox,
quality-lab and AI-compare workflows, so a newly downloaded model (Qwen4-35B-A3B)
can be tested without moving it into LM Studio. Phase B (managed `unsloth run`
per candidate configuration, for a real load-config optimize) is explicitly out
of scope here and gets its own design.

## What is known about Unsloth

- Unsloth Desktop runs a `llama-server` on `http://127.0.0.1:8888` with an
  OpenAI-compatible API (`/v1/chat/completions`, `/v1/models`, `/v1/props`).
- Every request needs `Authorization: Bearer sk-unsloth-…`; keys are created in
  Settings → API and stored only as a hash.
- Models are loaded in the app (or by the `unsloth run` CLI). The REST API has
  no load/unload endpoint.

## Goals

- Add `unsloth` as a selectable provider with URL and API key settings.
- Discover models and chat through the authenticated API.
- Make benchmark/sandbox/quality/AI-compare usable against it.
- Be explicit when a load configuration cannot be applied or verified.

## Non-goals

- Launching or killing Unsloth servers (phase B).
- Changing Unsloth's own model settings or defaults.
- Changing any LM Studio behaviour.
- Pretending a requested load config was applied when Unsloth owns loading.

## Anti-goals

- Reporting `MATCH` for a configuration we never applied.
- Silently unloading the user's model or touching their Unsloth app.
- Sending the API key to logs, reports or the WebUI in clear text.

## Approaches considered

- **A (chosen): inference-only host client.** A new `UnslothClient` implementing
  the host protocol subset with bearer auth; load is a verified no-op, unload is
  refused. Smallest honest step, testable today.
- B: managed `unsloth run` per config. Real optimize, but it fights the app for
  memory and ports; deferred to phase B.
- C: read/write Unsloth's internal `studio.db`. Rejected: undocumented and it
  would mutate another app's state.

## Decisions

- The provider is `unsloth`, and the key comes from the `unsloth_api_key`
  setting or `UNSLOTH_API_KEY`, never hardcoded.
- `load_model` succeeds only when `/v1/models` reports the model as loaded; the
  result carries `loaded_config=None` and an explicit "applied config unknown"
  note, so echo verification is `UNKNOWN`, not `MATCH`.
- `unload_model` is refused; the app owns the model. `ensure_unloaded` reports
  the truth (True only when nothing is loaded).
- Optimize in phase A refuses to start against Unsloth with a clear message
  pointing to phase B.

## Implementation outline

- `lm_optimizer/services/host/unsloth.py` — `UnslothClient` (connect,
  list_models, get_model, health_check, chat_completion, load_model,
  unload_model, ensure_unloaded, close).
- `lm_optimizer/api/schemas.py` + settings defaults/UI — `unsloth_url`,
  `unsloth_api_key` (masked on read), provider option `unsloth`.
- Provider selection used by the CLI and API.
- `tests/test_unsloth_client.py` + settings/provider regression tests with a fake
  transport; no live server required.
- Live check on Qwen4 once the user supplies the key and the model is loaded.

## What is left to the builder

- The exact settings-masking helper and the provider factory location.
- Whether `/v1/props` or `/v1/models` is the cheaper health probe (measure).
- Phase B's launch strategy and port allocation.
