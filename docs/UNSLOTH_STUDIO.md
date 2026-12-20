# Unsloth Studio - how it works and what can be controlled

Reference for this machine, 2026-12-18. Complements `UNSLOTH_DESKTOP.md`
(which covers the integration in this tool) and `RASPBERRY_PI_ENGINES.md`.

## What it is

Unsloth Studio is a desktop app (Tauri UI) with a Python backend
(`unsloth_cli`) and its **own llama.cpp build**. On this PC the build is
ROCm/HIP:

| Thing | Path |
|---|---|
| CLI | `C:\Users\Randall\.unsloth\studio\bin\unsloth.exe` |
| HIP llama.cpp | `C:\Users\Randall\.unsloth\llama.cpp\build\bin\Release\llama-server.exe` (+ `ggml-hip.dll`, `rocblas.dll`, ...) |
| Backend package | `C:\Users\Randall\.unsloth\studio\unsloth_studio\Lib\site-packages\unsloth_cli` |
| Settings DB | `C:\Users\Randall\.unsloth\studio\studio.db` (`app_settings`, `chat_settings`) |
| Model cache | `D:\AI\Models` (`hugging_face_cache_home`) |
| Server | `http://127.0.0.1:8888` (OpenAI-compatible) |

## Ways to drive it

### 1. CLI

```text
unsloth studio [--api-only] [-H host] [-p port] [--parallel N] [--password ...]
unsloth studio run --model <hf id> [--parallel N] [llama-server flags...]
unsloth chat [model] [--max-seq-length N] [--speculative-type ...] [--llama-extra-arg ...]
unsloth inference <model> <prompt> [same options]
```

`chat` / `inference` options (from `--help`):

- `--max-seq-length` / `--context-length` - context in tokens (0 = model default).
- `--speculative-type` - `auto|mtp|dspark|dflash|ngram|mtp+ngram|off|ngram-simple`.
- `--spec-draft-n-max` - draft depth 1..16 for MTP/DSpark.
- `--llama-extra-arg` - any extra llama-server flag, repeatable.
- `--think` / `--no-think`, `--load-in-4bit`, `--tensor-parallel`.
- `--temperature`, `--top-p`, `--top-k`, `--max-new-tokens`, `--repetition-penalty`, `--system-prompt`.
- `--no-server` - load in-process instead of using a running server.
- `--verbose` - show backend and llama-server logs.

`unsloth studio run` is the documented way to start a headless server and load
one model; unknown flags pass through to llama-server (the app rejects flags it
owns: host/port, API key, parallel slots, model identity).

### 2. OpenAI-compatible API (port 8888)

`GET /v1/models`, `GET /v1/props`, `POST /v1/chat/completions`, `GET /slots`,
`GET /metrics`. The app's internal API on the same port has model management:
`POST /api/inference/load` (59-field `LoadRequest`), `POST /api/inference/unload`,
`GET /api/inference/loaded-models`, `GET /api/inference/load-progress` - see
`UNSLOTH_DESKTOP.md`.

### 3. Settings stored in `studio.db`

Read 2026-12-18 (values, not secrets):

| Key | Value | Meaning |
|---|---|---|
| `chat_settings.speculativeType` | `auto` | speculative mode for chats |
| `chat_settings.gpuMemoryMode` | `auto` | GPU memory placement |
| `openai_api_auto_unload_idle_seconds` | `120` | unload after 2 min idle |
| `openai_api_auto_switch_model` | `true` | switch model when the request names another |
| `openai_api_auto_download_model` | `true` | download a requested model automatically |
| `helper_model_preload_on_startup` | `false` | no helper model at startup |
| `media_auto_unload_idle_seconds` | `60` | unload media models after 1 min |
| `keyless_api_access_scope` | `full` | local API without a key |
| `keyless_api_access_tools` | `true` | tools allowed on keyless API |
| `cors_allow_loopback` | `true` | CORS for localhost |
| `hugging_face_cache_home` | `D:\AI\Models` | model cache |
| `openai_api_auto_switch_overrides` | `{"...Nemotron...": {"custom_context_length": 69248}}` | per-model context |

### 4. What the app passes to llama-server (observed default)

From the child process it started for gemma-4-E4B:

```text
--parallel 1 --flash-attn on --no-context-shift -c 32768
--fit on --fit-target 16384 --load-mode mmap --jinja
--spec-type ngram-mod --spec-ngram-mod-n-match 24 --spec-ngram-mod-n-min 48 --spec-ngram-mod-n-max 64
--reasoning on --chat-template-kwargs {"preserve_thinking": false}
--metrics --slot-save-path ... --alias ... --mmproj ...
```

So the app already uses mmap, flash attention, `--fit` (auto-adjust to memory),
ngram speculation and one parallel slot. `--reasoning on` is why its replies
contained "Thinking Process" even for tasks where thinking was not wanted.

**On this APU the app's `--fit` target is too high.** It plans for ~18 GB while
the 780M has 6.4 GB VRAM, so a load is refused with "the model does not fit at
this context size". Send `gpu_layers: 99` with `gpu_memory_mode: "manual"`
(`--ngl 99` in the helper below): manual placement turns `--fit` off and the
model loads like it does for a direct llama-server run. Measured that way on
gemma-4-E4B (4096 ctx, q8_0 KV, 1 slot): 8/8 tasks, avg 4.66 s, 22.3 tok/s.

`E:\AI\scripts\unsloth-api.py` drives all of this over the HTTP API instead of
the UI: `status`, `models`, `load`/`unload` (with `--ctx`, `--ngl`, `--kv`,
`--spec`, `--parallel`, `--batch`, `--extra-arg`), `overrides` /
`set-override` for the per-model launch settings, and `bench` / `tune` which
load a model, run the shared suite and save the winning settings.

## Recommended settings on this PC (16 GB RAM, Radeon 780M)

| Setting | Value | Why |
|---|---|---|
| Parallel slots | 1 | single user; more slots split the KV cache |
| Context | 8192-16384 | 32k fits but leaves the model little RAM |
| GPU memory mode | auto | `--fit` handles the APU's shared memory |
| Speculative type | auto / ngram-mod | free speedup on code and JSON |
| KV cache | q8_0 when context > 8k | halves the cache (needs flash attention) |
| Auto-unload | 120 s | keeps RAM free between runs |
| Reasoning | off unless asked | avoids burning the output budget on thinking |

Set them in the app UI, or pass them to `unsloth studio run` / `unsloth chat`
(`--max-seq-length`, `--speculative-type`, `--llama-extra-arg -ctk q8_0 ...`).

## Using the same engine outside the app

`E:\AI\scripts\unsloth-server.ps1` runs the HIP llama-server directly, like
LM Studio's server:

```powershell
.\unsloth-server.ps1 start -Model D:\AI\Models\lmstudio-community\gemma-4-E4B-it-GGUF\gemma-4-E4B-it-Q4_K_M.gguf
.\unsloth-server.ps1 start -Model <gguf> -Ctx 16384 -KvQ8
.\unsloth-server.ps1 status   # or: stop / list
```

Defaults: port 8014 (the production 8010-8013 range is not touched),
`-ngl 99 -fa on -t 8 -np 1 --fit on --load-mode mmap --jinja --no-context-shift`,
ngram-mod speculation, no `--mlock`/`--no-mmap`.

## Measured here (4-task suite, gemma-4-E4B)

| Engine | Avg latency | Avg tok/s |
|---|---:|---:|
| Unsloth Studio app-managed (8888) | 8.14 s | 10.15 |
| Unsloth HIP via `unsloth-server.ps1` (8014, ngram-mod, ctx 8192) | 7.27 s | 21.02 |
| Unsloth HIP llama-server directly (8010) | 8.60 s | 7.50 |
| LM Studio app-managed (1234) | 8.59 s | 8.31 |
| Lenswright Vulkan build | 9.69 s | 7.13 |

The app-managed number is not directly comparable to the direct runs: the app
used its own flags (32k context, ngram speculation), the direct runs used
`-c 4096`. The 8014 run used the launcher defaults (`--fit on`, 8k context,
ngram-mod speculation): its `code` task hit 61 tok/s from speculation, which
lifts the average, so compare per-task numbers rather than the average.

## Limits

- No unload endpoint on the `/v1` surface: a model loaded through the OpenAI
  API stays loaded until the idle timeout or the app closes.
- The app owns loading; the `/v1` API does not accept a load configuration.
- `gemma stop` in the mote install (a different app) kills every
  `llama-server` - never use it while Unsloth or the 8010-8013 servers run.
