# WebUI replacement with OpenDesign reference — design

- Date: 2026-11-27
- Status: proposed (awaiting approval)
- Size: project

## Intent

Replace the current server-rendered WebUI with the visual and interaction
design from `C:\Users\DracieVajko\Downloads\index.html` (OpenDesign output),
and wire it to this project's existing FastAPI endpoints. Extra functions that
we already have (notably `lab mtp-models`, scheduler when available) must be
represented in the new UI. The user said the design in `index.html` is exactly
what they want; visual fidelity wins over preserving the old structure.

## Chosen approach

Direct drop-in: serve `index.html` as the root page, replace its inline fake
data and the single GitHub fetch with calls to our `/api/*` routes, keep all
existing API endpoints unchanged where possible. Old UI files are backed up to
`.local-tools/` before replacement, especially the user-modified
`ui/static/js/ui.js` and `sandbox.js`.

Rejected: modular port (slower, visual drift risk) and dual `/workspace` route
(not a replacement).

## Reference design tokens (must preserve)

Light: `--bg #f7f8fc`, `--surface #ffffff`, `--fg #111827`, `--muted #6b7280`,
`--accent #4f46e5`, `--border #dfe3ed`; dark: `--bg #0d1020`,
`--surface #151a2e`, `--accent #8b8cf6`, border `#2c3552`. Type: Inter for
display/body, IBM Plex Serif for headings, Geist Mono for code/data. Sidebar
248 px, topbar 64 px, radius 10/16/24 px, focus ring 4 px indigo. Views:
overview, runs, sandbox, models, summaries, compare, prism, artifacts, cli,
system; drawer, command palette, modal dialogs, toasts, comparison tray.

## Data mapping (reference fake data -> our API)

| View | Reference data | Our endpoint |
|---|---|---|
| overview | `state.runs`, stats | `/api/status`, `/api/stats`, `/api/models`, `/api/runs` |
| runs | run rows + detail drawer | `/api/runs`, `/api/runs/{id}`, `/api/runs/{id}/configurations`, pause/resume/delete |
| sandbox | sandbox runs/artifacts | `/api/sandbox/runs`, `/api/lab/sandbox-tasks`, `/api/sandbox/files` |
| models | model cards/detail | `/api/models`, `/api/models/{id}` |
| summaries | score summaries | `/api/judge/history`, `/api/runs/{id}/pareto` |
| compare | compare tray | `/api/compare`, `/api/judge` |
| prism | tool tests | external Prism 8101 health/endpoints (or honest empty state) |
| artifacts | artifact cards | `/api/sandbox/files`, `/api/sandbox/workdir-files` |
| cli | scripts/config | `/api/settings`, plus local CLI status (future) |
| system | GPU/status/update | `/api/status`, `/api/monitor/gpu-status`, `/api/version`, `/api/update/check` |

Extra functions (user decision 2026-11-27): the new UI must include real GUI
for both `mtp-models` and the scheduler. This requires two new read-only/CRUD
surfaces implemented in new router files: `/api/lab/mtp-models` returning the
existing service rows, and `/api/schedule/*` plus the scheduler backend from
its own design. The scheduler design must be approved before its UI can be
wired; until then the nav item stays honest but unavailable. `mtp-models` GUI
can be built immediately from the existing service.

## Constraints and non-goals

- Existing FastAPI contracts stay unchanged; the only new endpoints are the
  two explicitly approved extras (`mtp-models`, scheduler). If a reference
  chart needs a field the API does not expose, render an honest empty state
  rather than inventing data.
- All workflows that already exist on the backend must work from the new UI:
  start/pause/resume/cancel, apply preset/default, judge/duels, connect,
  websocket progress. Reference-only actions without an endpoint stay visibly
  unavailable.
- Existing HTML routes and deep links (`/history`, `/results/{id}`,
  `/settings`, `/lab`, `/models/{id}`, `/experiments`, `/sandbox`, `/brewery`)
  are retained as redirect/compatibility aliases — bookmarks must not break.
- Reference-only state without a backend (ratings, favourites, tags, personal
  winner, preferences, harness presets, custom scripts/tests) is stored in
  localStorage only. Actions that need a missing endpoint are visibly
  unavailable with a reason, never simulated.
- Loopback-only in this phase. No remote API-token UI; if someone opens a
  non-loopback bind, mutating actions explain that remote mode is unsupported.
- No model work, no optimizer runs during UI verification.
- Preserve dark/light toggle, keyboard focus, responsive down to phone.
- Keep the user's modified JS files backed up; do not silently overwrite them.
- The single-file reference is large; keep it as a source artifact under
  `docs/design/` or similar and generate the served template from it with a
  documented script, so future edits are reviewable.

## Verification

- Serve the app and compare key views visually against `index.html`.
- API smoke checks for each mapped view (no model loads).
- Existing pytest suite stays green; add JS/route tests if the repo has them.
- Report remaining gaps honestly (fake-data views without a real endpoint).

## Open items from the scheduler reviewer

The scheduler design still has 7 unanswered questions from the builder check;
they will be brought to the user separately. This WebUI design only reserves a
placeholder for that view.
