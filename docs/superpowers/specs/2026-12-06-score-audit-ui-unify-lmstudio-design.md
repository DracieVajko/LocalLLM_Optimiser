# Score audit, unified WebUI, and LM Studio defaults — design

Date: 2026-12-06

## Intent

The user wants to trust the numbers the optimiser reports, see them in a
consistent WebUI, and then have the best measured settings actually applied in
LM Studio. Three things were requested in one thread; they are ordered so a
later step never depends on an unaudited number.

1. Audit every existing sandbox score against the real outputs, especially low
   and high outliers.
2. Unify WebUI boxes/buttons/fields/fillers, add a read-only Ladder view, and
   add a Personal-winner button that loads the winner we already have.
3. Apply optimal speed settings and a sensible large context to LM Studio.

Non-goals: no new sandbox measurement runs during the audit phase, no score
changes without evidence, no redesign of the app's visual identity, no git
commit/push, and no edits to `results/`, `data/`, or benchmark evidence beyond
adding the audit report and fixing demonstrable scoring bugs.

Anti-goals: presenting a raw speed spike (Qwythos 46.0 tok/s, quality N/A) as a
model's headline; treating a model that can load a long context as one that can
recall from it; hiding failed/pruned artefacts behind a historical 100 score.

## Constraints

- Preserve `results/`, `data/`, `benchmarks/vision/`, and committed benchmark
  artefacts. Runtime history is evidence, not disposable clutter.
- WebUI layout claims must be checked in a full-size browser at 1440x900 and
  390x844, not in the OpenCode side panel.
- Writes to LM Studio defaults are external writes: dry-run first, keep the
  automatic backup, and apply only after the user sees the diff.
- The existing New-run button in the header remains the only entry point for
  new measurements; the Ladder page is read-only.

## Approaches considered

### Score audit
- **A (chosen): evidence join over existing history.** Join each sandbox row
  with its current artefact files, stored checks, scoring version, and UI
  verdict logic. Flag contradictions and review low/high outliers against raw
  output. Produce a report and fix only proven bugs.
- B: re-run every sandbox task with current code. Rejected for this phase —
  the user explicitly agreed to an audit without new runs, and it would take
  hours.
- C: spot-check a handful of outliers. Rejected as too thin for "all scores".

### WebUI
- **A (chosen): extraction, not redesign.** Pull the repeated `panel`, `btn`,
  `field`, `pill`, `badge`, `notice`, `section`, and table styles out of the
  inline template/JS into one shared CSS file; refactor call sites to use them.
  The app is an Operate surface: consistency and scanability win over novelty.
- B: introduce a component framework. Rejected — no dependency needed.
- C: full visual redesign. Rejected — would replace product truth and break
  the currently verified layouts.

### Ladder data
- **A (chosen): structured API over existing evidence.** New endpoint collects
  rungs from `results/ladder_contexts.md`, `ladder_picks.json`, and
  `context-explorer-*.json`, plus quality/timing and sandbox pass rate from DB
  and history. UI renders table/chart plus explicit warnings.
- B: render the Markdown file directly. Rejected — stale, unparseable and not
  actionable.
- C: compute ladder from DB runs only. Rejected — loses the ctx CLI evidence.

### Personal winner
- **A (chosen): "Load program winner" button** copies the current validated
  winner config from DB into the local personal winner, using the same shape
  the existing editor writes. Deterministic and needs no new source.
- B: parse `results/<model>-best.md` / Python summary. Deferred; not the source
  the user pointed at in the conversation.

### LM Studio application
- **A (chosen): existing winners + speed-aware context, applied with backup.**
  Use `lab save-default <run-id> --context <ctx>`, dry-run then apply. Context
  rule: largest ladder rung within 90% of peak, additionally capped by the
  largest rung with a passing recall probe where one exists. For Qwythos that
  means 32768, not 131072, because recall failed at 65536.
- B: re-optimise every model first. Deferred — some models have no winner, so
  they need a separate long-running batch with explicit approval.

## Decisions made in this conversation

- Order: audit → UI → LM Studio.
- No new measurement runs in the audit phase.
- Ladder is read-only; New-run stays in the header.
- The WebUI keeps its current visual language; only consistency is fixed.
- Personal winner v1 loads the program winner, not the Python Markdown report.

## Implementation outline

### Phase 1 — Audit
- Add `tools/audit_sandbox_scores.py` (or equivalent) that:
  - reads `results/sandbox_runs.jsonl` and the workdirs;
  - applies current API/UI verdict rules (measured + final_success + viewable
    artifact; pruned/empty = failed; no score for not-measured);
  - joins stored checks, `scoring_version`, artifacts, and raw output excerpts;
  - flags: score>0 with no viewable output, score=0 with all checks passing,
    critical failures on a pass, repair penalty mismatch, high outliers whose
    artifact is empty/pruned, and low outliers whose raw output is substantive;
  - writes `docs/audits/score-audit-2026-12-06.md` with a per-model table and a
    short list of concrete findings.
- Manually review the flagged rows and the top/bottom scores against raw
  outputs. Fix scoring/verdict bugs only with evidence and add regression
  tests.

### Phase 2 — WebUI
- Add shared CSS token/component layer; refactor workspace template and JS.
- Add `/api/lab/ladder` and a read-only Ladder view with model selector,
  rungs, chosen context, loss, recall warning, stable-vs-raw-fastest note, and
  optional info blocks (quality, TTFT/prefill, sandbox pass rate, VRAM fit).
- Add "Load program winner" button in the Model-detail personal-winner panel.
  It copies the config of the run the page already labels "Program best"
  (`bestRunFor`: highest-scoring run for that model). If a personal winner
  already exists, the click asks for confirmation before overwriting.
- Verify with full-suite tests, Ruff, `node --check`, inline-script ESLint, and
  full-size browser captures at 1440x900 and 390x844.

### Phase 3 — LM Studio
- Scope: installed LM Studio chat models only, not every DB model.
- Dry-run `save-default` for each installed model with a validated winner,
  using the audited context cap. A winner whose score the audit discredits is
  held back, not applied.
- Print the resulting field diff, then apply with automatic backups. The
  user's "aplikuj ty" authorises the write; the diff is evidence, not a second
  approval round.
- List models without a winner and ask before starting long optimize runs.

## What is left to the builder

- Naming of the CSS file/API endpoint and exact table columns are builder calls.
- Which optional Ladder info blocks are enabled by default follows the user's
  click selection in the visual companion; if none was selected, enable recall,
  stable-vs-raw-fastest, and quality.
- The final context number per model is derived from the audit result, not
  hardcoded here, except the Qwythos recall cap documented above.

## Builder-check resolutions (2026-12-06)

A fresh reviewer found six places where a wrong guess would matter. None
required a new decision from the user; the resolutions are:

1. **Ladder source authority:** `results/ladder_contexts.md` is newest and wins
   for the chosen context; `ladder_picks.json` is historical; the
   `context-explorer-*.json` files supply the rung values only.
2. **Recall cap:** only an explicit PASS recall probe creates a cap; a FAIL at
   rung N caps at the largest rung below N (Qwythos → 32768). If recall was
   never tested, do not cap — show "recall untested" as a warning instead.
3. **Historical scores:** never rewrite `results/sandbox_runs.jsonl`. Fix the
   code and publish corrected verdicts in the audit report; new rows inherit
   the fix. This follows the existing preserve-results rule. Both
   `final_score` and `penalized_score` are audited, but neither is mutated.
4. **Personal winner source:** use the same `bestRunFor` config shown as
  "Program best" next to the button; confirm before overwriting an existing
  personal winner; disable with a reason when there is no validated winner.
5. **save-default gate:** the user already said "do LM Studio to aplikuj ty",
   so no second approval turn is required. The dry-run diff is printed and
   backups are kept.
6. **Apply scope:** installed LM Studio chat models with validated winners
  only; models whose winner the audit discredits are held back. Models without
  a winner go to a separate, explicitly approved optimize batch.
