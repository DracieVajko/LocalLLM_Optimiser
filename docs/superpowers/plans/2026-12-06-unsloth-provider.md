# Unsloth Provider (phase A) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Use models loaded in Unsloth Desktop for benchmark, sandbox, quality-lab and AI-compare, without ever pretending we applied a load config or unloading the user's model.

**Architecture:** A new `UnslothClient` talks to Unsloth's authenticated OpenAI-compatible llama-server. It joins the existing provider factory next to `lm-studio`, `ollama` and `llama-cpp`. Loading is a verified no-op (the app owns the model); unloading is refused. A real load-config optimize against Unsloth is phase B and is explicitly refused in phase A.

**Tech Stack:** Python 3.14, httpx, FastAPI/pytest, existing provider settings in SQLite.

**Spec:** `docs/superpowers/specs/2026-12-06-unsloth-provider-design.md`

## Global Constraints

- Never log, return or render `unsloth_api_key` in clear text; GET settings returns `""` for it and PUT skips an empty value (same rule as `api_token`).
- `load_model` succeeds only when `/v1/models` reports the model loaded; its result has `loaded_config=None`, so verification is `UNKNOWN`, never `MATCH`.
- `unload_model` always refuses; `ensure_unloaded` returns True only when nothing is loaded.
- Optimize against Unsloth refuses to start with an explicit message (phase B).
- Do not change LM Studio behaviour or any other provider's path.
- Preserve `results/`, `data/`, `benchmarks/vision/`.
- Local commits only; no push.

## Review Focus

- Wrong or missing key → clear auth error naming Settings → API, never an empty model list. Test in Task 1 `test_wrong_key_is_a_clear_auth_error`.
- Key leakage → the key must not appear in `repr`, logs, model lists or API payloads. Test in Task 1 `test_key_is_not_in_repr_or_models`.
- Model not loaded → actionable failure, not a fake success. Test in Task 1 `test_load_model_requires_loaded_model`.
- Unload → the user's model must survive `unload_model` and `ensure_unloaded`. Test in Task 1 `test_unload_is_refused_and_never_removes_model`.
- Missing server `timings` → metrics stay null, never invented. Test in Task 1 `test_chat_without_timings_keeps_metrics_null`.
- Optimize → must refuse. Test in Task 3 `test_optimize_refuses_unsloth`.

---

### Task 1: UnslothClient

**Files:**
- Create: `lm_optimizer/services/host/unsloth.py`
- Create: `tests/test_unsloth_client.py`

**Interfaces:**
- Consumes: `lm_optimizer.domain.models.ModelIdentity`, `lm_optimizer.services.host.lm_studio.LoadModelResult`, `lm_optimizer.database.repositories.settings_repo`.
- Produces: `UNSLOTH_DEFAULT_URL = "http://127.0.0.1:8888"`; `UnslothClient(base_url=None, api_key=None, timeout=120.0, transport=None)` with `backend_name = "unsloth"` and async methods `connect(echo_probe=True)`, `list_models(force_refresh=False)`, `get_model(model_id)`, `get_loaded_instances()`, `health_check()`, `load_model(model_id, load_config)`, `unload_model(model_id=None, identifier=None)`, `ensure_unloaded(model_id)`, `chat_completion(model, input_text, images=None, temperature=0.7, max_output_tokens=512, top_p=None, top_k=None, min_p=None, presence_penalty=None, reasoning=None, stop_sequences=None, timeout_cap_s=None, retry=True)`, `close()`.

- [ ] **Step 1: Write the failing tests**

```python
def _client(handler):
    transport = httpx.MockTransport(handler)
    return UnslothClient(base_url="http://unsloth.test", api_key="sk-unsloth-test", transport=transport)


def test_wrong_key_is_a_clear_auth_error():
    def handler(request):
        return httpx.Response(401, json={"error": {"message": "Unauthorized"}})
    client = _client(handler)
    with pytest.raises(ConnectionError) as err:
        asyncio.run(client.connect())
    assert "Settings" in str(err.value) and "API" in str(err.value)


def test_key_is_not_in_repr_or_models():
    def handler(request):
        assert request.headers["Authorization"] == "Bearer sk-unsloth-test"
        return httpx.Response(200, json={"data": [{"id": "qwen4", "loaded": True}]})
    client = _client(handler)
    assert "sk-unsloth-test" not in repr(client)
    models = asyncio.run(client.list_models())
    assert [m.id for m in models] == ["qwen4"]
    assert "sk-unsloth-test" not in json.dumps([m.__dict__ for m in models], default=str)


def test_load_model_requires_loaded_model():
    def handler(request):
        return httpx.Response(200, json={"data": [{"id": "qwen4", "loaded": False}]})
    client = _client(handler)
    result = asyncio.run(client.load_model("qwen4", LoadConfiguration(context_length=8192)))
    assert result.success is False
    assert "Unsloth" in (result.error or "")
    assert result.loaded_config is None


def test_unload_is_refused_and_never_removes_model():
    calls = []
    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200, json={"data": [{"id": "qwen4", "loaded": True}]})
    client = _client(handler)
    assert asyncio.run(client.unload_model("qwen4")) is False
    assert asyncio.run(client.ensure_unloaded("qwen4")) is False
    assert not any("unload" in path for path in calls)


def test_chat_without_timings_keeps_metrics_null():
    def handler(request):
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}], "usage": {}})
    client = _client(handler)
    response = asyncio.run(client.chat_completion("qwen4", "hello", max_output_tokens=8))
    assert response["choices"][0]["message"]["content"] == "hi"
    assert response["_stats"] == {}
```

Add `test_chat_maps_llama_server_timings` (handler returns `timings: {"prompt_n": 20, "prompt_ms": 100, "prompt_per_second": 200, "predicted_n": 40, "predicted_ms": 500, "predicted_per_second": 80}` and asserts `_stats == {"tokens_per_second": 80.0, "time_to_first_token_seconds": 0.1, "input_tokens": 20, "total_output_tokens": 40}`) and `test_thinking_channel_is_carried` (`message.reasoning_content` → `thinking_text`).

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_unsloth_client.py -v`
Expected: FAIL with `ModuleNotFoundError` / `UnslothClient` not defined.

- [ ] **Step 3: Implement `UnslothClient` in `lm_optimizer/services/host/unsloth.py`**

Resolve the key in this order: constructor argument, `settings_repo.get("unsloth_api_key", "")`, `os.environ.get("UNSLOTH_API_KEY", "")`. Every request sends `Authorization: Bearer <key>`. `__repr__` shows the base URL and whether a key is set, never the key. `connect()` probes `GET /v1/models`; on 401 raise `ConnectionError("Unsloth rejected the API key (401). Create one in Unsloth: Settings -> API.")`; on other failures raise `ConnectionError` with the base URL. `list_models` parses `data[]` into `ModelIdentity(id, name, context_limit=context_length or max_model_len, size_bytes=size)` and remembers loaded ids. `chat_completion` posts to `/v1/chat/completions` with `messages=[{"role":"user","content":input_text}]` (images become OpenAI image content parts), maps `timings` as in the test, and carries `reasoning_content`/`reasoning` as `thinking_text`. `load_model` returns `LoadModelResult(success=False, error=...)` when the model is not loaded, else `LoadModelResult(success=True, identifier=model_id, loaded_config=None)` and logs a warning that the applied config is unknown. Never call any unload endpoint.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_unsloth_client.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add lm_optimizer/services/host/unsloth.py tests/test_unsloth_client.py
git commit -m "feat(unsloth): inference-only host client"
```

### Task 2: Provider and settings wiring

**Files:**
- Modify: `lm_optimizer/config.py:241-260`
- Modify: `lm_optimizer/api/schemas.py:303-325`
- Modify: `lm_optimizer/database/manager.py:216-218`
- Modify: `lm_optimizer/services/backend_factory.py:17-75`
- Modify: `lm_optimizer/api/routes.py:143-192` and settings GET/PUT at `:1763-1783`
- Modify: `lm_optimizer/cli/main.py:163-221`
- Modify: `lm_optimizer/ui/templates/workspace.html` (provider select + service settings)
- Test: `tests/test_unsloth_provider.py`

**Interfaces:**
- Consumes: `UnslothClient` from Task 1.
- Produces: provider name `unsloth`; settings keys `unsloth_url` and `unsloth_api_key`; `config.unsloth_base_url`.

- [ ] **Step 1: Write the failing tests**

```python
def test_provider_aliases_accept_unsloth():
    assert normalize_provider("unsloth") == "unsloth"
    assert normalize_provider("Unsloth Desktop") == "unsloth"


def test_backend_url_uses_unsloth_setting(monkeypatch):
    monkeypatch.setattr(routes.settings_repo, "get", lambda key, default=None: "http://127.0.0.1:9999" if key == "unsloth_url" else default)
    assert routes.get_backend_url("unsloth") == "http://127.0.0.1:9999"


def test_settings_get_masks_unsloth_key(client):
    payload = client.get("/api/settings").json()
    assert payload["unsloth_api_key"] == ""


def test_settings_put_keeps_stored_key_on_empty(client):
    client.put("/api/settings", json={"unsloth_api_key": ""})
    assert settings_repo.get("unsloth_api_key", "") == "sk-unsloth-kept"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_unsloth_provider.py -v`
Expected: FAIL (`unsloth` unsupported / missing fields).

- [ ] **Step 3: Wire the provider**

- `backend_factory._PROVIDER_ALIASES`: add `"unsloth"`, `"unsloth-desktop"`, `"unsloth_studio"` → `"unsloth"`; allow it in `normalize_provider`; create `UnslothClient(base_url=base_url)` and `await client.connect(echo_probe=echo_probe)`.
- `config.py`: extend the backend Literal with `"unsloth"`, add `unsloth_base_url: str = "http://127.0.0.1:8888"`, include it in the URL validator.
- `SettingsSchema`: add `unsloth_url: str = "http://127.0.0.1:8888"` and `unsloth_api_key: str = ""`.
- `database/manager.py`: default `unsloth_url` to `http://127.0.0.1:8888` and `unsloth_api_key` to `""`.
- `routes.get_backend_url`: return `settings_repo.get("unsloth_url", config.unsloth_base_url)` for `unsloth`.
- Settings GET: `values["unsloth_api_key"] = ""`; PUT: skip `unsloth_api_key` when empty (mirror `api_token`).
- `cli/main.py`: add `"unsloth"` to `_VALID_BACKENDS`; `get_backend_client` returns `UnslothClient(base_url=base_url or config.unsloth_base_url)`.
- Workspace settings UI: add Unsloth URL and API key fields next to the other endpoints and an `unsloth` option in the provider select, using the shared component classes.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_unsloth_provider.py tests/test_settings_api_roundtrip.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "feat(unsloth): provider, settings and UI wiring"
```

### Task 3: Honest load/unload, benchmark context and optimize refusal

**Files:**
- Modify: `lm_optimizer/cli/main.py` (optimize command guard)
- Modify: `lm_optimizer/cli/lab.py` (`_run_sandbox_one` context reporting)
- Test: `tests/test_unsloth_guard.py`

**Interfaces:**
- Consumes: `UnslothClient` and provider `unsloth` from Tasks 1-2.
- Produces: `refuse_optimize_on_unsloth(client) -> str | None` (reason or None) in `lm_optimizer/services/host/unsloth.py`.

- [ ] **Step 1: Write the failing tests**

```python
def test_optimize_refuses_unsloth(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "backend", "unsloth")
    result = runner.invoke(app, ["optimize", "--model", "m"])
    assert result.exit_code == 2
    assert "phase B" in result.output


def test_unsloth_release_keeps_model_loaded():
    # ModelGate.release calls unload_model; UnslothClient must answer False
    # without raising and without calling any unload endpoint.
    ...


def test_benchmark_reports_loaded_context_not_requested():
    # loaded /v1/props context 23552, requested 8192 -> report says 23552 and UNKNOWN verification
    ...
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_unsloth_guard.py -v`
Expected: FAIL (optimize starts, or missing helper).

- [ ] **Step 3: Implement the guards**

- `refuse_optimize_on_unsloth(client)`: returns `"Unsloth support is inference-only in phase A; optimizing load configs there is phase B. Use benchmark or sandbox instead."` when `getattr(client, "backend_name", "") == "unsloth"`, else None.
- In the optimize command, after creating the client, print the reason in red and `raise typer.Exit(2)` when it is not None.
- Benchmark/sandbox: when the backend is Unsloth, read the actual context from `GET /v1/props` (`default_generation_settings.n_ctx` or `n_ctx`) and put it in the result; the config verification is `UNKNOWN` with the note "Unsloth manages loading; the requested load config was not applied".
- Ensure the ModelGate release path tolerates `unload_model → False`: no exception, model stays loaded.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_unsloth_guard.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "feat(unsloth): honest benchmark context and optimize refusal"
```

### Task 4: Documentation and live verification

**Files:**
- Modify: `README.md` (backends / inference section)
- Modify: `docs/CONFIGURATION.md` (settings keys)
- Modify: `docs/EXAMPLE_RESULTS.md` (verification snapshot)

**Interfaces:**
- Consumes: all earlier tasks.

- [ ] **Step 1: Document**

README: Unsloth Desktop is supported as an inference provider (benchmark, sandbox, quality, compare) at `http://127.0.0.1:8888`; the API key comes from Unsloth Settings → API and `UNSLOTH_API_KEY`; load-config optimize is phase B. CONFIGURATION: `unsloth_url`, `unsloth_api_key` (masked), and `provider_override=unsloth`.

- [ ] **Step 2: Live check (only when the key is available)**

Run with `UNSLOTH_API_KEY` set and a model loaded in the app:

```bash
python -m lm_optimizer models --backend unsloth
python -m lm_optimizer benchmark <loaded-model> --backend unsloth --context 4096 --repetitions 1
```

Expected: the loaded model is listed, generation tok/s and TTFT are reported, and the report says the applied context is the one Unsloth reports (`UNKNOWN` verification). If no key is present, record "live check pending: no sk-unsloth key" in `docs/EXAMPLE_RESULTS.md` instead of claiming success.

- [ ] **Step 3: Full suite**

Run: `python -m pytest -q && python -m ruff check lm_optimizer tests --select F401,F811,F821`
Expected: all PASS.

- [ ] **Step 4: Commit**

```bash
git add -A
git commit -m "docs: Unsloth inference provider"
```
