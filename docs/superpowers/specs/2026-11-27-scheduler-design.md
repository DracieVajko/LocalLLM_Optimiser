# Scheduler for model tests — design

- Date: 2026-11-27
- Status: proposed (awaiting approval)
- Size: project (multi-file: service, CLI, API, WebUI)

## Intent

Let the user schedule model work from CLI or WebUI: run a chosen test after a
delay or at a specific time/date (or daily/weekly), choose the models and test
type, and choose what happens after the job. Add quiet hours (nightly pause)
so nothing starts by accident during that window; active runs are paused when
the window begins and resumed when it ends. An explicitly user-intended run
may override the quiet window.

## User decisions already made

- Quiet hours: automatic jobs must not start inside the window; active runs
  are paused at the next safe boundary and resumed after the window. A run the
  user explicitly marks as intended (`force_during_quiet`) executes anyway.
- Jobs: all existing kinds — `optimize`, `ladder` (context-explorer),
  `sandbox`, `mtp` — with a concrete model selection and parameters.
- Repeat: one-shot by exact date/time or delay, plus daily/weekly recurrence.
- Post-job actions: continue with the next queued job (default), stop the
  scheduler, stop LM Studio, or exit the app. The latter three are explicit
  choices, never defaults.
- Architecture: app-owned scheduler (not Windows Task Scheduler), shared by
  CLI and WebUI.

## Rejected approaches

- **OS Task Scheduler / cron**: survives reboot but has no knowledge of the job
  lock, loaded models, pause/resume, quiet hours or post-job actions. Would
  duplicate the logic in a script.
- **Hybrid with OS autostart now**: two phases; autostart can be added later
  without changing the core service.

## Data model

`data/schedule.json`:

```
{
  "version": 1,
  "jobs": [
    {
      "id": "job-...",
      "kind": "optimize|ladder|sandbox|mtp",
      "models": ["qwen3.8-9b-distill"],
      "params": {"max_context": 131072, "preset": "quick"},
      "trigger": {"type": "delay|at|daily|weekly", "value": "...", "tz": "local"},
      "force_during_quiet": false,
      "post_action": "continue|stop_scheduler|stop_lms|exit_app",
      "enabled": true,
      "status": "pending|running|done|failed|cancelled",
      "created_at": "...", "next_run_at": "...", "last_run_at": "..."
    }
  ]
}
```

`data/schedule_state.json`: daemon pid/heartbeat, quiet window config
(`enabled`, `start`, `end`, local time), `quiet_active`, `paused_run_ids`,
last error. Atomic writes (temp + replace).

## Behaviour

- Daemon loop: `python -m lm_optimizer schedule daemon`, one process only,
  guarded by a lock file. Poll every 30 s.
- Due jobs are executed **sequentially**. The daemon builds the exact CLI
  command for the job kind and model, runs it, unloads models between jobs,
  records status and logs to `data/logs/scheduler.log`.
- Command mapping (builder call): `optimize` -> `lm_optimizer optimize ...`;
  `ladder` -> `lm_optimizer lab context-explorer ...`; `sandbox` ->
  `lab sandbox-all --model ... --tasks ...`; `mtp` -> `lab mtp --model ...
  --config <generated from DB best config with gpu_ratio>`. Job `params` is a
  typed dict per kind, not an arbitrary string bag.
- Job-lock/busy host (builder call): on a busy host or existing optimizer lock
  the job stays `pending`, logs the reason, and is retried on a later poll;
  it is never marked failed and the lock is never removed.
- Missed time (builder call): a one-shot job whose time passed while the daemon
  was down runs once on startup only if it is less than 30 minutes late;
  otherwise it is cancelled with a log. Daily/weekly jobs skip to the next
  occurrence.
- Prism/host guard (builder call): the daemon performs its own host check for
  every job kind before launch, because `lab` commands have no internal wait.
- Daemon lifecycle (builder call): the WebUI can start and stop the daemon via
  API process management; CLI `daemon` runs in the foreground.
- `run-now` (builder call): implies quiet override for that one execution and
  does not advance `next_run_at` of a recurring job.
- Quiet window: daily local-time interval. When it begins, the daemon writes
  existing pause flags for active `optimize` runs (safe boundary) and
  **terminates active `ladder`/`sandbox`/`mtp` child processes** (user decision
  2026-11-27), then stops launching new automatic jobs. Those terminated jobs
  are marked `interrupted` and restarted from the beginning when the window
  ends; the loss of partial work is accepted. Jobs with
  `force_during_quiet=true` are exempt.
- Post action: `continue` (default) advances the queue; `stop_scheduler` ends
  the loop after the job; `stop_lms` calls `lms server stop`; `exit_app`
  terminates the daemon. Explicit confirmation for the last three in WebUI.
- Recurrence: `daily` at HH:MM, `weekly` with weekday list + HH:MM; after a
  run, `next_run_at` advances. One-shot jobs become `done`.
- Safety: skip models not in `lms ls --json`, honour the local blocklist
  (Inkling, 74b), never download, never run two model loads at once, never
  remove another orchestrator's lock.

## CLI

New Typer sub-app `lm_optimizer schedule`:

- `add --kind --models --delay|--at|--daily|--weekly [--force-during-quiet] [--post-action ...] [--param k=v ...]`
- `list [--all]`, `cancel <id>`, `enable <id>`, `disable <id>`
- `quiet --enable|--disable --start HH:MM --end HH:MM`
- `status`, `daemon`, `run-now <id>`

## API and WebUI

New router `lm_optimizer/api/schedule_routes.py` included in `api/main.py`:
`GET/POST/DELETE /api/schedule/jobs`, `GET/POST /api/schedule/quiet`,
`GET /api/schedule/status`, `POST /api/schedule/run-now/{id}`.

New WebUI page `/schedule` with `schedule.html` + `schedule.js` (form for
kind/models/trigger/force/post-action, job list, quiet hours card, daemon
status). Only new files plus a nav link in non-user-modified templates; the
user's modified `ui.js` and `sandbox.js` stay untouched.

## Constraints and non-goals

- Local Windows machine, local time for triggers.
- No OS scheduler integration in this phase.
- No model work while Prism is busy; reuse the existing host guard where the
  underlying command supports it.
- No arbitrary shell command in a job; only the four known kinds.

## Verification

- Pure unit tests for trigger parsing, due calculation, recurrence advance,
  quiet-window overlap, force override, and post-action mapping.
- API tests with a fake scheduler service.
- CLI tests with a fake daemon loop (no real waiting).
- No real scheduled model run during tests.
