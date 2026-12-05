# AI Compare Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a two-pass, evidence-grounded AI compare mode that reviews two models across all sandbox tests and picks a winner from both scores and outputs.

**Architecture:** A new `services/sandbox_ai_compare.py` builds per-task evidence from viewable sandbox artifacts, validates blind judge verdicts against verbatim quotes and hard gates, then synthesises an overall winner. A thin `services/sandbox_ai_judge.py` wraps the local LM Studio chat endpoint. API jobs mirror `/api/judge`; the workspace Compare view gains an AI mode with progress and a per-task conflict table.

**Tech Stack:** Python 3.14, FastAPI, httpx, dataclasses, pytest, existing `services/duel.py` blind-pair helpers, vanilla JS in `workspace.html`.

**Spec:** `docs/superpowers/specs/2026-12-05-ai-compare-design.md`

## Global Constraints

- Artifact excerpt cap: `4000` characters (first 3000 + last 1000 with a `…truncated…` marker).
- `MAX_EXCERPTS = 5`: newest, best, worst and two evenly spaced middle runs for `all runs`.
- Per judge-call timeout: `300` seconds. One AI compare job at a time; second POST returns HTTP 409.
- Scope strings are exactly `tests` and `runs`.
- Sidecars never sent as evidence: `model_output.txt`, `thinking.log`, `debug.json`, `blender.log`.
- Score cross-check delta is `0.2`. Score is `penalized_score` when `repair_count > 0` and non-null, else `first_pass_score` when non-null, else `final_score`.
- "Latest run" = newest row per `(model, task)` by `ts`.
- Verdict mapping: `success` = `measured` + `final_success=true` + viewable; `failed` = `measured` + `final_success=false` or pruned/no-output/empty downgrade; `not_measured` = status `not_measured`.
- No-viewable/no-score side: controller resolves deterministically; judge skipped; both empty = `tie` with `no_evidence`.
- Winner-side evidence quote mandatory; losing-side optional.
- `unresolved`/`no_evidence`/`tie` tasks excluded from majority but kept in the table.
- Judge model must not be either candidate; candidates must have ≥1 viewable run.
- `debug.json` is never read or sent.
- Verdict records persist to `results/sandbox_ai_compare.jsonl`.

## Review Focus

- A `runs`-scope task whose every row is `not_measured` → must become `tie` + `no_evidence`, never crash or an empty judge prompt. Test in Task 1 (`test_build_evidence_all_not_measured`).
- Judge JSON with unknown winner label `"C"` → must become `unresolved`, never mapped to a model. Test in Task 3 (`test_validate_task_unknown_label`).
- Evidence quote differing only in whitespace → must be accepted. Test in Task 3 (`test_validate_task_whitespace_quote`).
- Two concurrent POSTs → second returns 409 with active job id. Test in Task 5 (`test_ai_compare_conflict_when_job_running`).
- Installed judge model that cannot be reached at call time → job becomes `failed` with a readable error, not a hung poll. Test in Task 5 (`test_ai_compare_judge_unavailable_fails_job`).

---

### Task 1: Evidence and score primitives

**Files:**
- Create: `lm_optimizer/services/sandbox_ai_compare.py`
- Test: `tests/test_sandbox_ai_compare.py`

**Interfaces:**
- Consumes: sandbox history rows from `sandbox_history.list_runs`, with keys `model`, `task`, `ts`, `status`, `final_success`, `final_score`, `penalized_score`, `first_pass_score`, `repair_count`, `critical_failures`, `artifacts`, `artifacts_missing`, `artifacts_empty`, `workdir`.
- Produces: `SIDECARS`, `DEFAULT_CAP=4000`, `MAX_EXCERPTS=5`, `SCORE_MISMATCH_DELTA=0.2`, `ui_score(row)->float|None`, `ui_verdict(row)->str`, `select_runs(rows, scope)->list[dict]`, `read_excerpt(row, cap)->tuple[str,str]`, `build_evidence(model_id, task_ids, rows, scope, cap)->dict[str,Evidence]`, and dataclass `Evidence(model_id, task_id, run_ids, ts, verdict, score, status, critical_failures, excerpts, excerpt_sha, has_evidence, reason="")`.

- [ ] **Step 1: Write failing tests for `ui_score`, `ui_verdict`, `select_runs`, `read_excerpt`, `build_evidence`**

```python
def test_ui_score_prefers_penalized_after_repair():
    assert ui_score({"repair_count": 1, "penalized_score": 0.8,
                     "first_pass_score": 0.0, "final_score": 0.9}) == 0.8
    assert ui_score({"repair_count": 0, "penalized_score": 0.8,
                     "first_pass_score": 0.7, "final_score": None}) == 0.7
    assert ui_score({"repair_count": 0, "final_score": None,
                     "first_pass_score": None, "penalized_score": None}) is None


def test_ui_verdict_maps_pruned_and_no_output():
    assert ui_verdict({"status": "measured", "final_success": True,
                       "artifacts": ["email.txt"]}) == "success"
    assert ui_verdict({"status": "measured", "final_success": True,
                       "artifacts": [], "artifacts_missing": ["email.txt"]}) == "failed"
    assert ui_verdict({"status": "not_measured"}) == "not_measured"


def test_select_runs_all_tests_uses_best_and_worst(tmp_path):
    rows = [
        {"ts": "2026-01-02", "final_score": 1.0, "status": "measured", "workdir": str(tmp_path)},
        {"ts": "2026-01-01", "final_score": 0.2, "status": "measured", "workdir": str(tmp_path)},
    ]
    picked = select_runs(rows, "tests")
    assert [r["final_score"] for r in picked] == [1.0, 0.2]


def test_select_runs_all_not_measured(tmp_path):
    rows = [{"ts": "2026-01-01", "final_score": None, "status": "not_measured",
             "workdir": str(tmp_path)}]
    assert select_runs(rows, "runs") == rows


def test_read_excerpt_excludes_sidecars_and_truncates(tmp_path):
    (tmp_path / "email.txt").write_text("A" * 5000, encoding="utf-8")
    (tmp_path / "model_output.txt").write_text("SHOULD_NOT_APPEAR", encoding="utf-8")
    row = {"workdir": str(tmp_path), "artifacts": ["email.txt", "model_output.txt"],
           "artifacts_empty": [], "task": "email_write"}
    excerpt, sha = read_excerpt(row, cap=100)
    assert "SHOULD_NOT_APPEAR" not in excerpt
    assert "…truncated…" in excerpt
    assert len(sha) == 64


def test_build_evidence_all_not_measured(tmp_path):
    rows = [{"model": "m", "task": "t", "ts": "2026-01-01", "status": "not_measured",
             "final_success": False, "final_score": None, "critical_failures": [],
             "artifacts": [], "workdir": str(tmp_path)}]
    ev = build_evidence("m", ["t"], rows, "tests")
    assert ev["t"].has_evidence is False
    assert ev["t"].verdict == "not_measured"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_sandbox_ai_compare.py -q`
Expected: FAIL with `ModuleNotFoundError` or `ImportError`.

- [ ] **Step 3: Implement primitives in `lm_optimizer/services/sandbox_ai_compare.py`**

Define the constants and dataclass exactly as in Interfaces. `read_excerpt` resolves declared artifact names inside `workdir`, skips sidecars/empty/missing files, prefers the first non-sidecar artifact, and returns `(excerpt, sha256_hex)`. `build_evidence` calls `select_runs`, `ui_verdict`, `ui_score` and `read_excerpt`; sets `has_evidence` only when a non-empty excerpt exists; sets `reason` to `"no_viewable_output"` or `"no_score"` as applicable.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_sandbox_ai_compare.py -q`
Expected: PASS (6 tests).

- [ ] **Step 5: Commit**

```bash
git add lm_optimizer/services/sandbox_ai_compare.py tests/test_sandbox_ai_compare.py
git commit -m "feat(ai-compare): evidence and score primitives"
```

---

### Task 2: Blind judge client and prompts

**Files:**
- Create: `lm_optimizer/services/sandbox_ai_judge.py`
- Modify: `lm_optimizer/services/sandbox_ai_compare.py`
- Test: `tests/test_sandbox_ai_compare.py`

**Interfaces:**
- Consumes: `Evidence` from Task 1; `build_blind_pair` from `lm_optimizer.services.duel`.
- Produces: `AiJudge` protocol with `async def complete(prompt: str) -> str`; `LocalAiJudge(model: str, timeout_s: float = 300, *, base_url: str = "http://127.0.0.1:1234/v1")`; `build_task_prompt(task: str, evidence_a: Evidence, evidence_b: Evidence) -> str`; `parse_task_json(content: str) -> dict`; `parse_overall_json(content: str) -> dict`.

- [ ] **Step 1: Write failing tests for prompt and JSON parsing**

```python
def test_build_task_prompt_is_blind_and_includes_scores():
    a = Evidence("m1", "email_write", ["r1"], ["t"], "success", 1.0,
                 "measured", [], ["Subject: launch"], ["abc"], True)
    b = Evidence("m2", "email_write", ["r2"], ["t"], "failed", 0.0,
                 "measured", ["bad"], ["hello"], ["def"], True)
    prompt = build_task_prompt("email_write", a, b)
    assert "Candidate A" in prompt and "Candidate B" in prompt
    assert "m1" not in prompt and "m2" not in prompt
    assert "1.0" in prompt and "0.0" in prompt


def test_parse_task_json_rejects_unknown_shape():
    assert parse_task_json('{"winner":"C"}')["valid"] is False
    parsed = parse_task_json('{"winner":"A","confidence":0.8,'
                             '"evidence_a":"Subject: launch","evidence_b":"",'
                             '"reason":"ok","score_conflict":false}')
    assert parsed["winner"] == "A" and parsed["valid"] is True


def test_parse_overall_json_validates_labels():
    assert parse_overall_json('{"winner":"B","confidence":0.7,'
                              '"rationale":"x","strengths":[],"risks":[],'
                              '"task_disagreements":[]}')["winner"] == "B"
    assert parse_overall_json('{"winner":"weird"}')["valid"] is False
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_sandbox_ai_compare.py -q`
Expected: FAIL with `ImportError` or `NameError`.

- [ ] **Step 3: Implement `LocalAiJudge` and prompt/parse helpers**

`LocalAiJudge.complete` posts `{"model", "messages": [system, user], "temperature": 0.1, "max_tokens": 2048, "response_format": {"type":"json_object"}}` to `{base_url}/chat/completions`, raises `RuntimeError` on connect/HTTP/timeout, and returns `choices[0].message.content`. `build_task_prompt` includes the exact line `Return JSON for this task:` followed by task id, task prompt, A/B scores, critical names, excerpts and the required JSON schema; it never includes model ids, speed or history. `parse_task_json` and `parse_overall_json` accept only the specified keys and labels `A|B|tie|unresolved` / `A|B|tie`, returning `{"valid": False, ...}` otherwise.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_sandbox_ai_compare.py -q`
Expected: PASS (9 tests).

- [ ] **Step 5: Commit**

```bash
git add lm_optimizer/services/sandbox_ai_judge.py lm_optimizer/services/sandbox_ai_compare.py tests/test_sandbox_ai_compare.py
git commit -m "feat(ai-compare): blind judge client and prompts"
```

---

### Task 3: Task validation and overall aggregation

**Files:**
- Modify: `lm_optimizer/services/sandbox_ai_compare.py`
- Test: `tests/test_sandbox_ai_compare.py`

**Interfaces:**
- Consumes: `Evidence`, `parse_task_json`, `parse_overall_json`, `build_blind_pair` mapping.
- Produces: `TaskVerdict(task_id, winner, confidence, evidence_a, evidence_b, reason, score_conflict, flags, raw_winner)`; `OverallVerdict(winner, confidence, rationale, strengths, risks, evidence_winner, judge_pick, flags)`; `validate_task(result, candidate_a, candidate_b, evidence_a, evidence_b) -> TaskVerdict`; `build_overall_prompt(task_verdicts, scores) -> str`; `aggregate(task_verdicts, overall_result, candidate_a, candidate_b) -> OverallVerdict`.

- [ ] **Step 1: Write failing validation/aggregation tests**

```python
def _evidence(model_id, excerpt="", *, has_evidence=True, critical=None, score=None):
    return Evidence(model_id, "t", ["r"], ["ts"], "success" if has_evidence else "failed",
                    score, "measured", critical or [],
                    [excerpt] if excerpt else [], ["abc"], has_evidence)


def test_validate_task_unknown_label():
    result = {"valid": True, "winner": "C", "confidence": 0.9,
              "evidence_a": "x", "evidence_b": "", "reason": "", "score_conflict": False}
    v = validate_task(result, "m1", "m2", _evidence("m1"), _evidence("m2"))
    assert v.winner is None and "unsupported_verdict" in v.flags


def test_validate_task_whitespace_quote():
    result = {"valid": True, "winner": "A", "confidence": 0.8,
              "evidence_a": "  Subject: launch  ", "evidence_b": "",
              "reason": "", "score_conflict": False}
    v = validate_task(result, "m1", "m2", _evidence("m1", "Subject: launch"), _evidence("m2"))
    assert v.winner == "m1" and v.flags == []


def test_validate_task_hallucinated_quote():
    result = {"valid": True, "winner": "A", "confidence": 0.9,
              "evidence_a": "not in the output", "evidence_b": "",
              "reason": "", "score_conflict": False}
    v = validate_task(result, "m1", "m2", _evidence("m1", "Subject: launch"), _evidence("m2"))
    assert v.winner is None and "unsupported_evidence" in v.flags


def test_validate_task_hard_gate_override():
    result = {"valid": True, "winner": "B", "confidence": 0.9,
              "evidence_a": "", "evidence_b": "hello", "reason": "", "score_conflict": False}
    v = validate_task(result, "m1", "m2", _evidence("m1", has_evidence=False, critical=["boom"]),
                      _evidence("m2", "hello"))
    assert v.winner == "m2" and "hard_gate" in v.flags


def test_validate_task_score_mismatch_flag():
    result = {"valid": True, "winner": "B", "confidence": 0.8,
              "evidence_a": "a", "evidence_b": "b", "reason": "", "score_conflict": False}
    v = validate_task(result, "m1", "m2", _evidence("m1", "a", score=1.0),
                      _evidence("m2", "b", score=0.0))
    assert v.winner == "m2" and "score_mismatch" in v.flags


def test_aggregate_majority_and_conflict():
    verdicts = [
        TaskVerdict("t1", "m1", 0.8, "a", "b", "", False, [], "A"),
        TaskVerdict("t2", "m2", 0.8, "a", "b", "", False, [], "B"),
        TaskVerdict("t3", "m1", 0.7, "a", "b", "", False, [], "A"),
    ]
    overall = aggregate(verdicts, {"winner": "B", "confidence": 0.9, "rationale": "x",
                                   "strengths": [], "risks": [], "task_disagreements": []}, "m1", "m2")
    assert overall.evidence_winner == "m1" and overall.judge_pick == "m2"
    assert "overall_task_conflict" in overall.flags


def test_aggregate_no_majority():
    verdicts = [TaskVerdict("t1", None, 0.5, "", "", "", False, ["tie"], "tie")]
    overall = aggregate(verdicts, {"winner": "A", "confidence": 0.6, "rationale": "x",
                                   "strengths": [], "risks": [], "task_disagreements": []}, "m1", "m2")
    assert overall.winner == "m1" and "no_majority" in overall.flags
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_sandbox_ai_compare.py -q`
Expected: FAIL with `NameError`/`ImportError`.

- [ ] **Step 3: Implement validation and aggregation**

`validate_task` maps `A/B` to the supplied model ids, requires a non-empty winner-side quote that is a whitespace-normalised substring of that side's first excerpt, applies hard gates from `critical_failures`/`has_evidence`, and appends flags. `aggregate` counts validated `A`/`B` wins, sets `evidence_winner`, compares with the overall judge pick, and emits `overall_task_conflict` or `no_majority`. `build_overall_prompt` contains only the validated table, score table and flags — no model ids.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_sandbox_ai_compare.py -q`
Expected: PASS (16 tests).

- [ ] **Step 5: Commit**

```bash
git add lm_optimizer/services/sandbox_ai_compare.py tests/test_sandbox_ai_compare.py
git commit -m "feat(ai-compare): task validation and aggregation"
```

---

### Task 4: Orchestrator and persistence

**Files:**
- Modify: `lm_optimizer/services/sandbox_ai_compare.py`
- Test: `tests/test_sandbox_ai_compare.py`

**Interfaces:**
- Consumes: every function from Tasks 1–3, `AiJudge` from Task 2.
- Produces: `run_ai_compare(model_a, model_b, judge_model, scope="tests", seed=42, *, rows=None, judge=None, cap=4000, progress=None) -> dict`; `append_result(record, path=None) -> None`; `load_history(limit=20, path=None) -> list[dict]`.

- [ ] **Step 1: Write failing orchestration tests with a fake judge**

```python
class _FakeJudge:
    def __init__(self): self.prompts = []
    async def complete(self, prompt):
        self.prompts.append(prompt)
        if "Return JSON for this task" in prompt:
            return ('{"winner":"A","confidence":0.8,"evidence_a":"Subject: ok",'
                    '"evidence_b":"","reason":"ok","score_conflict":false}')
        return ('{"winner":"A","confidence":0.8,"rationale":"ok",'
                '"strengths":[],"risks":[],"task_disagreements":[]}')


def test_run_ai_compare_end_to_end(tmp_path, monkeypatch):
    rows = [
        {"model": "m1", "task": "email_write", "ts": "2026-01-02",
         "status": "measured", "final_success": True, "final_score": 1.0,
         "first_pass_score": 1.0, "penalized_score": 1.0, "repair_count": 0,
         "critical_failures": [], "artifacts": ["email.txt"],
         "workdir": str(tmp_path)},
        {"model": "m2", "task": "email_write", "ts": "2026-01-02",
         "status": "measured", "final_success": True, "final_score": 0.5,
         "first_pass_score": 0.5, "penalized_score": 0.5, "repair_count": 0,
         "critical_failures": [], "artifacts": ["email.txt"],
         "workdir": str(tmp_path)},
    ]
    (tmp_path / "email.txt").write_text("Subject: ok", encoding="utf-8")
    monkeypatch.setattr("lm_optimizer.services.sandbox_ai_compare.RESULTS_PATH",
                        tmp_path / "compare.jsonl")
    seen = []
    out = run_ai_compare("m1", "m2", "judge", "tests", rows=rows,
                         judge=_FakeJudge(), progress=lambda *a: seen.append(a))
    assert out["overall"]["winner"] == "m1"
    assert out["tasks"][0]["winner"] == "m1"
    assert seen and seen[-1][1] == seen[-1][2]
    assert (tmp_path / "compare.jsonl").exists()
    assert load_history(1)[0]["model_a"] == "m1"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_sandbox_ai_compare.py -q`
Expected: FAIL with `ImportError`/`NameError`.

- [ ] **Step 3: Implement orchestrator and persistence**

`run_ai_compare` validates scope and `judge != model_a/model_b`, builds evidence for the task set (union of tasks for both models), skips no-evidence tasks deterministically, uses `build_blind_pair` for A/B order, calls `judge.complete` once per task and once for overall, validates each, aggregates, appends a record via `append_result`, and returns `{"job_id", "model_a", "model_b", "scope", "tasks": [...], "overall": {...}, "flags": [...]}`. A judge exception on one task marks it `unresolved` and continues; an overall-judge exception fails the job with `error`. `RESULTS_PATH` is a module-level `Path("results/sandbox_ai_compare.jsonl")` for monkeypatching.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_sandbox_ai_compare.py -q`
Expected: PASS (17 tests).

- [ ] **Step 5: Commit**

```bash
git add lm_optimizer/services/sandbox_ai_compare.py tests/test_sandbox_ai_compare.py
git commit -m "feat(ai-compare): orchestrator and persistence"
```

---

### Task 5: API endpoints and background jobs

**Files:**
- Modify: `lm_optimizer/api/schemas.py`
- Modify: `lm_optimizer/api/routes.py`
- Test: `tests/test_sandbox_ai_compare_api.py`

**Interfaces:**
- Consumes: `run_ai_compare`, `load_history`, `LocalAiJudge`, `sandbox_history.list_runs`.
- Produces: `AiCompareRequest` pydantic model; `_ai_compare_jobs: dict[str, dict]`; `POST /api/sandbox/ai-compare`, `GET /api/sandbox/ai-compare/{job_id}`, `GET /api/sandbox/ai-compare/history`.

- [ ] **Step 1: Write failing API tests**

```python
def test_ai_compare_job_lifecycle(monkeypatch):
    # monkeypatch sandbox_history.list_runs to two rows, LocalAiJudge to a fake;
    # POST, poll until completed, assert verdict and progress fields.
    ...


def test_ai_compare_rejects_judge_as_candidate(client):
    r = client.post("/api/sandbox/ai-compare", json={
        "model_a": "m1", "model_b": "m2", "judge_model": "m1", "scope": "tests"})
    assert r.status_code == 400


def test_ai_compare_rejects_unknown_model(client):
    r = client.post("/api/sandbox/ai-compare", json={
        "model_a": "missing", "model_b": "m2", "judge_model": "j", "scope": "tests"})
    assert r.status_code == 400


def test_ai_compare_rejects_bad_scope(client):
    r = client.post("/api/sandbox/ai-compare", json={
        "model_a": "m1", "model_b": "m2", "judge_model": "j", "scope": "all"})
    assert r.status_code == 400


def test_ai_compare_conflict_when_job_running(monkeypatch):
    # leave a pending job in _ai_compare_jobs, POST again, expect 409 + job id
    ...


def test_ai_compare_judge_unavailable_fails_job(monkeypatch):
    # fake judge.complete raises RuntimeError; poll until status == "failed"
    # and error contains the message; no hang.
    ...


def test_ai_compare_history(client):
    assert client.get("/api/sandbox/ai-compare/history").status_code == 200
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_sandbox_ai_compare_api.py -q`
Expected: FAIL with 404s or `ImportError`.

- [ ] **Step 3: Implement API**

Add `AiCompareRequest` with fields `model_a: str`, `model_b: str`, `judge_model: str`, `scope: str = "tests"`, `seed: int = 42`. In `routes.py`, mirror `_judge_jobs`: module-level `_ai_compare_jobs`. POST validates scope, candidate models exist in `/api/models` and have ≥1 viewable run, judge exists and is not a candidate, and no job is pending/running (409 otherwise). Store `{status:"pending", progress:{done:0,total:0,current_task:""}, verdict:None, error:None}`, add a `BackgroundTasks` worker that loads rows via `sandbox_history.list_runs(1000)`, calls `run_ai_compare` with a progress callback, then sets `completed` or `failed`. GET job returns the dict; GET history returns `{"history": load_history(20)}`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_sandbox_ai_compare_api.py -q`
Expected: PASS (7 tests).

- [ ] **Step 5: Commit**

```bash
git add lm_optimizer/api/schemas.py lm_optimizer/api/routes.py tests/test_sandbox_ai_compare_api.py
git commit -m "feat(ai-compare): API jobs and endpoints"
```

---

### Task 6: Workspace AI compare UI

**Files:**
- Modify: `lm_optimizer/ui/templates/workspace.html`
- Modify: `lm_optimizer/tests/test_web_resilience.py`

**Interfaces:**
- Consumes: the three API endpoints from Task 5; `state.runs`, `MODELS`, `statusPill`, `viewHead`, `icon`.
- Produces: `state.aiCompare`, `state.aiPollTimer`, `aiCandidateModels()`, `renderAiCompare()`, `aiControls()`, `renderAiVerdict()`, `startAiCompare()`, `pollAiCompare()`, and click actions `set-compare-mode`, `run-ai-compare`.

- [ ] **Step 1: Write failing UI tests**

```python
def test_ai_compare_mode_is_wired():
    html = (Path(__file__).parent.parent / "ui/templates/workspace.html").read_text(encoding="utf-8")
    for needle in ("set-compare-mode", "run-ai-compare", "aiCandidateModels",
                   "renderAiVerdict", "pollAiCompare", "/api/sandbox/ai-compare",
                   "no_evidence", "overall_task_conflict"):
        assert needle in html
    assert "score_mismatch" in html
    assert "evidence_winner" in html
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest lm_optimizer/tests/test_web_resilience.py -q`
Expected: FAIL on missing strings.

- [ ] **Step 3: Implement UI**

Add `aiCompare` and `aiPollTimer` to `state`. In `renderCompare`, add a mode toggle at the top (`Run vs run` / `AI model compare`); when AI mode is active, render `aiControls()` and `renderAiVerdict()` instead of the existing run diff. `aiCandidateModels()` returns `MODELS` filtered to ids that have a sandbox run with `viewableArtifacts.length > 0`. Judge options exclude both selected candidates. `startAiCompare()` POSTs the payload, stores the job id and starts `pollAiCompare()`; polling uses `setInterval` every 1500 ms and clears on `completed`/`failed`. `renderAiVerdict()` shows the overall card, progress while running, then a per-task table with columns task, A score, B score, score winner, judge winner, evidence quote, flags, plus a conflicts panel that renders `no_evidence`, `unsupported_evidence`, `hard_gate`, `score_mismatch`, `judge_flagged_score`, `overall_task_conflict`, `no_majority`. Extend the `data-bind` change handler with `ai-model-a`, `ai-model-b`, `ai-scope`, `ai-judge`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest lm_optimizer/tests/test_web_resilience.py -q`
Expected: PASS (all existing plus new test).

- [ ] **Step 5: Commit**

```bash
git add lm_optimizer/ui/templates/workspace.html lm_optimizer/tests/test_web_resilience.py
git commit -m "feat(ai-compare): workspace AI compare UI"
```

---

### Task 7: Integration verification, docs and review package

**Files:**
- Modify: `CHANGELOG.md`
- Modify: `results/build_review_zip.py` (only if the curated list needs the new modules/tests)
- No product code changes.

**Interfaces:**
- Consumes: all previous tasks.
- Produces: green full suite, clean Ruff `F821`, updated changelog, rebuilt review ZIP.

- [ ] **Step 1: Run full verification**

Run: `pytest -q`
Expected: all tests pass, 2 deselected, no new failures.

Run: `python -m ruff check --select F821 lm_optimizer tests`
Expected: `All checks passed!`

- [ ] **Step 2: Add changelog entry**

Under `[Unreleased]`, add an `### Added — AI compare mode` block: two-pass blind judge, scores + outputs, evidence validation, hard gates, conflict flags, API jobs and workspace UI. Mention `SCORING_VERSION` is unchanged (no rubric change).

- [ ] **Step 3: Rebuild review ZIP**

Run: `python results/build_review_zip.py`
Expected: `entries=...` with the new service files included; add them to `FILES` in `results/build_review_zip.py` first if missing.

- [ ] **Step 4: Commit and push**

```bash
git add CHANGELOG.md results/build_review_zip.py
git commit -m "docs: AI compare changelog and review package"
git push
```

- [ ] **Step 5: Confirm CI**

Run: `gh run list --limit 1`
Expected: new push run queued or green.
