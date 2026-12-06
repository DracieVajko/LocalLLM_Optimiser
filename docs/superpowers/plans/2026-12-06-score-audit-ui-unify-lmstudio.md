# Score Audit, WebUI Unification and LM Studio Defaults Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Audit every stored sandbox score against real outputs, then show trustworthy ladder/quality evidence in a consistent WebUI, then write the audited best speed settings and a sane context into LM Studio.

**Architecture:** Phase 1 is a read-only evidence join over `results/sandbox_runs.jsonl` and artefact workdirs, producing a report and code fixes only for proven bugs. Phase 2 adds a structured ladder API over the existing result files and renders it in the reference WebUI while extracting shared component CSS. Phase 3 uses `lab save-default --context` with dry-run, backups, and only installed models whose winner the audit did not discredit.

**Tech Stack:** Python 3.14, FastAPI/pytest, plain HTML/CSS/JS in `lm_optimizer/ui`, LM Studio per-model defaults JSON.

**Spec:** `docs/superpowers/specs/2026-12-06-score-audit-ui-unify-lmstudio-design.md`

## Global Constraints

- Preserve `results/`, `data/`, `benchmarks/vision/` and committed benchmark artefacts; do not rewrite historical score rows.
- No new sandbox measurement runs in the audit phase.
- WebUI layout claims must be checked in a full-size browser at 1440x900 and 390x844, never in the OpenCode side panel.
- Ladder is read-only; the header **New run** button remains the only place that starts measurements.
- LM Studio writes: dry-run first, keep automatic backups, scope to installed LM Studio chat models only.
- No git commit or push without explicit user consent.

## Review Focus

- High score with pruned/empty/no viewable artefact → must be failed with no headline score; pinned in Task 1 `test_high_score_pruned_artifact_is_flagged`.
- `not_measured` row carrying 0.0 → must never be read as a quality score; pinned in Task 1 `test_not_measured_zero_is_flagged`.
- Ladder sources disagree → `ladder_contexts.md` wins for chosen context, JSON supplies rungs; pinned in Task 3 `test_ladder_prefers_markdown_chosen_context`.
- Recall FAIL at rung N → context capped below N (Qwythos → 32768); pinned in Task 3 `test_ladder_recall_failure_caps_context`.
- Personal winner overwrite → confirmation required, disabled when no winner; pinned in Task 6 `test_personal_winner_button_has_confirm_and_disabled_state`.

---

### Task 1: Evidence audit tool and report

**Files:**
- Create: `tools/audit_sandbox_scores.py`
- Create: `tests/test_score_audit.py`
- Create: `docs/audits/score-audit-2026-12-06.md` (generated output)

**Interfaces:**
- Consumes: `sandbox_history.list_runs(1000)`, artefact workdirs, `SCORING_VERSION`, current UI verdict rules.
- Produces: `scan(rows, artifacts_root) -> list[Finding]`; `write_report(findings, path) -> Path`; `Finding` has `model, task, ts, score_kind, issue, action, evidence`.

- [ ] **Step 1: Write the failing tests**

```python
def test_high_score_pruned_artifact_is_flagged(tmp_path):
    rows = [{"model": "m", "task": "email_write", "ts": "2026-01-01",
             "status": "measured", "final_success": True, "final_score": 1.0,
             "artifacts": [], "artifacts_missing": ["email.txt"], "workdir": str(tmp_path)}]
    findings = scan(rows, tmp_path)
    assert any(f.issue == "pruned_but_scored" for f in findings)


def test_not_measured_zero_is_flagged(tmp_path):
    rows = [{"model": "m", "task": "vision_describe", "ts": "2026-01-01",
             "status": "not_measured", "final_score": 0.0,
             "artifacts": [], "workdir": str(tmp_path)}]
    findings = scan(rows, tmp_path)
    assert any(f.issue == "not_measured_zero" for f in findings)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_score_audit.py -v`
Expected: FAIL with `scan not defined`.

- [ ] **Step 3: Implement `scan` and `write_report`**

`scan` applies the API/UI verdict rules (`measured` + `final_success` + non-empty viewable artefact; pruned/empty = failed; `not_measured` → no score), checks both `final_score` and `penalized_score`, and emits findings for: `pruned_but_scored`, `not_measured_zero`, `zero_with_all_checks_passing`, `critical_on_pass`, `repair_penalty_mismatch`, `high_outlier_unviewable`, `low_outlier_substantive_output`. `write_report` writes a Markdown table plus a short findings list and never writes to `results/`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_score_audit.py -v`
Expected: PASS.

- [ ] **Step 5: Generate the real report and commit**

Run: `python tools/audit_sandbox_scores.py --report docs/audits/score-audit-2026-12-06.md`
Expected: report exists and lists real flagged rows.
Commit: `git add tools/audit_sandbox_scores.py tests/test_score_audit.py docs/audits/score-audit-2026-12-06.md && git commit -m "audit: cross-check sandbox scores against outputs"`

### Task 2: Fix only proven scoring bugs from the audit

**Files:**
- Modify: the file named by each audit finding with `action: code_fix` (candidates: `lm_optimizer/api/routes.py`, `lm_optimizer/ui/static/js/reference-api.js`, `lm_optimizer/services/sandbox_runner.py`)
- Modify: `tests/test_score_audit.py`

**Interfaces:**
- Consumes: `Finding` list from Task 1.
- Produces: regression tests proving each fixed bug; no historical row changed.

- [ ] **Step 1: For every finding with `action: code_fix`, add a failing regression test**

Test name pattern: `test_audit_fix_<issue>`. Assert the exact corrected verdict/score for that finding's evidence. If the audit produced no `code_fix` findings, skip this task and record "no code fixes required" in the final report.

- [ ] **Step 2: Run those tests to verify they fail**

Run: `pytest tests/test_score_audit.py -v -k audit_fix`
Expected: FAIL for each finding.

- [ ] **Step 3: Implement the minimal fix in the named file**

Change only the verdict/score derivation that the finding proves wrong; do not edit `results/sandbox_runs.jsonl`.

- [ ] **Step 4: Run the regression tests and the full suite**

Run: `pytest tests/test_score_audit.py -v -k audit_fix && pytest -q`
Expected: all PASS.

- [ ] **Step 5: Commit**

Commit: `git commit -am "fix: audited sandbox verdict/score derivation"`

### Task 3: Structured ladder API

**Files:**
- Modify: `lm_optimizer/api/routes.py` near `lab_sandbox_tasks` (about line 3372)
- Create: `tests/test_ladder_api.py`

**Interfaces:**
- Consumes: `results/ladder_contexts.md`, `ladder_picks.json`, `context-explorer-*.json`, `sandbox_history.list_runs`, DB runs via `run_repo`.
- Produces: `GET /api/lab/ladder -> {"models": [LadderModel]}` where `LadderModel` has `model, chosen_ctx, peak_tok_s, chosen_tok_s, loss_pct, source, rungs[{ctx,tok_s,status}], recall{status,rung}, stable{tok_s,quality,run_id}, raw_fastest{tok_s,note}`.

- [ ] **Step 1: Write failing API tests**

```python
def test_ladder_prefers_markdown_chosen_context(client, monkeypatch, tmp_path):
    # fixture writes ladder_contexts.md chosen=131072 and ladder_picks.json chosen=65536
    r = client.get("/api/lab/ladder")
    assert r.json()["models"][0]["chosen_ctx"] == 131072


def test_ladder_recall_failure_caps_context(client, monkeypatch, tmp_path):
    # fixture: rungs through 131072, recall FAIL at 65536
    r = client.get("/api/lab/ladder")
    assert r.json()["models"][0]["chosen_ctx"] == 32768


def test_ladder_untested_recall_is_warning_not_cap(client, monkeypatch, tmp_path):
    r = client.get("/api/lab/ladder")
    assert r.json()["models"][0]["recall"]["status"] == "untested"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_ladder_api.py -v`
Expected: FAIL with 404.

- [ ] **Step 3: Implement the endpoint**

Parse the newest `ladder_contexts.md` row for `chosen_ctx`/`peak`/`loss`; use `ladder_picks.json` only as historical fallback; read rung values from `context-explorer-*.json`. Apply recall cap: explicit PASS creates a cap; FAIL at rung N caps at the largest rung below N; no recall evidence leaves context unchanged and sets `recall.status = "untested"`. Add `stable` from the newest DB run with `best_config_id`, `raw_fastest` from `speed_floor.fastest_tok_s` with note `quality N/A` when applicable.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_ladder_api.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

Commit: `git add lm_optimizer/api/routes.py tests/test_ladder_api.py && git commit -m "feat: ladder evidence API"`

### Task 4: Read-only Ladder WebUI view

**Files:**
- Modify: `lm_optimizer/ui/static/js/reference-api.js`
- Modify: `lm_optimizer/ui/templates/workspace.html`
- Modify: `tests/test_webui_regressions.py`

**Interfaces:**
- Consumes: `GET /api/lab/ladder` from Task 3.
- Produces: `window.__REF_LADDER`, `renderLadder()`, nav item `data-view="ladder"`, view registered in `renderView`.

- [ ] **Step 1: Write failing static tests**

```python
def test_workspace_has_readonly_ladder_view():
    html = _read("templates/workspace.html")
    js = _read("static/js/reference-api.js")
    assert 'data-view="ladder"' in html
    assert "function renderLadder" in html
    assert "ladder: renderLadder" in html
    assert "window.__REF_LADDER" in js
    assert "/api/lab/ladder" in js
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_webui_regressions.py -v -k ladder`
Expected: FAIL.

- [ ] **Step 3: Implement the view**

Add `/api/lab/ladder` to the `Promise.all` in `__REF_LOAD`, expose `window.__REF_LADDER`, add a nav button in the Workspace group, register `ladder: renderLadder` in the views map, and render a table of rungs plus summary cards (peak, chosen ctx, loss, recall warning, stable vs raw fastest). Do not add any run-start control to this view.

- [ ] **Step 4: Run tests and JS checks**

Run: `pytest tests/test_webui_regressions.py -q && node --check lm_optimizer/ui/static/js/reference-api.js`
Expected: PASS.

- [ ] **Step 5: Commit**

Commit: `git commit -am "feat: read-only ladder view"`

### Task 5: Unify WebUI component styles

**Files:**
- Create: `lm_optimizer/ui/static/css/workspace-components.css`
- Modify: `lm_optimizer/ui/templates/workspace.html`
- Modify: `tests/test_webui_regressions.py`

**Interfaces:**
- Consumes: existing inline CSS tokens in `workspace.html`.
- Produces: canonical classes `.panel`, `.btn` + variants, `.field`, `.pill`, `.badge`, `.notice`, `.snapshot-note`, `.table-wrap`, `.page-actions`, `.empty`, `.model-group`, `.sandbox-section`, and utilities `.mt-1/.mt-2/.mt-3/.mt-4`, `.text-muted`, `.num`.

- [ ] **Step 1: Write failing static test**

```python
def test_workspace_uses_shared_component_classes():
    html = _read("templates/workspace.html")
    css = _read("static/css/workspace-components.css")
    assert "/static/css/workspace-components.css" in html
    for cls in (".panel", ".btn", ".field", ".pill", ".badge", ".notice",
                ".table-wrap", ".page-actions", ".mt-3", ".text-muted"):
        assert cls in css
    assert 'style="margin-top:var(--space-3)"' not in html
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_webui_regressions.py -v -k shared_component`
Expected: FAIL.

- [ ] **Step 3: Extract and refactor**

Move the repeated component rules into the new CSS file, link it after the inline style, and replace inline `style="margin-top:var(--space-3)"` / similar ad-hoc styles in templates and JS strings with the utility classes. Keep the existing colour palette and spacing tokens.

- [ ] **Step 4: Run tests, Ruff and JS checks**

Run: `pytest tests/test_webui_regressions.py -q && python -m ruff check lm_optimizer tests --select F401,F811,F821 && node --check lm_optimizer/ui/static/js/reference-api.js`
Expected: PASS.

- [ ] **Step 5: Verify full-size layout and commit**

Capture 1440x900 and 390x844 screenshots of Overview, Sandbox, Models and Ladder; assert no horizontal overflow at 1440x900 and report any 390x844 overflow separately.
Commit: `git commit -am "style: unify workspace component classes"`

### Task 6: Load program winner into personal winner

**Files:**
- Modify: `lm_optimizer/ui/templates/workspace.html`
- Modify: `tests/test_webui_regressions.py`

**Interfaces:**
- Consumes: `best` from `renderModel()` (same object as "Program best").
- Produces: `data-action="load-program-winner"` handler writing `llm-optimiser-personal-configs[m.id]`.

- [ ] **Step 1: Write failing static test**

```python
def test_personal_winner_button_has_confirm_and_disabled_state():
    html = _read("templates/workspace.html")
    assert 'data-action="load-program-winner"' in html
    assert "confirmAction('Load program winner as your personal winner?" in html
    assert "No scored run yet" in html
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_webui_regressions.py -v -k personal_winner_button`
Expected: FAIL.

- [ ] **Step 3: Implement button and handler**

Add the button in the personal-winner panel, enable only when `best && best.config`, and on click use `confirmAction` before `saveJSON('llm-optimiser-personal-configs', {...})`; then set `state.configSource = 'personal'` and `renderView()`.

- [ ] **Step 4: Run tests and browser interaction check**

Run: `pytest tests/test_webui_regressions.py -q`
Expected: PASS. In a 1440x900 browser, open a model with a winner, click the button, accept, and confirm the editor shows the program config; open a model without a winner and confirm the button is disabled.

- [ ] **Step 5: Commit**

Commit: `git commit -am "feat: load program winner into personal winner"`

### Task 7: Apply audited settings to LM Studio

**Files:**
- Create: `docs/audits/lmstudio-apply-2026-12-06.md` (generated evidence)

**Interfaces:**
- Consumes: Task 1 report, Task 3 ladder contexts, `run_repo` winners.
- Produces: per-model dry-run diff and applied defaults file list.

- [ ] **Step 1: Compute the apply list**

For each installed LM Studio chat model, take the newest DB run with `best_config_id` that the audit did not discredit. Context = Task 3 `chosen_ctx`, additionally capped by the audit's recall rule. Write the list into the report before running anything.

- [ ] **Step 2: Dry-run every model**

For each entry run:
`python -m lm_optimizer lab save-default <run-id> --context <ctx> --dry-run`
Expected: key list shows context/offload/batch values and a backup path, no write.

- [ ] **Step 3: Apply with backups**

Re-run each command without `--dry-run`. Expected: `Saved: ...defaults.json` plus `Backup: ...`. Record both paths in the report.

- [ ] **Step 4: Verify by reading back**

Run `python -m lm_optimizer lab save-default <run-id> --context <ctx> --dry-run` again and confirm the diff now shows no changes for the applied keys.

- [ ] **Step 5: Commit report only**

Commit: `git add docs/audits/lmstudio-apply-2026-12-06.md && git commit -m "docs: LM Studio defaults applied after audit"`

### Task 8: Final verification

**Files:**
- Modify: `docs/EXAMPLE_RESULTS.md`

**Interfaces:**
- Consumes: all earlier tasks.

- [ ] **Step 1: Run full verification**

Run: `pytest -q && python -m ruff check lm_optimizer tests --select F401,F811,F821 && python -c "import glob,subprocess;[subprocess.check_call(['node','--check',f]) for f in glob.glob('lm_optimizer/ui/static/js/*.js')]"`
Expected: all PASS.

- [ ] **Step 2: Capture full-size browser evidence**

At 1440x900 and 390x844, capture Overview, Sandbox, Model detail, and Ladder. State the viewport in the report. Report any 390x844 overflow without claiming it was fixed unless Task 5 addressed it.

- [ ] **Step 3: Update example results and finish**

Add the new test counts and the audit/apply outcome to `docs/EXAMPLE_RESULTS.md`; list models deferred to a future optimize batch. Commit only after explicit user approval.
