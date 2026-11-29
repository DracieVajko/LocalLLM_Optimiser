# WebUI Reference Replacement Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Replace the current WebUI with the OpenDesign `index.html`, wired to this project's API, plus GUI for `mtp-models` and the scheduler.

**Architecture:** Serve the reference HTML as the root template; a small JS adapter maps real API responses into the data shapes the reference UI expects. Old routes become redirects. New API router exposes `mtp-models`; scheduler API already exists.

**Tech Stack:** FastAPI + Jinja2 + vanilla JS (single-file reference), pytest, in-app browser.

**Spec:** `docs/superpowers/specs/2026-11-27-webui-reference-design.md`

## Global Constraints
- Visual fidelity to `index.html` wins; keep its tokens, layout, views, dark mode.
- No model work during UI verification.
- Existing API contracts unchanged except the approved new `mtp-models` router.
- Old HTML routes kept as redirects; bookmarks must work.
- No fake data where a real endpoint exists; honest empty/unavailable states otherwise.
- User's modified `ui.js` / `sandbox.js` preserved as backups.

## Tasks
- [x] Task 1: copy reference into `templates/workspace.html`, serve at `/`; old routes render the same template.
- [x] Task 2: add `static/js/reference-api.js` mapping `/api/models`, `/api/runs`, `/api/sandbox/runs`, `/api/status`, `/api/stats`, `/api/version` into reference globals; patch template to load it and render after data arrives.
- [x] Task 3: add `/api/lab/mtp-models` router + MTP view in reference UI.
- [x] Task 4: add Schedule view using `/api/schedule/jobs` already implemented.
- [ ] Task 5: wire real actions (start/pause/resume/cancel/apply/connect) — partially done; see report.
- [x] Task 6: browser screenshot verification + full pytest suite + docs/CHANGELOG.

## Review Focus
- Root page shows reference design, not old dashboard.
- No console errors; old routes redirect.
- Models/runs/sandbox rows come from API, not fake data.
- MTP and Schedule views render from real endpoints.
