# Agent instructions — LLMOptimiser

Project-specific rules for agents working in this repository. They supplement
the global agent rules; the stricter rule wins.

## Setting up or using the app

To install, set up or use LLMOptimiser for a user (not to change its code), follow
`docs/AI_AGENTS.md`. Start with `python -m lm_optimizer agent doctor`.

## Web UI verification

- **Do not judge layout from the OpenCode side-panel preview.** Its width and
  aspect ratio differ from normal user usage and can hide overflow, wrapping,
  clipping and responsive-layout bugs.
- Check the UI in a **full-size browser tab/window** at a representative
  desktop viewport (for example `1440x900`) and at least one mobile width
  (for example `390x844`). For full-page evidence, capture a full-page
  screenshot.
- Use the side panel only for quick DOM/text checks (does the element exist,
  what does the API return). Never use it to accept or reject a layout.
- When a layout claim is part of a review, state the viewport(s) used and
  whether the check was full-size or side-panel.

## Local data hygiene — mandatory before EVERY commit and push

- GitHub gets a **completely clean application**: source, tests, docs and
  committed benchmark fixtures only.
- Never stage, commit or push local run data: `results/` (sandbox runs,
  bakeoff, history JSONL, artifacts, logs), `data/` (SQLite databases,
  hardware/capability snapshots, caches, reports, presets), `*.log`,
  `*.blend`, or any generated benchmark evidence.
- **Before every commit and push, wipe local runtime state** - hardware
  records, runs, sandbox artifacts, logs and caches. The machine-specific
  history must not survive into a commit.
- Verify with `git status --short` and `git diff --cached --name-only` that no
  path under `results/`, `data/`, `*.log` or generated artifacts is staged.
  Unstage and remove anything that slipped in before committing.
- No run records on GitHub under any circumstances: no sandboxes, no score
  histories, no hardware fingerprints, no agent work notes containing runs.
- `benchmarks/vision/` and the committed artifacts in `benchmarks/` are the
  only evidence allowed in the repository; they are source fixtures, not
  local runs.

## Other project rules

- Read `docs/DEVELOPMENT.md` before changing the repository layout or test
  commands; it documents both test roots, the optional external tools and the
  local-data directories.
- Do not commit or push without explicit user consent. Do not force-push.
