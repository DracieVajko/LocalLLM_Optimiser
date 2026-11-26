# Built-in MTP A/B Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an additive post-winner MTP off/on A/B for models with built-in MTP (Bonsai 2.5 `-mtp`), usable both as an `optimize` tail and as a standalone `lab mtp` command.

**Architecture:** One shared async engine (`services/mtp_ab.py`) loads the winner config twice — MTP off baseline, then MTP on — through the existing authoritative channel (`control_adapter.load_with_channel`: REST by default, CLI when `gpu_ratio` is set), probes generation speed, verifies the applied echo, and returns a JSON-serialisable report. Surface A calls it after the final validation/sandbox/artifact steps behind a normal `--mtp-ab` flag; surface B resolves a stored winner or a user config and calls the same engine. The search space is untouched.

**Tech Stack:** Python 3.14, Typer, pytest, existing `LoadConfiguration`, `LoadModelResult`, `control_adapter`, `lms_cli`, `run_repo`/`config_repo`, Rich console.

**Spec:** `docs/superpowers/specs/2026-11-26-builtin-mtp-ab-design.md`

## Global Constraints

- No draft model is required. Built-in MTP is selected with `speculative_draft_mtp=True`.
- MTP is never a search dimension and never changes the winner, status, or score.
- The load echo is the source of truth. Baseline must echo `speculative_draft_mtp=False`; MTP must echo `True`. Anything else makes `comparison_valid=False` and `speedup=None`.
- One model load at a time. Abort if a foreign model is loaded; unload between probes; stop before the next load if an unload fails.
- Load channel: REST by default; CLI when the winner has `gpu_ratio`. CLI carries `--gpu`, `--context-length`, `--parallel`, and the speculative flags. Flash Attention and batch settings remain REST-only and must be recorded as not applied in CLI mode.
- If a requested `gpu_ratio` is not applied, `comparison_valid=False`.
- Defaults: 3 probe repetitions, 128 output tokens, temperature 0.3. Max-token variants are opt-in.
- Artifacts: `results/mtp-ab-<safe-model>-<run_id-or-timestamp>.json`, schema `1`.
- No quality battery in v1; every report includes `"quality not measured"`.
- `--mtp-ab` is a normal option, not an experimental flag. Do not add a `--mtp-test` alias: that name is already the granular `--mtp-only` mode.
- Unit tests use fake clients/loaders; no real model loads.
- Commits require the user's consent (this repo's git policy is consent-gated).

## Review Focus

1. **Baseline echo still says MTP on** — no speedup claim; `comparison_valid=False`, `speedup=None` (Task 2/3).
2. **Echo omits MTP fields** — report "unverified", not a guessed comparison; `comparison_valid=False` (Task 3).
3. **MTP load fails (Flash Attention / KV conflict)** — baseline preserved, failure reported; `mtp.ok=False`, `error` set, `lab mtp` exit 1 (Task 3/5).
4. **Unload fails between probes** — stop before the next load; exactly one load call (Task 3).
5. **`gpu_ratio` requested but CLI not applied** — comparison invalid with a clear note, never a silent REST-only result (Task 2/3).

---

### Task 1: CLI load carries MTP flags

**Files:**
- Modify: `lm_optimizer/services/host/lms_cli.py:156-176` (`cli_load`)
- Modify: `lm_optimizer/services/control_adapter.py:140-145` (`_run_cli_load`)
- Test: `tests/test_cli_load_mtp.py`

**Interfaces:**
- Consumes: `LoadConfiguration`, `lms_cli.run_lms`, `lms_cli.lms_available`.
- Produces: `cli_load(model_id: str, gpu_ratio: float | str | None = None, context: int | None = None, load_config: LoadConfiguration | None = None) -> tuple[str | None, str]`.
- `control_adapter._run_cli_load(model_id, load_config, gpu_arg)` forwards `load_config`.

- [ ] **Step 1: Write the failing CLI-arg tests**

```python
# tests/test_cli_load_mtp.py
from lm_optimizer.domain.configuration import LoadConfiguration
from lm_optimizer.services.host import lms_cli


def _capture(monkeypatch):
    seen = {}
    def fake_run(*args, **kwargs):
        seen["args"] = list(args)
        return 0, 'Model loaded successfully. identifier "m"'
    monkeypatch.setattr(lms_cli, "run_lms", fake_run)
    monkeypatch.setattr(lms_cli, "lms_available", lambda: True)
    return seen


def test_cli_load_baseline_disables_mtp(monkeypatch):
    seen = _capture(monkeypatch)
    cfg = LoadConfiguration(context_length=8192, parallel=2, speculative_draft_mtp=False)
    ident, err = lms_cli.cli_load("m", "0.5", 8192, load_config=cfg)
    args = seen["args"]
    assert err == ""
    assert ident == "m"
    assert "--gpu" in args and "0.5" in args
    assert "--context-length" in args and "8192" in args
    assert "--parallel" in args and "2" in args
    assert "--no-speculative-draft-mtp" in args
    assert "--speculative-draft-mtp" not in args


def test_cli_load_mtp_variant_flags(monkeypatch):
    seen = _capture(monkeypatch)
    cfg = LoadConfiguration(
        context_length=8192, speculative_draft_mtp=True,
        speculative_draft_max_tokens=3, speculative_draft_min_tokens=1,
        speculative_draft_min_continue_probability=0.5,
    )
    lms_cli.cli_load("m", "max", 8192, load_config=cfg)
    args = seen["args"]
    assert "--speculative-draft-mtp" in args
    assert "--speculative-draft-max-tokens" in args and "3" in args
    assert "--speculative-draft-min-tokens" in args and "1" in args
    assert "--speculative-draft-min-continue-probability" in args and "0.5" in args
    assert "--no-speculative-draft-mtp" not in args


def test_control_adapter_forwards_config(monkeypatch):
    import asyncio
    from lm_optimizer.services import control_adapter

    seen = {}
    def fake_cli(model_id, gpu, ctx, load_config=None):
        seen["cfg"] = load_config
        return "m", ""
    monkeypatch.setattr(control_adapter.lms_cli, "cli_load", fake_cli)
    monkeypatch.setattr(control_adapter.lms_cli, "lms_available", lambda: True)
    cfg = LoadConfiguration(gpu_ratio=0.5, context_length=8192)
    _, channel, _ = asyncio.run(
        control_adapter.load_with_channel(None, "m", cfg, gpu_via_cli=True)
    )
    assert channel == "CLI"
    assert seen["cfg"].gpu_ratio == 0.5
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `pytest tests/test_cli_load_mtp.py -q`
Expected: FAIL — `cli_load() got an unexpected keyword argument 'load_config'`

- [ ] **Step 3: Implement the flags**

- `cli_load`: keep the existing `model_id`, `-y`, `--context-length`, `--gpu`; add `--parallel` when `load_config.parallel is not None`; add the speculative flags only when the corresponding field is not `None`:
  - `speculative_draft_mtp is True` -> `--speculative-draft-mtp`; `False` -> `--no-speculative-draft-mtp`.
  - `speculative_draft_simple is True` -> `--speculative-draft-simple`.
  - `speculative_draft_model` -> `--speculative-draft-model <value>`.
  - `speculative_draft_max_tokens` / `min_tokens` / `min_continue_probability` -> their flags.
- Do not pass Flash Attention or batch flags; the CLI does not support them.
- `_run_cli_load` calls `lms_cli.cli_load(model_id, gpu_arg, load_config.context_length, load_config=load_config)`.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `pytest tests/test_cli_load_mtp.py tests/test_control_adapter.py -q`
Expected: PASS.

- [ ] **Step 5: Commit (only with the user's consent)**

```bash
git add lm_optimizer/services/host/lms_cli.py lm_optimizer/services/control_adapter.py tests/test_cli_load_mtp.py
git commit -m "feat: carry MTP flags through the CLI load channel"
```

---

### Task 2: Shared MTP A/B engine — core measurement

**Files:**
- Create: `lm_optimizer/services/mtp_ab.py`
- Test: `tests/test_mtp_ab.py`

**Interfaces:**
- Consumes: `load_with_channel` from `control_adapter`; `LoadConfiguration`; `LoadModelResult`; `client.chat_completion(...)`; `client.ensure_unloaded(model_id)`; `client.get_loaded_instances()`; `gpu_free_mb()`.
- Produces:
  - `MtpProbe`: `label`, `ok`, `mtp`, `load_channel`, `applied_config`, `samples`, `tok_s_median`, `ttft_ms_median`, `peak_vram_mb`, `echo_mtp`, `load_time_ms`, `error`, `to_dict()`.
  - `MtpAbReport`: `schema=1`, `created_at`, `model`, `run_id`, `config`, `probe`, `baseline`, `mtp`, `max_tokens`, `speedup`, `comparison_valid`, `notes`, `to_dict()`.
  - `async def run_mtp_ab(client, model_id: str, base_cfg: LoadConfiguration, *, context: int | None = None, max_tokens_variants: tuple[int, ...] = (), reps: int = 3, probe_tokens: int = 128) -> MtpAbReport`.

- [ ] **Step 1: Write the failing core tests**

```python
# tests/test_mtp_ab.py
import asyncio
import pytest
from lm_optimizer.domain.configuration import LoadConfiguration
from lm_optimizer.services.host.lm_studio import LoadModelResult
from lm_optimizer.services import mtp_ab
from lm_optimizer.services.mtp_ab import run_mtp_ab


class FakeClient:
    def __init__(self, speeds, loaded=None):
        self.speeds = list(speeds)
        self.loaded = loaded or []
        self.unloads = 0

    async def ensure_unloaded(self, model_id):
        self.unloads += 1
        return True

    async def get_loaded_instances(self):
        return list(self.loaded)

    async def chat_completion(self, **kwargs):
        return {"_stats": {"tokens_per_second": self.speeds.pop(0),
                           "estimated_ttft_ms": 1000.0}}


def _fake_loader(monkeypatch, echoes):
    calls = []
    async def fake(client, model_id, cfg, gpu_via_cli=False):
        calls.append((cfg, gpu_via_cli))
        applied = {"context_length": cfg.context_length,
                   "speculative_draft_mtp": echoes[len(calls) - 1]}
        result = LoadModelResult(success=True, loaded_config=LoadConfiguration(**applied))
        return result, "REST", applied
    monkeypatch.setattr(mtp_ab, "load_with_channel", fake)
    return calls


def test_measures_baseline_and_mtp(monkeypatch):
    calls = _fake_loader(monkeypatch, [False, True])
    client = FakeClient([2.0, 2.0, 2.0, 3.0, 3.0, 3.0])
    report = asyncio.run(run_mtp_ab(
        client, "ternary-bonsai-2.5-27b",
        LoadConfiguration(context_length=8192, flash_attention=True),
    ))
    assert report.baseline.ok is True
    assert report.baseline.echo_mtp is False
    assert report.baseline.tok_s_median == pytest.approx(2.0)
    assert report.mtp.ok is True
    assert report.mtp.echo_mtp is True
    assert report.mtp.tok_s_median == pytest.approx(3.0)
    assert report.speedup == pytest.approx(1.5)
    assert report.comparison_valid is True
    assert calls[0][0].speculative_draft_mtp is False
    assert calls[1][0].speculative_draft_mtp is True
    assert "quality not measured" in report.notes


def test_baseline_echo_keeps_mtp_is_invalid(monkeypatch):
    _fake_loader(monkeypatch, [True, True])
    client = FakeClient([2.0, 2.0, 2.0])
    report = asyncio.run(run_mtp_ab(client, "m", LoadConfiguration(context_length=4096)))
    assert report.comparison_valid is False
    assert report.speedup is None
    assert any("baseline" in note.lower() for note in report.notes)
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `pytest tests/test_mtp_ab.py -q`
Expected: FAIL — `ModuleNotFoundError: lm_optimizer.services.mtp_ab`

- [ ] **Step 3: Implement the engine**

Constants: `PROBE_PROMPT = "Write a detailed paragraph explaining how a refrigerator keeps food cold."`, `PROBE_TEMPERATURE = 0.3`.

Helpers:

```python
def _copy_cfg(base: LoadConfiguration, context: int | None) -> LoadConfiguration
def _with_mtp(cfg: LoadConfiguration, enabled: bool, max_tokens: int | None = None) -> LoadConfiguration
async def _probe(client, model_id: str, reps: int, probe_tokens: int) -> tuple[list[float], list[float]]
async def _applied_config(client, model_id: str, result, applied: dict | None) -> LoadConfiguration | None
async def _load_and_probe(client, model_id, cfg, label, reps, probe_tokens) -> MtpProbe
```

Rules:
- **Host exclusivity** before any load: `get_loaded_instances()`; if any `inst.get("model")` differs from `model_id`, return a report with `comparison_valid=False` and a note; do not load.
- `_copy_cfg` copies `base.to_dict()`, drops `speculative_draft_mtp`, `speculative_draft_simple`, `speculative_draft_model`, `speculative_draft_max_tokens`; keeps min tokens/probability; sets `context_length = context if context is not None else base.context_length`.
- `_with_mtp` sets `speculative_draft_mtp=enabled`, `speculative_draft_simple=None`, `speculative_draft_model=None`; sets `speculative_draft_max_tokens=max_tokens` when given. Both arms clear the classic draft fields.
- `_load_and_probe` calls `load_with_channel(client, model_id, cfg, gpu_via_cli=cfg.gpu_ratio is not None)`; records `load_channel`. On failure returns `MtpProbe(ok=False, error=result.error or "load failed")`. On success resolves the applied config from `result.loaded_config` or the loaded instance (`_applied_config`), stores `applied_config` (dict) and `echo_mtp`, measures VRAM, probes, sets medians, `ok=True` only with at least one speed sample. Always `ensure_unloaded` in `finally`; report an unload failure and a signal the caller can inspect.
- If `cfg.gpu_ratio` is not `None` and the applied config/`applied` dict does not contain the requested ratio, add a note and force `comparison_valid=False`.
- If `load_channel == "CLI"`, add the note `"flash_attention/batch settings are REST-only and were not applied"`.
- `run_mtp_ab` unloads first, measures baseline, then MTP on; `comparison_valid` requires both `ok`, baseline `echo_mtp is False`, MTP `echo_mtp is True`, both medians `> 0`, and the channel/ratio checks above. `speedup` only when valid.
- `notes` starts with `"quality not measured"`.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `pytest tests/test_mtp_ab.py -q`
Expected: PASS (2 tests)

- [ ] **Step 5: Commit (only with the user's consent)**

```bash
git add lm_optimizer/services/mtp_ab.py tests/test_mtp_ab.py
git commit -m "feat: add built-in MTP A/B engine"
```

---

### Task 3: MTP engine — failure, echo, and max-token variants

**Files:**
- Modify: `lm_optimizer/services/mtp_ab.py`
- Test: `tests/test_mtp_ab.py`

**Interfaces:**
- Consumes: Task 2's `run_mtp_ab`, `MtpProbe`, `MtpAbReport`.
- Produces: the same public API; `max_tokens` populated; failure/echo/reload behaviour pinned.

- [ ] **Step 1: Write the failing edge-case tests**

```python
def test_mtp_load_failure_records_error(monkeypatch):
    # fake loader succeeds on call 1, returns LoadModelResult(success=False, error="boom") on call 2
    report = asyncio.run(run_mtp_ab(client, "m", LoadConfiguration(context_length=4096)))
    assert report.baseline.ok is True
    assert report.mtp.ok is False
    assert report.mtp.error == "boom"
    assert report.speedup is None
    assert report.comparison_valid is False


def test_unload_failure_stops_before_next_load(monkeypatch):
    # ensure_unloaded returns False after the baseline
    report = asyncio.run(run_mtp_ab(client, "m", LoadConfiguration(context_length=4096)))
    assert len(load_calls) == 1
    assert report.mtp is None or report.mtp.ok is False
    assert any("unload" in note.lower() for note in report.notes)


def test_max_token_variants_add_probes(monkeypatch):
    calls = _fake_loader(monkeypatch, [False, True, True])
    report = asyncio.run(run_mtp_ab(
        client, "m", LoadConfiguration(context_length=4096), max_tokens_variants=(3, 8),
    ))
    assert [p.label for p in report.max_tokens] == ["mtp_max_3", "mtp_max_8"]
    assert [p.echo_mtp for p in report.max_tokens] == [True, True]
    assert calls[2][0].speculative_draft_max_tokens == 3
    assert calls[3][0].speculative_draft_max_tokens == 8


def test_echo_without_mtp_field_is_invalid(monkeypatch):
    _fake_loader(monkeypatch, [None, None])
    report = asyncio.run(run_mtp_ab(client, "m", LoadConfiguration(context_length=4096)))
    assert report.comparison_valid is False
    assert report.speedup is None
    assert any("echo" in note.lower() for note in report.notes)


def test_report_round_trips_through_json(monkeypatch):
    _fake_loader(monkeypatch, [False, True])
    report = asyncio.run(run_mtp_ab(client, "m", LoadConfiguration(context_length=4096)))
    payload = json.loads(json.dumps(report.to_dict()))
    assert payload["schema"] == 1
    assert payload["comparison_valid"] is True
    assert payload["baseline"]["tok_s_median"] == 2.0
    assert payload["mtp"]["tok_s_median"] == 3.0


def test_gpu_ratio_not_applied_is_invalid(monkeypatch):
    # fake loader returns applied without gpu_ratio while cfg.gpu_ratio == 0.5
    report = asyncio.run(run_mtp_ab(
        client, "m", LoadConfiguration(context_length=4096, gpu_ratio=0.5),
    ))
    assert report.comparison_valid is False
    assert report.speedup is None
    assert any("gpu_ratio" in note for note in report.notes)


def test_foreign_model_aborts_without_load(monkeypatch):
    client = FakeClient([2.0], loaded=[{"model": "someone-elses-model"}])
    calls = _fake_loader(monkeypatch, [False, True])
    report = asyncio.run(run_mtp_ab(client, "m", LoadConfiguration(context_length=4096)))
    assert calls == []
    assert report.comparison_valid is False
    assert any("foreign" in note.lower() or "loaded" in note.lower() for note in report.notes)
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `pytest tests/test_mtp_ab.py -q`
Expected: FAIL on the new tests.

- [ ] **Step 3: Implement the edge cases**

- Any load failure records `MtpProbe(ok=False, error=...)` and stops further variants for that arm; a baseline failure returns a report with `mtp=None`.
- After each probe, `ensure_unloaded`; if it returns `False`, append a note, set `comparison_valid=False`, and do not load the next variant.
- `max_tokens` variants use `_with_mtp(..., max_tokens=n)` and labels `mtp_max_<n>`.
- If the applied echo is missing or its `speculative_draft_mtp` is `None`, add `"applied MTP state not reported by the echo"` and never treat it as off/on.
- `to_dict()` serialises nested probes and keeps the stable spec keys.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `pytest tests/test_mtp_ab.py -q`
Expected: PASS (all tests)

- [ ] **Step 5: Commit (only with the user's consent)**

```bash
git add lm_optimizer/services/mtp_ab.py tests/test_mtp_ab.py
git commit -m "test: cover MTP load, echo and variant failures"
```

---

### Task 4: Surface A — `optimize --mtp-ab` tail

**Files:**
- Modify: `lm_optimizer/cli/main.py` (option near `enable_speculative`; preflight return; advanced dict)
- Modify: `lm_optimizer/services/advanced_settings.py` (property after `mtp_test`)
- Modify: `lm_optimizer/services/orchestration/optimizer.py` (`benchmark_params`, `_run_mtp_ab`, end-of-run hook)
- Test: `tests/test_optimizer_mtp_tail.py`

**Interfaces:**
- Consumes: Task 2's `run_mtp_ab`, `MtpAbReport`.
- Produces: CLI option `--mtp-ab`; `AdvancedSettings.mtp_ab`; `AdaptiveOptimizer._run_mtp_ab(winner)`; `run.benchmark_params["mtp_ab"]`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_optimizer_mtp_tail.py
import asyncio
import pytest
from unittest.mock import MagicMock
from lm_optimizer.domain.configuration import LoadConfiguration
from lm_optimizer.domain.enums import ConfigurationStatus
from lm_optimizer.domain.model import ModelIdentity
from lm_optimizer.domain.run import ConfigurationResult, OptimizationRun
from lm_optimizer.services.orchestration.optimizer import AdaptiveOptimizer, OptimizationState
from lm_optimizer.services.mtp_ab import MtpAbReport, MtpProbe


@pytest.fixture(autouse=True)
def _no_db_writes(monkeypatch):
    monkeypatch.setattr(
        "lm_optimizer.services.orchestration.optimizer.run_repo.save",
        lambda run: str(run.id),
    )


def _optimizer():
    run = OptimizationRun(model=ModelIdentity(id="ternary-bonsai-2.5-27b", name="Bonsai"))
    run.benchmark_params = {"mtp_ab": True}
    opt = AdaptiveOptimizer.__new__(AdaptiveOptimizer)
    opt.client = MagicMock()
    opt.state = OptimizationState(run=run, search_space=MagicMock())
    opt._log_event = lambda *a, **k: None
    opt._checkpoint = lambda *a, **k: None
    return opt


def _winner():
    return ConfigurationResult(
        config=LoadConfiguration(context_length=8192, flash_attention=True),
        context_length=8192,
        status=ConfigurationStatus.PASSED,
        score=0.9,
    )


def test_tail_persists_report_and_artifact(monkeypatch, tmp_path):
    report = MtpAbReport(model="ternary-bonsai-2.5-27b",
                         baseline=MtpProbe("baseline", True, False),
                         mtp=MtpProbe("mtp", True, True),
                         speedup=1.2, comparison_valid=True)
    async def fake_run(*a, **k):
        return report
    monkeypatch.setattr("lm_optimizer.services.mtp_ab.run_mtp_ab", fake_run)
    opt = _optimizer()
    asyncio.run(opt._run_mtp_ab(_winner(), results_dir=tmp_path))
    assert opt.state.run.benchmark_params["mtp_ab"]["speedup"] == 1.2
    assert list(tmp_path.glob("mtp-ab-*.json"))


def test_tail_failure_does_not_change_status(monkeypatch, tmp_path):
    async def boom(*a, **k):
        raise RuntimeError("load exploded")
    monkeypatch.setattr("lm_optimizer.services.mtp_ab.run_mtp_ab", boom)
    opt = _optimizer()
    before = opt.state.run.status
    asyncio.run(opt._run_mtp_ab(_winner(), results_dir=tmp_path))
    assert opt.state.run.status == before
    assert "load exploded" in opt.state.run.benchmark_params["mtp_ab"]["error"]


def test_advanced_settings_mtp_ab_property():
    from lm_optimizer.services.advanced_settings import AdvancedSettings
    assert AdvancedSettings({"mtp_ab": True}).mtp_ab is True
    assert AdvancedSettings({}).mtp_ab is False
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `pytest tests/test_optimizer_mtp_tail.py -q`
Expected: FAIL — `_run_mtp_ab` / `mtp_ab` property missing.

- [ ] **Step 3: Implement surface A**

- `advanced_settings.py`: add `@property def mtp_ab(self) -> bool: return bool(self.get("mtp_ab", False))`.
- `main.py`: add `mtp_ab: bool = typer.Option(False, "--mtp-ab", help="Post-winner built-in MTP off/on A/B (additive; not searched)")`; add `"mtp_ab": bool(mtp_ab)` to `_preflight_optimize`; add `advanced["mtp_ab"] = bool(mtp_ab)` next to `advanced["mtp_test"]`. Do not register `--mtp-test`.
- `optimizer.py`:
  - Add `"mtp_ab": bool(advanced_settings.get("mtp_ab", False))` to the `benchmark_params` dict in `prepare_run` (near `"skip_phases": final_skips`).
  - Add `_run_mtp_ab(self, winner: ConfigurationResult, *, results_dir: Path | None = None) -> None`: import `run_mtp_ab` inside; call with `self.client`, `self.state.run.model.id`, `winner.config`, `context=winner.context_length`; replace `self.state.run.benchmark_params["mtp_ab"]` with `report.to_dict()`; save the run; write `results/mtp-ab-<safe>-<run_id>.json` (default `Path("results")`); log `MTP_AB`; on exception store `{"error": str(exc)}` and log a warning; never change `run.status`.
  - At the end of `_run_phase_ab`, after the final sandbox and artifact test blocks:

```python
if self.state.best_config and (self.state.run.benchmark_params or {}).get("mtp_ab") is True:
    await self._run_mtp_ab(self.state.best_config)
```

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `pytest tests/test_optimizer_mtp_tail.py tests/test_experimental_optins.py -q`
Expected: PASS; the existing experimental tests are unchanged.

- [ ] **Step 5: Commit (only with the user's consent)**

```bash
git add lm_optimizer/cli/main.py lm_optimizer/services/advanced_settings.py \
  lm_optimizer/services/orchestration/optimizer.py tests/test_optimizer_mtp_tail.py
git commit -m "feat: add post-winner MTP A/B tail"
```

---

### Task 5: Surface B — `lab mtp` command

**Files:**
- Modify: `lm_optimizer/cli/lab.py`
- Test: `tests/test_cli_lab_mtp.py`
- Docs: `docs/cli/mtp-ab.md`, `CHANGELOG.md`

**Interfaces:**
- Consumes: Task 2's `run_mtp_ab`, `MtpAbReport`; `run_repo.get(run_id)` -> `OptimizationRun.get_best_config()`; `LoadConfiguration`.
- Produces: `lm_optimizer lab mtp` with `--run-id`, `--model`, `--config`, `--context`, `--max-tokens`, `--reps`, `--probe-tokens`, `--output`, `--json`.

- [ ] **Step 1: Write the failing CLI tests**

```python
# tests/test_cli_lab_mtp.py
import json
from types import SimpleNamespace
from typer.testing import CliRunner
from lm_optimizer.cli import lab
from lm_optimizer.domain.configuration import LoadConfiguration
from lm_optimizer.services.mtp_ab import MtpAbReport, MtpProbe


class _FakeClient:
    async def connect(self):
        return None

    async def close(self):
        return None


def _report(valid=True):
    return MtpAbReport(
        model="ternary-bonsai-2.5-27b",
        baseline=MtpProbe("baseline", True, False),
        mtp=MtpProbe("mtp", True, True),
        speedup=1.2,
        comparison_valid=valid,
    )


def _patch_winner(monkeypatch):
    winner = SimpleNamespace(
        config=LoadConfiguration(context_length=8192), context_length=8192
    )
    run = SimpleNamespace(
        model=SimpleNamespace(id="ternary-bonsai-2.5-27b"),
        get_best_config=lambda: winner,
    )
    monkeypatch.setattr(lab, "run_repo", SimpleNamespace(get=lambda rid: run))
    monkeypatch.setattr(lab, "_client", lambda: _FakeClient())
    return run


def test_lab_mtp_requires_run_id_or_config():
    result = CliRunner().invoke(lab.app, ["mtp"])
    assert result.exit_code == 2
    assert "--run-id" in result.output and "--config" in result.output


def test_lab_mtp_run_id_resolves_winner(monkeypatch, tmp_path):
    _patch_winner(monkeypatch)
    async def fake_run(*a, **k):
        return _report(True)
    monkeypatch.setattr(lab, "run_mtp_ab", fake_run)
    out = tmp_path / "out.json"
    result = CliRunner().invoke(
        lab.app, ["mtp", "--run-id", "r", "--output", str(out)]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(out.read_text())["model"] == "ternary-bonsai-2.5-27b"


def test_lab_mtp_invalid_comparison_exits_1(monkeypatch, tmp_path):
    _patch_winner(monkeypatch)
    async def fake_run(*a, **k):
        return _report(False)
    monkeypatch.setattr(lab, "run_mtp_ab", fake_run)
    result = CliRunner().invoke(
        lab.app, ["mtp", "--run-id", "r", "--output", str(tmp_path / "out.json")]
    )
    assert result.exit_code == 1


def test_lab_mtp_config_requires_model(tmp_path):
    cfg = tmp_path / "cfg.json"
    cfg.write_text('{"context_length": 4096}')
    result = CliRunner().invoke(lab.app, ["mtp", "--config", str(cfg)])
    assert result.exit_code == 2
    assert "--model" in result.output
```

The command must import `run_mtp_ab` at module level so `monkeypatch.setattr(lab, "run_mtp_ab", ...)` works.

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `pytest tests/test_cli_lab_mtp.py -q`
Expected: FAIL — no `mtp` command.

- [ ] **Step 3: Implement the command**

- Add `@app.command("mtp")` in `lab.py`.
- Exactly one of `--run-id` / `--config`; otherwise print a clear error and raise `typer.Exit(2)`.
- `--run-id`: `run = run_repo.get(run_id)`; `winner = run.get_best_config()`; error with guidance if missing; model = `--model` or `run.model.id`; base config = `winner.config`; context = `--context` or `winner.context_length`.
- `--config`: require `--model`; parse JSON into `LoadConfiguration` using only known fields; context = `--context` or `config.context_length`; if both missing, exit 2.
- Parse `--max-tokens` as a comma-separated tuple of ints; default empty.
- `asyncio.run` a coroutine that `await client.connect()`, calls `run_mtp_ab`, always `await client.close()` in `finally`.
- Write `report.to_dict()` to `--output` or `results/mtp-ab-<safe>-<timestamp>.json`; print a Rich table of baseline/MTP/variants and speedup unless `--json`.
- Exit `1` when `report.comparison_valid` is false or a probe failed; `0` otherwise.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `pytest tests/test_cli_lab_mtp.py tests/test_mtp_ab.py -q`
Expected: PASS.

- [ ] **Step 5: Document and commit (only with the user's consent)**

Add `docs/cli/mtp-ab.md` (usage, channel/echo semantics, exit codes) and a `CHANGELOG.md` entry. Then:

```bash
git add lm_optimizer/cli/lab.py tests/test_cli_lab_mtp.py docs/cli/mtp-ab.md CHANGELOG.md
git commit -m "feat: add lab mtp command"
```

---

### Task 6: Verification and Bonsai run

**Files:**
- No production files.
- Verification only.

- [ ] **Step 1: Run the targeted suites**

Run: `pytest tests/test_cli_load_mtp.py tests/test_mtp_ab.py tests/test_optimizer_mtp_tail.py tests/test_cli_lab_mtp.py tests/test_experimental_optins.py -q`
Expected: PASS.

- [ ] **Step 2: Wait for the model queue to be idle**

Run: `lms ps` and the orchestrator log tail. Expected: no loaded model, no `lm_optimizer` child running.

- [ ] **Step 3: Run the real Bonsai A/B**

Run: `python -m lm_optimizer lab mtp --run-id <bonsai-run-id> --output results/mtp-ab-bonsai.json`
Expected: baseline and MTP probes both `ok`; `comparison_valid` is true only if the echo proves baseline off and MTP on; report has a speedup or an honest invalid/load-failure reason.

- [ ] **Step 4: Full suite after the queue is idle**

Run: `pytest tests lm_optimizer/tests -q`
Expected: all pass (the last known baseline was 1851 passed, 2 deselected; report the new count).

- [ ] **Step 5: Report back**

Summarise: files changed, targeted/full test results, the Bonsai A/B numbers, and any invalid-comparison reason. Do not commit without the user's consent.
