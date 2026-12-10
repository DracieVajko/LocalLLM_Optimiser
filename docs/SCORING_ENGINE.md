# Scoring engine - audit and architecture

Status: audit + architecture, implemented. There is **one** scoring module,
`lm_optimizer/benchmarks/scoring.py`: the sandbox attempt score
(`sandbox_lab.evaluate_attempt` / `score_attempt`) now aggregates through it
(`weighted_ratio` + `HardGateEngine`) and the historical values of ungrouped
tasks are bit-identical (the exact-value reference tests pass unchanged).
Tasks that declare `score_weights` use the grouped profile in section 4.1;
Minecraft is the first one.

## 1. Audit of the current scoring

| Component | Where | What it does | Keep / extend |
|---|---|---|---|
| Sandbox attempt scoring | `services/sandbox_lab.py::evaluate_attempt` (`score_attempt` wrapper) | Weighted checks (0..1), a critical failure vetoes the attempt (score 0), returns score + failing + critical + groups | Keep semantics |
| Repair penalty | `sandbox_lab.repair_penalty` | 1.0 / 0.9 / 0.8 per repair attempt | Keep |
| Result aggregate | `SandboxResult.as_dict` | final_score, penalized_score, first_pass_success, tokens, timing, backend fields | Extend with evidence |
| Quality suite | `scoring/` | Normalisation + heuristic evaluator for the optimization benchmarks | Keep |
| Artifact validators | `blend_inspect`, `blender_render`, `png_stats`, `stl_check`, `stl_quality` | Independent measurements of the produced files | Reuse as evaluators |
| Evidence | check details, `mcp_calls.jsonl`, `debug.json`, `attempts[]` | Per-attempt tracebacks and metrics | Reuse |
| History | `sandbox_history`, SQLite, JSONL | Versioned run rows | Keep |

Weaknesses found:

1. There is no explicit result state: a load failure and a bad model look the
   same except for `not_measured` in some paths (now fixed for CAD and the
   managed server, but it is not a shared contract).
2. No hard-gate layer with a visible cap: the critical veto is binary and its
   reason is a list of names.
3. Scores carry no `evaluator_version`, so a future formula change cannot be
   told apart from an old result.
4. No reliability statistics over repeated runs (only the last attempt).
5. The failure classification (`TASK_FAILED` vs `ENVIRONMENT_FAILED` vs
   `TOOL_FAILED`) is implicit in free text.

## 2. Architecture

```
BENCHMARK EXECUTION      sandbox_runner / blender_mcp_agent / cad command
        |
ARTIFACT COLLECTION      read_workdir_files (text + STL latin-1)
        |
TECHNICAL VALIDATION     blend_inspect, stl_check, png_stats, html checks
        |
TASK-SPECIFIC SCORING    score_attempt checks (existing)
        |
QUALITY EVALUATION       stl_quality, pixel gate, visual judge (separate)
        |
RELIABILITY EVALUATION   reliability_report, pass@k, pass^k
        |
PERFORMANCE ANALYSIS     SandboxResult timing / tokens / RAM / VRAM
        |
FINAL AGGREGATION        ScoringEngine + HardGateEngine
        |
REPORT + EVIDENCE        BenchmarkResult.as_dict -> results/
```

Mapping to the spec's components:

| Spec component | Implementation |
|---|---|
| `ScoringEngine` | `benchmarks.scoring.ScoringEngine` (weighted, validated) |
| `ScoringProfile` | `benchmarks.scoring.PROFILES` (cad, blender, minecraft, web, writing, cybersecurity, visio, agent_reliability) |
| `MetricEvaluator` | the existing `score_attempt` checks + `stl_quality` + pixel gate |
| `HardGateEngine` | `benchmarks.scoring.HardGateEngine` + the existing critical checks |
| `ArtifactValidator` | `blend_inspect`, `stl_check`, `png_stats`, web validators |
| `EvidenceCollector` | `MetricResult.evidence`, check details, `mcp_calls.jsonl`, `debug.json` |
| `ReliabilityEvaluator` | `reliability_report`, `pass_at_k`, `pass_power_k` |
| `PerformanceEvaluator` | `SandboxResult` speed/token fields (kept separate from quality) |
| `ResultAggregator` | `sandbox_history` + `BenchmarkResult` |
| `ReportGenerator` | `results/*.json` + the Web UI |

## 3. Result states

`ExecutionStatus`: `passed`, `task_failed`, `environment_failed`,
`tool_failed`, `timeout`, `scoring_failed`, `unsupported`, `not_measured`.
Only a run whose artifact was checked can be `passed`/`task_failed`; a dead
backend is `environment_failed`, a broken MCP bridge `tool_failed`, and a host
without the required tool `unsupported`. Timeouts record whose time ran out:
the model's own work counts against it, an infrastructure stall does not.

## 4. Evidence contract

Every metric stores: name, raw evidence lines, normalised score (0-100),
weight, and the evaluator version. A high score is never produced by the
agent's own claim - only by a measurement of the artifact or the environment
state (block removed from world data, STL measured, scene file inspected).

## 4.1 Grouped scoring (score profiles)

A flat weighted ratio lets a long checklist outvote the thing a creative task
is actually about. A task can now declare `score_weights` and tag each check
with a `group`; the attempt score becomes the weighted mean of the group
scores:

```python
score_weights={"visual": 0.5, "functional": 0.3, "technical": 0.2}
```

- A group with no measured checks (no vision model, no browser) is dropped and
  the remaining weights are renormalised, exactly like an unmeasured check.
- A critical failure still vetoes the whole attempt to `0.0`.
- `evaluate_attempt` returns `AttemptEvaluation(score, failing, critical,
  groups)`; `score_attempt` stays the 3-tuple wrapper for old callers.
- `SandboxResult.score_groups` reports the breakdown next to `final_score`.
- Tasks without `score_weights` keep the flat `weighted_ratio`, so every
  historical score is unchanged.

Minecraft is the first profile (visual 50 %, functional 30 %, technical 20 %).

## 5. Hard gates

Configurable caps, reported alongside the original score:

| Gate | Cap |
|---|---|
| Required output missing | 30 |
| Invalid main geometry / cannot open | 30 |
| Application does not start | 20 |
| Critical security issue introduced by the fix | 20 |

`HardGateEngine.applied()` returns which gates lowered the score, for the
report.

## 6. Reliability

Repeated runs report mean, median, standard deviation, stability
(`100 - stdev`), success rate, `pass@k` (at least one of k succeeds) and
`pass^k` (all k succeed - the honest reliability number for agents). Both use
the unbiased estimator (Chen et al.).

## 7. Migration

1. **Done**: the engine module (weights, gates, states, facts, reliability)
   with unit tests.
2. **Done**: `score_attempt` delegates its aggregation to the same module -
   `weighted_ratio` for the exact 0..1 attempt ratio and `HardGateEngine` for
   the critical veto. Reference tests that assert exact scores (1.0,
   0.9433962264150944, ...) pass unchanged, which is the proof that no
   historical number moved.
3. Next: write benchmarks with `FactScorer` + an evidence-carrying evaluator;
   Minecraft with the Playwright interaction scorer (click a block, verify the
   world state changed).
4. Every new result stores `evaluator_version`; old rows are never re-scored
   silently.

Not done yet: the Playwright interaction scorer, the STEP/3MF validators, the
semantic fact evaluator (it needs a judge with quoted evidence).
