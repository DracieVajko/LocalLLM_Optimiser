# Unsloth Desktop integration

How this tool talks to Unsloth Desktop, what the server actually supports, and
what has been verified on this machine (2026-12-08).

## Connection

| Setting | Value |
|---|---|
| Base URL | `http://127.0.0.1:8888` (the client appends `/v1/...`) |
| Auth | `Authorization: Bearer sk-unsloth-…`; the key is never logged or shown |
| Key source | `unsloth_api_key` setting, then `UNSLOTH_API_KEY` |
| Provider names | `unsloth` (app-owned model), `unsloth-managed` (private headless server) |

Both names are accepted by `--backend` and the WebUI provider selector. The
WebUI settings row writes `unsloth_url` and the masked key.
`docs/superpowers/specs/2026-12-06-unsloth-provider-design.md` is the original
phase-A design; this page is the current, measured reference.

## Endpoints used

| Endpoint | Used for |
|---|---|
| `GET /v1/models` | model list, `loaded` flag, context metadata |
| `GET /v1/props` | the context the server actually serves |
| `POST /v1/chat/completions` | every benchmark, sandbox and compare prompt (streaming) |
| `GET /slots`, `GET /metrics` | diagnostics only, used by the live cancellation check |

`/v1/responses`, `/v1/messages`, `/v1/completions`, `/v1/embeddings` and the
image/audio endpoints exist on the server but are not part of this tool's
workflows: every task is a chat completion, and embeddings are not scored.

## Rules this integration follows

- **`enable_tools: false` on every request.** Unsloth's `studio run` sets a
  server-side default of tools enabled; a chat template can then advertise
  tools or skills inside an otherwise ordinary benchmark prompt. The request
  states the policy explicitly so a server default cannot contaminate a score.
- **`enable_thinking` follows the explicit reasoning mode.** The served GGUF
  template switches reasoning with a boolean `enable_thinking`, and the server
  leaves it on when nothing is sent. `reasoning="off"` (the sandbox default)
  now sends `chat_template_kwargs={"enable_thinking": false}`, matching what LM
  Studio does with the same value; open-ended modes (`default`, `any`) send
  nothing and keep the server default.
- **Unsloth owns loading.** A requested load config is never claimed as
  applied (`loaded_config=None`, verification `UNKNOWN`); `unload_model` is
  refused. `unsloth-managed` is the only mode that starts and stops its own
  server, and it records the exact launch command in the run manifest
  (`launch_command`, plus a `.manifest.json` next to the server log) with
  `--disable-tools`.
- **Thinking cap.** There is no hard thinking cap by default. When a caller
  does set `max_output_tokens` and reasoning consumes all of it, the client
  continues the same analysis with a prefilled assistant turn and a fresh
  answer budget (at least 256 tokens), instead of retrying as a new user turn
  or dropping the generation.
  With `unsloth-managed` there is also a **native** cap: set
  `UNSLOTH_REASONING_BUDGET=<tokens>` and the managed `unsloth run` command
  gets `--reasoning-budget <tokens>` (llama-server enforces it; `-1` is
  unlimited, `0` ends thinking immediately). It is a launch flag, so it
  applies to the whole loaded model, not one request. The bundled
  llama-server advertises it (`--reasoning-budget`, `--reasoning-budget-message`).

### Why the handoff is a prefill

Measured on the loaded Nemotron E4B with a 48-token budget:

| Handoff shape | Result |
|---|---|
| New user turn: "Stop reasoning now…" | 264 reasoning tokens, 4.8 s, then `0.05` |
| Prefilled assistant turn ending `Final answer:` | 10 tokens, 0.3 s, `0.05` |

A new user turn makes a reasoning model start a second reasoning block; ending
the conversation with an assistant turn is a continuation, so the answer is
written directly. If a server rejects or ignores the prefill, the client falls
back to the user-instruction shape.

## Live verification

Two scripts check what unit tests cannot prove:

```bash
python scripts/verify_thinkguard_live.py     # cancellation + thinking handoff
python scripts/verify_prompt_tokens.py       # served prompt == local template
```

A live pytest suite also covers the endpoint itself (opt-in, never loads a
model; the chat check skips unless one is already loaded):

```bash
pytest tests/test_unsloth_live.py -m live_unsloth -v
```

1. **Server-side cancellation.** It opens a streaming request that is asked to
   produce thousands of tokens, reads a few chunks, closes the response, then
   waits for `/slots` to report idle and samples
   `llamacpp:tokens_predicted_total` twice. Measured: 12 chunks read, server
   idle, counter `1124 -> 1124` after 2 s. The server aborts the generation
   instead of finishing it unseen.
2. **Thinking-cap handoff.** A reasoning question with a 48-token budget must
   still return an answer. Measured: `finish_reason=stop`, 58 output tokens in
   total (48 reasoning + 10 answer), content `0.05`.
3. **Prompt tokens.** The chat template is read from `/v1/props`, rendered
   locally with Jinja2, tokenized with `/tokenize`, and compared with the
   `usage.prompt_tokens` of a real completion. Measured with a dated system
   prompt: 53 served vs 53 rendered with thinking (server default), and 51 vs
   51 with `--reasoning off`. Nothing is injected or dropped.
   `scripts/check_unsloth_skills_in_prompt.py` is the weaker companion check:
   it compares token counts with and without the skill catalog present, so a
   match is token-count parity, not proof of identical content.

The checks are manual because they need a live server and a loaded model; they
are not part of `pytest`. A real reasoning loop is not forced live (the
heuristic is unit-tested); what is live-verified is the path a loop cut takes.

## Limits

- The **OpenAI-compatible `/v1` surface** does not accept a load
  configuration: context, KV cache and batching come from the app or from
  `unsloth run` flags.
- The app's **internal Studio API** (same port, `/api/...`) does expose model
  management: `POST /api/inference/load` (a `LoadRequest` with 59 fields:
  `model_path`, `max_seq_length`, `cache_type_kv`, `n_parallel`, `n_batch`,
  `n_ubatch`, `gpu_layers`, `gpu_memory_mode`, `n_cpu_moe`, `tensor_split`,
  `llama_extra_args`, `speculative_type`, `ctx_checkpoints`, `cache_ram`, ...),
  `POST /api/inference/unload`, `GET /api/inference/loaded-models` and
  `GET /api/inference/load-progress`. It is undocumented and belongs to the
  app, so this tool does not drive it by default; `unsloth-managed` uses the
  documented `unsloth run` flags instead. Driving the app's own instance is a
  possible opt-in extension, not a supported path.
- Only one model is served at a time unless "Keep multiple models loaded" is
  enabled in the app.
- `/v1/props` and `/v1/models` both report the served context; the tool trusts
  the reported value and labels a requested config as unverified.
