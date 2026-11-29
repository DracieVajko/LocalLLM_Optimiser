# MTP Models List Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a read-only `lab mtp-models` CLI command that lists on-disk models, their built-in MTP capability, existing A/B results, and the exact command to test a chosen model.

**Architecture:** A pure service (`services/mtp_models.py`) collects data from `lms ls --json`, the LM Studio GGUF metadata cache (or its preserved backup), `results/mtp-ab-*.json`, and the optimizer DB. The CLI command renders a Rich table (or JSON) and optionally emits a resolved CLI config for the selected model. No model is loaded and no test is started by this feature.

**Tech Stack:** Python 3.14, Typer, Rich, `lms_cli.run_lms`, sqlite3, pytest.

**Spec:** `docs/superpowers/specs/2026-11-27-mtp-models-design.md`

## Global Constraints

- Read-only: no model loads, no Prism/GPU checks, no network, no LM Studio cache writes.
- `MTP` is `yes` / `no` / `unknown`; never guess when both cache sources are missing.
- Default shows on-disk models only; `--all` includes historical/off-disk models.
- Skip `thinkingmachines/inkling-2-mini` and `nvidia-nemotron-3.5-bolt-74b-a9b` from the default list (local notes).
- The actual A/B remains manual via existing `lab mtp`; this feature only selects.
- Commits require the user's consent.

## Review Focus

- **Live cache missing** — must fall back to `.local-tools/cache-backup-*/gguf-metadata-cache.json`, then report `unknown`, not crash. Test: `test_falls_back_to_backup_cache` and `test_unknown_without_cache` (Task 1).
- **`lms ls` unavailable or bad JSON** — must return a clear error, not a traceback. Test: `test_lms_failure_is_graceful` (Task 1).
- **Valid report with `comparison_valid=False`** — must not present a speedup recommendation. Test: `test_invalid_report_has_no_recommendation` (Task 1).
- **Off-disk MTP model** — must be hidden by default and shown with `--all` without a suggested command. Test: `test_off_disk_model_only_with_all` (Task 2).
- **Config emission** — must pick a DB config with `gpu_ratio`, strip `generation`, and write valid JSON. Test: `test_emit_config_writes_json` (Task 2).

---

### Task 1: `mtp_models` service

**Files:**
- Create: `lm_optimizer/services/mtp_models.py`
- Test: `tests/test_mtp_models.py`

**Interfaces:**
- Consumes: `lms_cli.run_lms(*args) -> tuple[int, str]`; `results/mtp-ab-*.json`; `~/.lmstudio/.internal/gguf-metadata-cache.json`; `.local-tools/cache-backup-*/gguf-metadata-cache.json`; `data/optimizer.db`.
- Produces:
  - `def list_lms_models() -> list[dict]`
  - `def load_mtp_support() -> dict[str, bool]`
  - `def collect_reports() -> dict[str, dict]`
  - `def build_rows(models: list[dict], support: dict[str, bool], reports: dict[str, dict], *, include_all: bool = False) -> list[dict]`
  - `def resolve_config(model_id: str) -> Path | None`

- [ ] **Step 1: Write the failing tests**

```python
def test_falls_back_to_backup_cache(monkeypatch, tmp_path):
    # create .local-tools/cache-backup-20261127/gguf-metadata-cache.json with
    # {"json":{"map":[["C:/m/qwen.gguf",{"metadata":{"supportsMtp": True}}]]}}
    # patch Path.home to tmp_path and ensure the live cache path is absent
    assert load_mtp_support() == {"C:/m/qwen.gguf": True}


def test_unknown_without_cache(monkeypatch, tmp_path):
    # no live cache, no backup
    assert load_mtp_support() == {}


def test_lms_failure_is_graceful(monkeypatch):
    monkeypatch.setattr(lms_cli, "run_lms", lambda *a: (1, "lms failed"))
    assert list_lms_models() == []


def test_invalid_report_has_no_recommendation():
    rows = build_rows(
        [{"modelKey": "m", "path": "p", "sizeBytes": 1}],
        {"p": True},
        {"m": {"comparison_valid": False, "speedup": None}},
    )
    assert rows[0]["recommendation"] == "not tested"


def test_resolve_config_writes_json(tmp_path):
    # monkeypatch DB path to a temp sqlite with one configurations row whose
    # config_json has gpu_ratio and a "generation" key
    p = resolve_config("m")
    assert p is not None and "gpu_ratio" in json.loads(p.read_text())
    assert "generation" not in json.loads(p.read_text())
```

- [ ] **Step 2: Run tests and confirm they fail**

Run: `pytest tests/test_mtp_models.py -q`
Expected: FAIL — module not found.

- [ ] **Step 3: Implement the service**

`list_lms_models`: `code, text = lms_cli.run_lms("ls", "--json")`; return `[]` unless `code == 0`; parse `json.loads(text)`, tolerate dict/list shape.

`load_mtp_support`: check live cache first, then newest `.local-tools/cache-backup-*/gguf-metadata-cache.json`; read `json["json"]["map"]` entries `[path, {"metadata": {"supportsMtp": bool}}]`; return `{}` on any failure.

`collect_reports`: glob `results/mtp-ab-*.json`; key by `model`; keep latest by `created_at`; include `speedup`, `comparison_valid`, `created_at`.

`build_rows`: match model `path` to support keys by exact path or basename; `on_disk=True` for provided models; `mtp = "yes"/"no"/"unknown"`; `recommendation` from a valid report (`speedup > 1` -> `keep MTP on`, `< 1` -> `keep MTP off`, no valid report -> `not tested`); `command` only when `on_disk and mtp == "yes"`, using `lab mtp --model <id> --config <path>` after `resolve_config`, else `--run-id` hint. Skip IDs in the local-note blocklist unless `include_all`.

`resolve_config`: query `configurations.config_json` for the model's runs where the JSON contains `gpu_ratio`, newest first; strip `generation`; write `data/mtp-configs/<safe-model>.json`; return the path or `None`.

- [ ] **Step 4: Run tests and confirm they pass**

Run: `pytest tests/test_mtp_models.py -q`
Expected: PASS (5 tests).

- [ ] **Step 5: Commit (only with consent)**

```bash
git add lm_optimizer/services/mtp_models.py tests/test_mtp_models.py
git commit -m "feat: collect MTP model capability and report data"
```

---

### Task 2: CLI command `lab mtp-models`

**Files:**
- Modify: `lm_optimizer/cli/lab.py` (new command at end)
- Test: `tests/test_cli_mtp_models.py`

**Interfaces:**
- Consumes: Task 1's `list_lms_models`, `load_mtp_support`, `collect_reports`, `build_rows`, `resolve_config`.
- Produces: `@app.command("mtp-models") def mtp_models(...)` in `lab.app`.

- [ ] **Step 1: Write the failing tests**

```python
def test_lists_on_disk_models(monkeypatch, capsys):
    monkeypatch.setattr(lab.mtp_models, "list_lms_models", lambda: [{"modelKey": "m", "path": "p", "sizeBytes": 10}])
    monkeypatch.setattr(lab.mtp_models, "load_mtp_support", lambda: {"p": True})
    monkeypatch.setattr(lab.mtp_models, "collect_reports", lambda: {})
    result = CliRunner().invoke(lab.app, ["mtp-models"])
    assert result.exit_code == 0
    assert "m" in result.output


def test_off_disk_model_only_with_all(monkeypatch):
    # fake build_rows returns a row with on_disk False; default output hides it,
    # with --all it is shown and has no command
    assert CliRunner().invoke(lab.app, ["mtp-models"]).exit_code == 0
    assert CliRunner().invoke(lab.app, ["mtp-models", "--all"]).exit_code == 0
```

- [ ] **Step 2: Run tests and confirm they fail**

Run: `pytest tests/test_cli_mtp_models.py -q`
Expected: FAIL — no such command.

- [ ] **Step 3: Implement the command**

```python
@app.command("mtp-models")
def mtp_models(
    all_models: bool = typer.Option(False, "--all", help="Include historical/off-disk models"),
    as_json: bool = typer.Option(False, "--json", help="Print machine-readable JSON"),
) -> None:
```

Call the Task 1 service functions, build rows, then print either `json.dumps(rows, indent=2)` or a Rich `Table` with the columns from the spec. Errors from `list_lms_models` already degrade to `[]`; print a clear note when no models are found. No model loads, no test starts.

- [ ] **Step 4: Run tests and confirm they pass**

Run: `pytest tests/test_cli_mtp_models.py tests/test_mtp_models.py -q`
Expected: PASS.

- [ ] **Step 5: Verify via CLI help and commit (only with consent)**

Run: `python -m lm_optimizer lab mtp-models --help`
Expected: options `--all`, `--json` visible.

```bash
git add lm_optimizer/cli/lab.py tests/test_cli_mtp_models.py docs/cli/mtp-models.md
git commit -m "feat: add lab mtp-models command"
```

---

### Task 3: Docs and final verification

**Files:**
- Create: `docs/cli/mtp-models.md`
- Modify: `CHANGELOG.md`

- [ ] **Step 1: Write docs**

Document usage, columns, `--all`/`--json`, the MTP `unknown` case, the cache fallback, and that the command never loads a model or starts a test. Add a CHANGELOG entry under Unreleased.

- [ ] **Step 2: Full suite**

Run: `pytest tests lm_optimizer/tests -q`
Expected: all pass (baseline 1870 passed, 2 deselected, 1 warning).

- [ ] **Step 3: Report back**

Summarise files, test results, the actual `lab mtp-models` output on this PC, and remaining risks. Do not commit without consent.
