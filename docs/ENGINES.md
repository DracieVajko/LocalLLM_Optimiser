# Engines - every backend the optimiser can test

The optimiser talks to inference engines through one of two families:

| Family | Backends | How it is driven |
|---|---|---|
| OpenAI-compatible | `strata`, `polystrata`, `basalt`, `maya`, `mote`, `ik-llama`, `litert`, `colibri`, `openset`, `vllm`, `sglang` | `OpenAICompatClient`: `/v1/models`, `/v1/chat/completions` |
| Native clients | `lm-studio`, `ollama`, `llama-cpp`, `unsloth`, `unsloth-managed` | their own clients (existing behaviour) |

The registry lives in `lm_optimizer/engines.py` (`ENGINE_PRESETS`). Selecting an
engine is the same as selecting any backend:

```powershell
python -m lm_optimizer optimize --backend strata --base-url http://127.0.0.1:8000
python -m lm_optimizer optimize --backend ik-llama --base-url http://100.109.224.38:8020
python -m lm_optimizer optimize --backend mote --base-url http://127.0.0.1:8090
```

Unset `--base-url` uses the preset default (shown in the table below); engines
without a documented default port (the Strata family) require it.

## Default endpoints

| Engine | Default endpoint | Notes |
|---|---|---|
| `strata` | - | Strata engine; pass `--base-url` |
| `polystrata` | - | Strata family installer for MoE models; pass `--base-url` |
| `basalt` | - | Strata family; pass `--base-url` |
| `maya` | - | Strata family; pass `--base-url` |
| `mote` | `http://127.0.0.1:8090` | A76-tuned llama.cpp + MTP head (Raspberry Pi 5) |
| `ik-llama` | `http://127.0.0.1:8092` | CPU-optimised llama.cpp fork; needs `--jinja` for chat templates |
| `litert` | `http://127.0.0.1:9379` | `litert lm serve` |
| `colibri` | `http://127.0.0.1:8000` | `openai_server.py`; needs a Colibri model directory |
| `openset` | `http://127.0.0.1:8080` | openset-llm fork (ternary models) |
| `vllm` | `http://127.0.0.1:8000` | vLLM OpenAI server |
| `sglang` | `http://127.0.0.1:30000` | SGLang OpenAI server |

## What can be changed

Everything the engine accepts can be reached, in three layers:

1. **Request body** - `ENGINE_EXTRA_BODY` (JSON) is merged into every
   chat-completions request, so any sampling knob, `chat_template_kwargs`,
   `reasoning_effort`, grammar, ... can be set:

   ```powershell
   $env:ENGINE_EXTRA_BODY = '{"chat_template_kwargs":{"enable_thinking":false},"top_k":40}'
   ```

2. **Engine command line** - `ENGINE_COMMAND` (JSON list, `{model}` is replaced
   by the model id) lets the optimiser start the engine itself; `ENGINE_EXTRA_ARGS`
   (JSON list) is appended verbatim. Without `ENGINE_COMMAND` the server is
   treated as externally managed: loading is a verified no-op and unloading is
   refused.

   ```powershell
   $env:ENGINE_COMMAND = '["C:\\...\\llama-server.exe","--model","{model}"]'
   $env:ENGINE_EXTRA_ARGS = '["--threads","8","--flash-attn","on"]'
   ```

3. **LoadConfiguration.extra_args** - the per-run escape hatch for the
   llama.cpp family (`llama-cpp`, `mote`, `ik-llama`, `openset`): arbitrary
   `llama-server` flags are appended after the modelled ones, so an explicit
   flag wins.

The optimiser never kills an engine it did not start, and never claims a load
configuration it did not apply (`loaded_config=None` for externally managed
servers).

## Testing an engine

```powershell
# 1. engine running (examples)
#    Pi:  systemctl --user start ik-llama   (ik_llama.cpp on 8020)
#    PC:  llama-server -m model.gguf --port 8092 --jinja

# 2. one-shot probe of every configured engine endpoint
python E:\AI\scripts\test-llm-engines.py --probe

# 3. the optimiser against it
python -m lm_optimizer optimize --backend ik-llama --base-url http://127.0.0.1:8092
```

`docs/RASPBERRY_PI_ENGINES.md` has the measured Pi results (ik_llama.cpp won
over llama.cpp, mote and LiteRT-LM on Gemma-4-E2B).
