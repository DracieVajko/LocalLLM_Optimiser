# AI Compare — two-pass, evidence-grounded model winner

Date: 2026-12-05
Status: draft — awaiting approval before implementation

## Intent and why

The workspace Compare view shows score deltas, timing and a line diff of two
runs. That is not enough to decide which model to keep:

- a high regex score can hide a reasoning-only artifact, a missing/pruned file,
  or output that does not actually answer the prompt;
- a fluent output can hallucinate facts while the score misses it;
- a single selected run says nothing about the other 16 tasks.

This feature adds an **AI compare mode** that reviews two whole models across
all sandbox tests. The judge receives both the deterministic evidence (scores,
checks, viewability) **and** the actual artifacts, then picks a winner. Neither
source alone decides: the score is a cross-check on the output, and the output
is the evidence behind the score.

## Goals

- Compare two installed models across all 17 sandbox tests by default; support
  an optional `all runs` scope that includes the per-task history.
- Two passes: per-task verdicts first, then one overall synthesis.
- Blind A/B: the judge never sees model ids, sizes, speed, quant or history;
  the judge model cannot be one of the two candidates.
- Every non-tie task verdict must cite a verbatim quote from the supplied
  output. Quotes are validated by the controller, not trusted.
- Hard gates (`no viewable output`, `critical_failures`, failed status) override
  the judge and are reported as flags.
- The UI shows three layers side by side: what the score says, what the output
  evidence says, and what the judge picked — with explicit conflict flags.
- Jobs are asynchronous and pollable, so a slow local model cannot hang the UI.
- CI passes without a real LLM: a fake/heuristic judge is injected in tests.

## Non-goals

- Re-running models, changing sandbox tasks, or changing the scoring rubric.
- Replacing `/api/judge`, which evaluates optimisation configurations. That
  endpoint and its `judge_verdicts` table stay as they are.
- Image/video understanding. The judge reads text artifacts, descriptions,
  code and HTML source, plus check summaries. A `.blend` file is represented by
  the model's `build_scene.py` and its check results, not by rendered pixels.
- External API judge (OpenRouter) in v1. Local LM Studio judge only; API is a
  later extension of the same backend interface.
- Auto-deleting models or changing retention policy.

## Anti-goals (a failure even if it technically works)

- A verdict that only restates the higher score.
- A verdict justified by a quote that does not exist in the supplied output.
- A judge that is one of the candidates, or that can tell which candidate is
  which model.
- A silent verdict that ignores a critical failure or a missing artifact.
- A UI that freezes on a 10-minute local generation.

## Constraints and existing code to build on

- `results/sandbox_runs.jsonl`: 270 rows, 167 latest, 17 tasks; each row has
  `model`, `task`, `ts`, `status`, `final_success`, `final_score`,
  `penalized_score`, `critical_failures`, `artifacts`, `artifacts_missing`,
  `artifacts_empty`, `workdir`, `duration_s`, `scoring_version`.
- Artifacts live under `row.workdir`; audit sidecars
  (`model_output.txt`, `thinking.log`, `debug.json`, `blender.log`) must never
  be sent as evidence. Some old workdirs were pruned.
- `services/duel.py` already has `DuelSide`, `build_blind_pair`,
  `run_blind_judge` and the "judge must not score its own output" rule. Reuse
  the blind plumbing; its `DuelVerdict` is config-oriented and is *not* reused.
- `services/model_judge.py` shows the `LocalJudge` call pattern (LM Studio
  `/v1/chat/completions`, strict JSON with one retry). Reuse the pattern, not
  the `recommended_config_id` schema.
- `api/routes.py` has the `_judge_jobs` + `BackgroundTasks` + poll pattern to
  mirror. `reference-api.js` maps sandbox runs; `workspace.html` owns
  `renderCompare`.
- Local judge contexts range from 8k to 256k tokens; outputs range from ~0.8 KB
  to ~50 KB, so every excerpt needs a hard cap.

## Approaches considered

| Approach | What it does | Trade-off |
|---|---|---|
| **A. Single-pass** | One judge call receives all tests, scores and capped outputs, returns one verdict. | Fast and coherent, but context-limited; a small judge loses detail; `all runs` cannot fit; weaker evidence checking. |
| **B. Two-pass evidence-grounded** *(chosen)* | Pass 1 judges each task from its A/B outputs and scores with validated quotes; pass 2 synthesises the validated verdicts into an overall winner. | Grounded, works with 8k–32k judges, gives a per-task table and conflict flags. Costs 17–18 calls and needs a background job. |
| **C. Full-history** | B plus every run per task, with a stability/regression section. | Catches flaky tasks and retakes, but 270 outputs are noisy and slow. Shipped as the `all runs` scope rather than the default. |

**Choice:** B, with `all tests` as the default scope and `all runs` as a user
switch. A is not enough for the stated anti-hallucination goal; C is too noisy
as a default but valuable as an option.

## Decided design

### 1. Evidence pack

For each selected `(model, task)`:

- `all tests` scope: choose the best viewable success by `final_score` (latest
  wins ties) and the worst viewable failure by `final_score` as counter-evidence.
  Record the latest status separately.
- `all runs` scope: include every viewable run, but send at most five excerpts
  per task (newest, best, worst, and two evenly spaced middle runs) plus a
  stability summary (`n runs, n passes, n failures, score range`). The cap is a
  context guard; the total run count is still shown.
- Read only declared artifact names from `workdir`, resolve inside the workdir,
  skip audit sidecars and empty/missing files.
- Cap each excerpt at 4,000 characters (first 3,000 + last 1,000 with an
  explicit `…truncated…` marker). For HTML, prefer a deterministic excerpt of
  title, headings, nav/form labels and a short text body sample. For JSON, use
  the raw text (the extractor already removes prose).
- Compute a sha256 of the excerpt for provenance.

### Verdict and score mapping (decided after builder check)

- "Latest run" always means the newest row for that `(model, task)` by `ts`.
- Reuse the UI-equivalent verdict mapping instead of a literal
  `status == "failed"`: `success` = status `measured` and `final_success=true`
  and viewable; `failed` = `measured` with `final_success=false`, or the
  pruned/no-output/empty downgrade; `not_measured` = status `not_measured`.
  Hard gates use this mapping.
- The headline score is the same as `reference-api.js`: use `penalized_score`
  when `repair_count > 0` and non-null, otherwise `first_pass_score` when
  non-null, otherwise `final_score`. This value is sent as A/B score, used for
  best/worst selection, the Pass 2 score table and the >0.2 cross-check.
  `null` means no score; if both sides are null there is no score winner.
- A side with no viewable output or no score is never sent to the judge as an
  empty excerpt. The controller resolves that task deterministically: if only
  one side has usable evidence, that side wins with flag `auto_win_no_evidence`;
  if neither side has evidence, the task is `tie` with flag `no_evidence`.
  Judge calls are skipped for those tasks.
- The check summary uses only `critical_failures` from the row. `debug.json`
  is an audit sidecar and is never read or sent as evidence or metadata.

### 2. Pass 1 — per-task judgement

- Use `build_blind_pair` with a deterministic seed derived from the job so A/B
  assignment is reproducible but unknown to the judge.
- Send only: task id/title, task prompt, A score and B score, short check
  summary (passed/failed/critical names, no model identity), and the two
  anonymized excerpts. Never send model ids, tok/s, load time or history.
- One call per task (the builder may batch up to three tasks per call; the
  response then is a JSON array). Requested JSON per task:
  `{"task": id, "winner": "A"|"B"|"tie"|"unresolved", "confidence": 0..1,
  "evidence_a": "<verbatim quote>", "evidence_b": "<verbatim quote>",
  "reason": "<short>", "score_conflict": true|false}`.
- Strict JSON parse with one retry using a stricter instruction; invalid output
  becomes `unresolved` with an error string. A non-tie verdict must contain a
  non-empty quote from the winning side; a missing/empty winner quote downgrades
  the task to `unresolved` with `no_evidence`. A losing-side quote is optional.

### 3. Controller validation (deterministic, no LLM)

- Self-judge guard: refuse the job if judge model is either candidate.
- Map anonymized A/B back to real model ids.
- Evidence check: normalise whitespace; every non-empty quote must be a
  substring of the excerpt it claims to come from. Otherwise set `unresolved`
  and flag `unsupported_evidence`; empty quote flags `no_evidence`.
- Hard gates: a candidate whose latest run has no viewable output, non-empty
  `critical_failures`, or failed status cannot win the task. If the judge chose
  it, downgrade to the other candidate or `tie` and flag `hard_gate`.
- Score cross-check: if the judge winner disagrees with the higher score by more
  than 0.2 and `score_conflict` is false, keep the judge verdict but flag
  `score_mismatch`. If `score_conflict` is true, show `judge_flagged_score`.
- A failed task judgement (invalid JSON, HTTP error or 300s per-call timeout)
  marks only that task `unresolved`; the job continues with the other tasks.

### 4. Pass 2 — overall synthesis

- Send the validated per-task verdicts (still labelled A/B), the score table,
  pass/fail counts, speed delta as a *relative* value only if needed for the
  rationale, and all conflict flags. One judge call.
- Requested JSON: `{"winner": "A"|"B"|"tie", "confidence": 0..1,
  "rationale": "<short>", "strengths": [], "risks": [],
  "task_disagreements": []}`.
- If the overall pick matches the majority of validated task wins, accept it.
  If it conflicts, do not silently override: show both, label the majority as
  `evidence_winner` and the judge pick as `judge_pick`, and flag
  `overall_task_conflict`.
- `unresolved`, `no_evidence` and `tie` tasks are excluded from the majority but
  remain in the result table. Majority = validated A wins vs B wins. If neither
  side has a strict majority, accept the judge's overall pick and flag
  `no_majority`.
- Strict mode (A/B order swapped second pass) is wired as an option but off in
  v1; a task that flips is marked `unstable`.

### 5. Persistence and API

- Append one JSONL record per finished job to
  `results/sandbox_ai_compare.jsonl`: job id, timestamp, model ids, scope,
  judge model, seed, per-task verdicts, overall verdict, flags, errors,
  duration. No database migration.
- In-memory job dict mirrors `_judge_jobs` for progress/poll.
- `POST /api/sandbox/ai-compare` with `{model_a, model_b, judge_model, scope,
  seed?}` → `{job_id, poll_url}`. Validate models exist, scope is
  `tests|runs`, judge is not a candidate.
- `GET /api/sandbox/ai-compare/{job_id}` → status `pending|running|completed|failed`,
  progress `{done, total, current_task}`, verdict or error.
- `GET /api/sandbox/ai-compare/history?limit=20` → recent JSONL records.
- Background work via `BackgroundTasks`, matching `/api/judge`.

### Operational decisions (decided after builder check)

- Candidate models come from `/api/models` and must have at least one viewable
  sandbox run; otherwise validation fails with "no evidence for model".
- The judge model comes from installed models excluding both candidates.
- One AI compare job runs at a time; a second POST returns HTTP 409 with the
  active job id. Per judge-call timeout is 300s; a timeout resolves only that
  task as `unresolved`.
- Strict A/B-swapped mode stays off in v1.

### 6. UI

- In `renderCompare`, add a mode switch: `Run vs run` (existing) and
  `AI model compare` (new).
- AI controls: model A dropdown, model B dropdown, scope segmented control
  (`all tests` / `all runs`), judge model dropdown that excludes A and B, and
  a `Run AI compare` button.
- While running show `task N/17` progress; on completion show an overall verdict
  card, then a per-task table with columns: task, A score, B score, score winner,
  judge winner, evidence quote, flags. A conflicts panel lists score/output/judge
  disagreements.
- Reuse existing toast, status pill and icon helpers. Minimal CSS only.
- Judge dropdown is populated from `window.__REF_MODELS` minus the two candidates.

### 7. Tests

- Unit: evidence pack (viewable, truncation, sidecar exclusion, best/worst
  selection, sha), blind pair mapping, quote validation (valid, hallucinated,
  empty), hard-gate override, score conflict flags, overall aggregation and
  conflict handling, JSON parse retry.
- API: job lifecycle with an injected fake judge, validation errors (judge is
  candidate, unknown model, bad scope), history read.
- UI: JS syntax, presence of AI mode controls and judge exclusion.
- CI uses the fake/heuristic judge; no real LM Studio call.

## Builder-check resolutions

The reviewer raised eight gaps; all were settled in the document above without
user input because they are implementation decisions, not product choices:

1. No-viewable/no-score tasks are resolved deterministically and skipped by the judge.
2. Verdict and "latest run" follow the existing API/UI mapping.
3. The score is the headline penalized/first-pass score from `reference-api.js`.
4. Unresolved tasks are excluded from the majority and do not fail the job.
5. Check detail is limited to `critical_failures`; `debug.json` is never read.
6. Candidate and judge universes are validated against installed models with evidence.
7. Jobs are serialized with a 300s per-call timeout.
8. A winner-side evidence quote is mandatory; the losing-side quote is optional.

These are designer calls, not open questions.

## Left to the builder

- Exact prompt wording, batch size (1 vs up to 3 tasks per call), HTML excerpt
  details, CSS polish, error copy, and the final copy for `unstable`/strict mode.
- Whether to default strict mode off in the first release (recommended) — the
  flag is wired either way.
