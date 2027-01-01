# Changelog

All notable changes to this project will be documented in this file.

## [Unreleased]

## [1.13.0]

### Added
- AI agents can set up and use LLMOptimiser: `agent mcp` is an MCP server with tools for the status, components, models, tests, the search for the best settings, and results. `agent doctor` checks the computer, `agent setup` installs what is missing, and `agent integrate` registers it in Claude Desktop, Claude Code, OpenCode, Codex, Cursor or Windsurf. See `docs/AI_AGENTS.md`.
- Tests that an agent starts wait in a queue and go on when the agent is closed.
- Online and local servers with an OpenAI-compatible API can be tested (`agent providers`). The key is entered only in a terminal, and paid tests need the user's permission and have a daily limit.
- Model ratings have their own page: graphs, a choice of models and tests, a table to sort, and what each model is good and bad at.
- Compare starts with the models, two or more, and then offers the tests all of them did. It says which one to keep and why.
- Delete results: ticked ones, all failed or passed, all of one model, or all of models that are no longer on this computer. The number and the models are shown first.
- Models can be searched and shown as a list or as one to four in a row, and each leads to all its results.
- A lost point has its reason. Each test shows the tokens read, thought and written, and how long each took.
- Result files open in their own program, such as an STL in the CAD program, or in their folder.
- Seven new tests of security and thinking. Their answers are proven in the test suite.
- Look: six colour themes, the size of elements, corners, the width of the menu and equal blocks.
- Best settings offers the largest context a model supports.
- Choose how often a model may try again: one take, while the score keeps rising, or a fixed number. In the window, on the page and with `--retakes none|improve|N`.
- Before a model hands in its work it looks at the result: its file, the browser's errors and, if it can see, a picture of the page. It may correct it up to three times. That is not a retake, and it learns nothing about the scoring. An error that is still there after it says it is done costs a retake.
- `llmoptimiser lab rescore` judges stored answers again after a change of the rules. No model is needed; the history is copied first.
- CAD tests come with a skill for their engine: Sculta's own, and short new ones for build123d and Autodesk Fusion. Skills stay limited to 3D tests.
- Settings > Safety & advanced > **Remove temporary files** shows the size of the leftovers and saved previews and removes them. Models, results and settings stay. It waits until a running task ends.

### Fixed
- uv is updated the way it was installed, for example with winget.
- Texts in the window can be selected and copied.
- When a model answers a repair with nothing, its earlier attempt still counts. Before, the whole test was thrown away as not measured.
- In CAD tests the model sees its part like a person would: its size and whether it falls into loose pieces. With Sculta it is also told that `z0` is the bottom of a part, not its middle.
- The Blender check uses the port set in `BLENDER_MCP_PORT`. Before, it always asked port 9876.
- With Sculta, the mounting plate test no longer asks for a Python script.
- A test now gives a model the same conditions as the chat of Unsloth or LM Studio: its own recommended settings and its own choice whether to think first. Before, the app set the temperature itself and switched thinking off.
- Thinking gets 16384 tokens of its own. Before, it used up the room for the answer, and long pages were cut off.
- The block game is now started and played for a moment: look, move, place and break a block. An error that comes only while playing lowers the score and is shown to the model. Before, only the opening page was looked at.
- What a model writes before and after its code no longer gets into the file. It showed on top of web pages and stopped Python and Sculta scripts.
- An answer that was cut off is finished wherever the test was started. Before, only the command line did that.
- The web tests ask in a few sentences, like a person, and leave the design to the model. The block world is now an original game with its own name and textures; it no longer has to use a given texture sheet.
- Picture tests use answers checked by hand: about 15 people in the market, and a three-seat sofa that is not a corner sofa.
- When a test lets the model correct its answer, the model now sees its own file. Before, it got only the error message and had to write everything again, with new errors.
- The best attempt counts and its file is kept. A correction that makes the page worse no longer turns a good result into 0 (scoring version 11).
- A Minecraft page that asks whether the atlas picture has arrived no longer stays empty, and no error from the browser gets lost on the way to the model.
- Right answers are no longer refused: other correct ways to put textures on blocks, `io sono andato`, "thumbs-down", a safe command kept in a variable, and values read within the same tolerance from a chart.
- One wrong word no longer makes the whole language test 0, the research test no longer asks for something its task does not mention, and bold text in answers about pictures is read (scoring version 10).
- Picture tests run with Unsloth, Strata and similar servers: the program is asked whether the model can see.
- The page's Overview, Runs and Summaries include the sandbox tests. Before, Overview and Runs were empty for most users.
- The page opens without waiting two seconds for an image server that is off.
- Models are shown by their own name, not cut to the name of their owner, and MTP models by name instead of a code. Tested models come first.
- The page fits a phone: tables, menus and cards no longer run off the screen.
- The window shows each part as soon as it arrives and says that it is loading. Before, one slow answer kept every page at zero, although the results were there.
- A game that reports an error in every frame no longer stops the test and everything queued after it.
- Opening the window or the page no longer starts LM Studio.
- The window has one grid: the same card edges and gaps, cards in a row equally tall, and Settings and the connection states in line with the menu. In a low window the whole menu fits.
- In the window, tables use the whole panel, the search box is in line with the buttons, and the last English texts are translated.
- When the program was closed or killed during a check of a page, a hidden browser kept running and its profile (about 14 MB) stayed in the temporary folder. The next start ends such a browser and removes leftovers older than a day. All temporary files are now called `llmoptimiser-...`.

## [1.12.2]

### Fixed
- The AI judge works again with a local model and with an API, from the command line and over the web API. It also reads answers with thinking or code fences and servers without JSON mode.
- `LM_STUDIO_BASE_URL` is used by the page and by the AI comparison, not only by the command line.
- Settings with a prefix in the `.env` file (`LM_STUDIO_`, `WEB_UI_`, `LOG_`, `OPT_` and others) are read. They were ignored before.
- Commands no longer stop with a character error when their output is redirected on Windows.
- The page of a model with a slash in its name opens. Before, it was not found.
- The server answers while it looks for the hardware for the first time.
- Settings > Components opens faster: installed programs are asked for their version once, not every time.
- Very large page numbers in the API no longer end with a server error.
- The page and the window no longer wait half a minute for the details of a model when LM Studio is off, and starting a run then says so instead of reporting a server error.

## [1.12.1]

### Added
- macOS disk images (`.dmg`) for Apple Silicon and Intel, and Linux packages (`.deb`) for x86-64 and ARM, next to the archives.

### Changed
- The Mac app carries an ad-hoc signature, which Apple Silicon needs to start it.
- A release is published only when the packages for every system are complete.

## [1.12.0]

### Added
- **Windows installer** (`llmoptimiser-windows-x86_64-setup.exe`) for the current user, without administrator rights, with a Start menu entry and an uninstaller, in nine languages. The ZIP stays available.
- **Results** page in the desktop window: every run with its output, thinking, checks, specs, task and files in one place, with charts, a table, filters and sorting. A running test can be watched live, word by word.
- **Connections** in Settings > Components: Blender and Autodesk Fusion with their state and one button to connect.
- Two 3D tests in Autodesk Fusion (`fusion_mounting_plate`, `fusion_shovel_handle`) over the MCP server of Fusion. Shapr3D is prepared and shown as planned until its makers release a server.
- One-click update: the window looks for a new version once a day (can be turned off), and *Update to ...* installs it and starts the program again. A git checkout without local changes is updated the same way.
- German, Polish, Hungarian, Ukrainian, Spanish and French are complete, as is Czech. A test keeps every language complete.
- Damaged components are recognised and can be repaired with one click.

### Changed
- CAD tasks run with uv and build123d. The separate `cad` program and its server are no longer needed.
- The Windows shortcut opens the program itself instead of a script. `install-app` therefore needs a built window.
- The Windows files carry their name, version and licence, and Microsoft Defender checks every Windows package before it is published.
- A release is published for Windows and Linux even when a Mac build is missing.

### Fixed
- Copying and pasting work through the clipboard support of the window itself, so a long text such as an API key is pasted whole.
- The program starts in about 3 seconds even when LM Studio is closed; before, it could wait about 30 seconds.
- CAD tests no longer lead the model to a Python module that does not exist (`cad`); the instructions now name what really runs, Python with build123d.
- Tests started with *New run* work with llama.cpp and Ollama; before, every one of them ended with an error. Both also show the answer while it is written, and a llama-server that already runs is used instead of starting a second one.
- Blender: when the open scene cannot be saved first, the test stops and nothing is cleared.
- Long texts no longer run out of the main buttons, and a failed action is no longer shown with a check mark.
- Models are shown by name also when the program that runs them is closed.

## [1.11.3]

### Added
- More UI languages: Czech (full), plus German, Polish, Hungarian, Ukrainian, Spanish, French (language selection wired in web + desktop; translations fall back to English where a key is not translated yet).

### Fixed
- Desktop window: Ctrl+C copy now also mirrors to the system clipboard when platform clipboard integration misses it (paste fallback kept).
- Components: clearer update errors for uv (self-update not available for non-standalone installs) and for in-use tool files (Windows "file is being used by another process").

## [1.11.1]

### Fixed
- Desktop window: Ctrl+V now pastes into Settings (API/endpoints/keys) and into every other text field. A small clipboard fallback covers Windows setups where the paste event did not reach the text input.

## [1.11.0]

### Added
- Slovak and English in the desktop window and in the Web UI. The language follows the system or the browser and can be chosen in Settings > General. Messages that the engine writes itself (details of an error, logs) stay in English.
- **Best settings** page in the desktop window: start, follow and stop a search for the fastest settings that still answer well. It uses the engine's own API and limits.
- Three first steps on the Overview page for a new user. They can be hidden and shown again from Settings > General.
- Reduced motion in the desktop window; it follows the system or can be set in Settings > General.
- Tests that fail when a visible text has no Slovak translation or when the contrast of a colour is below WCAG AA.

### Fixed
- The README said that a search for the best settings starts from the browser page. That page cannot start it; the desktop window and the command line can.

### Changed
- Pictures in the documentation show invented models, results and hardware.

## [1.10.0]

### Added - a program that needs no Python
- Ready-to-use packages for Windows, Linux and macOS (`release.yml`): the window plus its own engine, with SHA-256 checksums. Every archive is unpacked and started without Python before it can be published.
- The window opens at once and shows that the engine is starting. When it fails, it shows the reason, where the log is, and a "Try again" button.
- Settings > Shortcuts & about > Check for updates: downloads the new version from GitHub, compares its checksum and swaps the program files. Results and settings stay.
- The theme can follow the system.

### Fixed
- A browser that is too slow to draw a page no longer ends a sandbox run with an
  error; the picture check is reported as not verified.
- Refreshing no longer discards unsaved edits in Settings; only changed fields are saved, and a refused value is explained.
- Saved profile, quality threshold, repetitions, unloading, time limit, port and hardware values were never used by the engine. Now they are; environment variables still win.
- The engine only worked when it was started from the project folder.
- Buttons in the desktop window that did nothing were removed.

### Security
- The Unsloth key is hidden while typing, never returned by the API and encrypted for the Windows account (DPAPI). On macOS and Linux the database is readable by its owner only.
- The API accepts changes only from its own page (address *and* port), refuses cross-site reads and needs the token for every remote call.
- Programs are never started from the current folder.
- The engine no longer overwrites itself from an archive without a checksum. The program listens on this computer only, whatever was saved.

### Added - install, update and locate every component from Settings
- **Settings -> Components** (Web UI and desktop) lists LLMOptimiser, Blender, Blender MCP, CAD, Sculta, the browser, LM Studio, Ollama, llama.cpp, uv and Node with version, location, and Install / Update buttons. The same actions exist as `components list|install|update|path`.
- Nothing is contacted until "Check for updates" is pressed, and every install or update asks first. Commands are fixed argument lists for uv, npm, winget or Homebrew; where no supported installer exists the publisher's page is linked.
- A path to an executable can be set per component when it is not found automatically; the file is run once to confirm what it is.
- The component routes answer only to this computer. Assumption: anyone who can use this account locally may install its programs; put authentication in front before exposing the server.

### Fixed
- Self-update no longer overwrites a git checkout; it tells you to run `git pull --ff-only`.

### Added - native reasoning budget for the managed Unsloth server
- `UNSLOTH_REASONING_BUDGET=<tokens>` adds `--reasoning-budget` to the managed `unsloth run` command, so llama-server enforces the thinking cap itself (-1 unlimited, 0 immediate end). It is opt-in because it is a launch flag for the whole loaded model. Verified against the bundled llama-server's `--help`; unit tests cover the command mapping and the env parsing.

### Added - benchmark maturity, repeated runs and one sampling decision
- Each sandbox task reports a maturity status in `GET /api/lab/sandbox-tasks`: `verified` (ground truth checked), `calibrating` (real harness, few calibrated outputs) or `experimental` (known gaps, e.g. vision gold answers). Unknown tasks default to `experimental`; nothing is silently presented as verified.
- `lab sandbox --repeat N` runs the same task N times and reports median, mean, spread, a bootstrap 95 % interval (only from 3+ scored runs) and the pass count, instead of one number from one run at non-zero temperature.
- One sampling decision for the CLI and the API (`sampling_temperature`): creative HTML tasks use 0.7, everything else 0.0. The API used 0.2 for non-creative tasks while the CLI used 0.0; Blender stays deterministic because its output is JSON tool calls.

### Added - Minecraft creative + iterative benchmark
- The Minecraft prompt is now a short creative brief (goal, Three.js CDN, atlas handshake, orbit/zoom, place/destroy). It no longer prescribes trees, a cabin, a palette, a HUD or any object count; the model designs the world.
- New `minecraft_iterate` task and `lab sandbox-iterate` command: the creative world first, then natural follow-ups (animal, clouds/day-night/shadows, weather/ambient detail), scored after every step. `--start-from` improves an existing HTML file; `--instruction` replaces the default follow-ups.
- Minecraft checks are grouped and scored as visual 50 %, functional 30 %, technical 20 % (`score_groups` in the result and history row). An unmeasurable group is dropped and the weights renormalise; critical failures still veto to 0.
- The optional vision judge now asks a task-owned question about polish (not "is there a house"), and it uses the configured backend instead of always constructing an LM Studio client.
- Minecraft output budget 8192 -> 12288 (iterations 16384); timeout 1200 -> 1800 s.
- The repair loop no longer pastes a complete working `index.html` template into the feedback; it gives hints only.
- `prompts/system/minecraft_world_prompt.md` rewritten to describe the live task instead of the old flat-cube auto-orbit prompt.

### Added - Unsloth Desktop inference provider (phase A)
- `unsloth` backend for benchmark, sandbox, quality and compare against Unsloth Desktop's authenticated OpenAI-compatible API (`http://127.0.0.1:8888`), with `unsloth_url` / `unsloth_api_key` settings (key masked like `api_token`) and `UNSLOTH_API_KEY` fallback.
- Unsloth owns loading: load is a verified no-op returning `loaded_config=None` (verification `UNKNOWN`, never `MATCH`), unload always refuses, and the host guard reuses the resident model instead of demanding an empty host.
- Real TTFT and decode speed are measured by streaming the reply; prompt tok/s stays an explicit estimate. Load-config optimize is refused with exit code 2 until phase B.
- Live-checked on Qwensploit 9B (9/9 benchmark tests, 17 tok/s) and Qwen4-35B-A3B at 64K context (7/9, 5.4 tok/s).

### Fixed - score audit and WebUI consistency
- Sandbox score audit over all 272 stored rows against their artefacts: 67 high-outlier-unviewable, 16 low-outlier-substantive and 80 pruned-but-scored findings, 0 code-fix findings; no history row was rewritten.
- Read-only Ladder view fed by `/api/lab/ladder`, with Markdown source authority and a recall cap (Qwythos 32768 because 64K recall failed).
- Shared `workspace-components.css` extracted from the inline stylesheet, and the 390px horizontal overflow removed (`minmax(0,1fr)` grids, wrapping toolbar, compact topbar).
- "Load program winner" button copies the Program-best run config into the personal winner after confirmation.
- LM Studio defaults applied for six installed models with backups and read-back; gemma/swift context reduced to 65536 after live checks showed equal speed and a much faster load.

### Fixed — review package 1c64bce8 follow-up
- Verified the reported Model-detail `scored` crash is already fixed on current `main`; added an inline-script `node --check` test and CI ESLint `no-undef` so the class of regression is caught before release.
- Consolidated the embedded Minecraft texture atlas from four identical copies to one and pinned its decoded PNG SHA-256 (3,714 bytes).
- Re-verified the other P0/P1 claims against current code: vision/render skip tri-state, per-task output budgets, loopback blocking, non-simulated load state, bounded min-speed/watchdog settings, CSP and inert focus handling are already in place.

### Fixed — repository quality audit
- Sandbox generation now honours the task timeout: `min_speed` caps the chat request and a timed-out POST is not retried. API and CLI use the same cap.
- `ModelGate` unloads a wrong-context engine before failing, so a bad instance cannot block every later model with "no free model slot".
- A Chrome/screenshot crash is recorded as `not_measured`, not as the model's 0.0 quality result.
- HTML sandbox rendering blocks loopback (`127.0.0.1`/`localhost`), closing the path from model HTML to the local API or LM Studio.
- A CLI model-gate failure is recorded as `not_measured` instead of a measured 0.0.
- The API sandbox job resolves the validated winner context (or safe minimum) instead of hard-coding 8192; CLI and API share `services/sandbox_context.py`.
- Removed stale local agent scratch (`.opencode/sdd-reports`, `.claude/skills/desloppify`), ignored agent workspaces, and removed unused/duplicate imports (Ruff `F401`/`F811`).
- README documents the AI compare mode and no longer repeats the Node.js prerequisite.

### Added — AI compare mode
- Compare two models across all sandbox tests (or all runs) with a two-pass blind AI judge: per-task verdicts first, then an overall synthesis.
- The judge receives both scores and output excerpts, anonymized as Candidate A/B; it cannot be one of the candidates and never sees model identity, size, speed or history.
- Every non-tie verdict must quote the supplied output verbatim; quotes are validated, hard gates (critical failure or no viewable output) override the judge, and score/output/judge conflicts are shown explicitly.
- Background API jobs (`POST/GET /api/sandbox/ai-compare`) with progress polling and a JSONL verdict log; the workspace Compare view has a dedicated AI mode with a per-task conflict table.
- Scoring rubric version is unchanged; this only adds a judge over existing results.

### Fixed — sandbox verdicts, reasoning leaks and security rubric
- A sandbox result is a pass only with a non-empty, viewable artifact. Pruned, empty and sidecar-only runs are downgraded to failed/not measured in the API and the UI; the audit of 167 latest rows downgraded 31 stored successes that had no surviving primary artifact.
- Audit sidecars (`model_output.txt`, `thinking.log`, `debug.json`) are excluded from scoring. `research_synthesis` now declares `output.txt`; previously `artifacts=()` let sidecars and `debug.json` satisfy checks, which is how a reasoning-only Inkling reply scored 1.0.
- Reasoning preambles are trimmed from prose artifacts, a critical `no_reasoning_leak` check covers research/vision/security/text tasks, and a reasoning-only reply is recorded as `not_measured`. The historical Inkling research and vision false passes now score 0.
- Sandbox models are grouped success-first; failed/empty models are hidden by default, Failed/Not measured sections are folded, and each model header shows pass/fail counts, average score and decode/load performance.
- Security review benchmark rebuilt with four easy and seven subtle vulnerability classes, an easy-coverage gate, weighted findings, fixed-code quality checks and partial credit. A complete review scores 1.0; an easy-only review with a fix scores 0.519; a missing fixed code or reasoning-only reply is vetoed.
- Company-website runs choose one of six creative briefs and use temperature 0.7 in both API and CLI paths; other sandbox tasks keep deterministic sampling.
- Scoring rubric version is now 8, so legacy rows are never averaged with the new verdicts.

### Fixed — engine audit, alignment and debug console
- Ruff fatal checks (`E9,F63,F7,F82`) are clean: fixed undefined `result` in `lab score-report`, module-level `_task_version`, and missing `sandbox_rows`/`latest`/`tasks` in the bake-off summary.
- Unified vertical alignment: toolbar controls, table headers, pills, status cards and modal motion now share one rhythm; buttons/icons stay centred at all widths.
- Added a hidden Diagnostics panel in CLI & scripts with a session console (console errors/warnings, unhandled rejections and failed `/api/*` responses), Copy log, Copy diagnostics JSON and Clear.
- Run detail now shows an at-a-glance verdict card (passed/failed, score, critical failures, repairs for sandbox; validated winner and threshold for optimise). Cache-buster v30.

### Fixed — honest hardware values in the UI
- `/api/status` now reports a real CPU marketing name (WMI/PowerShell on Windows instead of the raw `AMD64 Family ...` identifier) plus available RAM and disk total/free space; the dynamic fields refresh on every read.
- Removed the fake `null GB free`, `0 GB free`, `VRAM snapshot · editable in Configuration` and stale "Build / Python" placeholders from Overview and System info; GPU now shows the real driver/CUDA version and GPU-reported VRAM.
- HTML responses are served with `Cache-Control: no-store` so a stale cached page cannot display old hardware values. Cache-buster v29.

### Fixed — responsive layout and alignment polish
- Consolidated conflicting grid rules: snapshot is 6/3/2/1 columns, KPIs 5/3/2/1 across desktop/tablet/phone; no mixed 4/5-column leftovers.
- Removed horizontal page overflow on 390 px screens; topbar degrades to icon-only New run, long hardware strings wrap instead of widening the page.
- Icons use consistent flex centring with 8 px gaps in buttons, nav and icon buttons; modal, artifact cards, endpoints and compare tray wrap cleanly on narrow screens. Cache-buster v28.

### Added — real New run from the WebUI
- "New run" is back, backed by `POST /api/lab/sandbox-run`: choose a real sandbox task and model, follow the real job status, then open the recorded run. No random or fabricated results.
- Kept only in the global topbar to avoid a duplicate button in the Sandbox header.
- Runs view now lists benchmark runs only; sandbox runs live exclusively in Sandbox, removing the duplicated listing.
- The API sandbox job now acquires its model through ModelGate (and releases it afterwards) instead of calling chat on a cold server, so a web run really loads and unloads the model.
- Loaded-model detection reads live backend instances first; a stale client cache no longer hides a model loaded by another process. Cache-buster v26.

### Fixed — removed simulated UI workflows
- Removed the fake run generator (random scores/output) and "Run here" fake script/test results; CLI and custom-test rows now only copy real commands.
- Artifacts view no longer shows sample files that do not exist: it lists real Prism outputs and recent sandbox artifacts with popup preview and new-tab links. Cache-buster v24.

### Fixed — artifact previews and honest render checks
- Sandbox artifact cards now offer a real modal preview iframe plus a "New tab" link; Copy link and Download use the real artifact URL. Prism outputs gained the same popup/new-tab actions.
- Fixed a generated `minecraft_world` artifact (`hight` → `height`) that rendered a blue blank canvas; original kept as `.broken-backup`. The voxel scene is now visible in the preview popup.
- `renders_content` no longer counts skipped verification (no browser, failed screenshot) as a pass, and canvas screenshots strip CSS borders before classification so a border cannot fake content. Cache-buster v22.

### Fixed — real providers, Prism tool tests and settings
- API status/models/load/unload/chat now honour a provider override (LM Studio, Ollama, llama.cpp) with per-provider URLs in settings. The LM Studio path stays unchanged; llama.cpp gained protocol-compatible aliases.
- Tool Tests run real Prism requests (OCR, caption, upscale, colourise, restore, TTS and ASR), save outputs under `results/prism/` and display real output, artifacts or errors. No simulated timings remain.
- Sandbox artifact tab renders real on-disk files with working links instead of crashing on unrecognised sample ids.
- Loaded-model polling only re-renders when the loaded set actually changes, so clicks and form input are no longer interrupted every 10 seconds.
- Settings round-trip handles empty optional numeric fields; switching providers clears the stale offline cache.
- Inkling 2 Mini is excluded from all UI model workflows. Cache-buster v21.

### Fixed — WebUI reference pass
- Run detail no longer crashes on a missing config; real run values are shown.
- Sandbox view shows only sandbox runs, with honest empty state and no fake outputs.
- MTP view split into built-in MTP and draft-model speculative sections.
- Schedule view has a "New job" form posting to `/api/schedule/jobs`.
- System info reads live loaded models via `/api/lab/loaded-models`, rounds memory to 2 decimals, adds endpoint re-probe and removes NaN storage percentages.
- CLI & scripts gained service settings (endpoints, provider override, defaults) via `/api/settings`.
- Artifacts view explains that preview opens existing local files; Summaries duplicated overview and was removed from the nav.
- Cache-buster bumped to v19; full suite 1909 passed.

### Changed — WebUI replaced with OpenDesign reference
- Root page and legacy routes now render `ui/templates/workspace.html`, built
  from the OpenDesign `index.html` design (sidebar, topbar, panels, dark mode).
- `static/js/reference-api.js` maps real API data into the reference UI:
  models, runs, sandbox runs, status/stats/version, MTP capability and
  scheduler jobs. No fake run data where an endpoint exists.
- New `/api/lab/mtp-models` read-only endpoint; MTP and Schedule views added to
  the sidebar. Original modified `ui.js`/`sandbox.js` backed up under
  `.local-tools/webui-backup-20261128/`.

### Added — app-owned scheduler
- `lm_optimizer schedule` sub-app: add/list/cancel/enable/disable/quiet/status/daemon/run-now.
- One-shot (`delay`, `at`), daily and weekly triggers; quiet hours with safe optimize pause and terminate/restart for ladder/sandbox/mtp, plus explicit `--force-during-quiet`.
- Sequential daemon with host/lock retry, post-job actions, state in `data/schedule.json` / `data/schedule_state.json`, and API under `/api/schedule`.
- Docs: `docs/cli/scheduler.md`.

### Added — `lab mtp-models` capability listing
- Read-only `python -m lm_optimizer lab mtp-models` lists local models with
  built-in MTP support, existing A/B results, recommendation and the exact
  command to test a selected model. Supports `--all` and `--json`.
- Sources: `lms ls --json`, LM Studio GGUF metadata cache (with preserved
  backup fallback), `results/mtp-ab-*.json`, and measured DB configs with
  `gpu_ratio`. No model is loaded and no test is started by the listing.
- Docs: `docs/cli/mtp-models.md`.

### Added — built-in MTP A/B (additive post-winner test)
- `lm_optimizer/services/mtp_ab.py`: compares MTP off vs on at the validated
  winner config with no separate draft model. Records median tok/s, TTFT,
  VRAM and the applied echo; a comparison is valid only when the baseline echo
  proves MTP was off and the MTP arm proves it was on.
- `optimize --mtp-ab`: additive tail after final validation/sandbox/artifact.
  Stores the report in `benchmark_params["mtp_ab"]` and
  `results/mtp-ab-<model>-<run>.json`; never changes the winner or run status.
- `lm_optimizer lab mtp`: standalone A/B from a run winner (`--run-id`) or a
  user config (`--config` + `--model`), with `--context`, `--max-tokens`,
  `--reps`, `--probe-tokens`, `--output` and `--json`.
- CLI load channel now carries MTP/parallel flags (`lms_cli.cli_load` +
  `control_adapter`), so winners with CLI-only `gpu_ratio` can be measured too.
- Docs: `docs/cli/mtp-ab.md`. Tests: `test_mtp_ab.py`, `test_cli_load_mtp.py`,
  `test_optimizer_mtp_tail.py`, `test_cli_lab_mtp.py`.

### Added — bonsai 2.5 defaults + overnight re-run orchestrator
- `set_threads()` in `lmstudio_defaults.py` writes `llm.load.llama.cpuThreadPoolSize`
  to a model's LM Studio defaults (GUI-only setting, backed up like the KV setter).
- Ternary Bonsai 2.5 defaults set to KV cache `q4_0` and 8 CPU threads, verified
  via `read_load_defaults`.
- `tools/overnight_rerun.py`: sequential, resume-safe re-run of failed/unfinished
  ladders, sandbox tasks and optimize jobs, with Prism/GPU idle guards and a
  checkpoint state file. Includes the newly downloaded Inkling and Bonsai 2.5.

### Added — model thinking logs + full raw text in sandbox
- The sandbox runner now retains model text that was previously discarded: every
  reply is appended to `model_output.txt` in the run workdir (including the
  reasoning preamble that `extract_payload` strips before writing the artefact),
  and the model's separate thinking/reasoning channel is appended to
  `thinking.log`. Both are per-attempt with `===== attempt N =====` markers.
- `GeneratedText` (a `str` subclass carrying `.thinking`) lets the CLI and API
  generate callbacks pass the thinking channel to the runner without changing
  scoring; plain-string callers keep working. Sidecars are never scored and are
  not added to `task.artifacts`.

### Fixed — Claude WebUI review (round 6) + sandbox UI
- **N8**: `Request` is imported in `api/routes.py`; the web app starts again.
- **N9**: `GET /api/blender/detect` became `POST` so a cross-site GET cannot trigger a third-party add-on install; the Settings card sends a POST.
- **N10**: the Blender card now shows the honest "Direct TCP — no config file needed" note instead of "config written to undefined"; `apply_config` returns a `path: None` field.
- **Ladder fill probe**: the fill question now has its answer (a needle) in the filled text and the result is a real retrieval check (`score_retrieval` on the needle key), not "reply was non-empty". `max_output_tokens` raised to 128 so reasoning models can answer.
- **Ladder fill levels**: `FILL_RATIOS_FAST` expanded to `(0.0, 0.1, 0.25, 0.5, 0.75, 0.9)` so one run finds the retrieval threshold; `--detailed` still adds `0.98`.
- **Sandbox history**: pass/fail columns and totals (excluding `not_measured` rows), a per-model pass-rate bar chart, and Vision tasks grouped as one "Vision" test with a per-image card grid that opens each image's run separately.
- **Sandbox previews**: image artifacts (PNG/JPG/GIF/WEBP) render as thumbnails via the new `GET /api/sandbox/image` endpoint (traversal-safe, raw bytes) instead of a bare filename list; run detail can open in a full-screen popup (Esc/backdrop to close).
- **Frontier/API runs**: the pass-rate chart and image thumbnails also apply to frontier models, so a screenshot-heavy run shows pictures instead of a list.

### Fixed — context ladder robustness
- **Load fallback**: the context ladder now retries a failed load with a lower GPU ratio and batch size (4 candidates, not 24), logs every attempt, and stops immediately when the same guardrail/engine failure repeats.
- **Long-prompt timeout**: `chat_completion(timeout_s=...)` lets context fill/retrieval probes wait up to 30 minutes for a very large prefill instead of the 300 s output-derived default.
- **Honest model failures**: LM Studio guardrail refusals and `llama-server` engine crashes are reported as `FAIL_LOAD` with the exact reason instead of a generic OOM.

### Fixed — WebUI review (31 defects)
- **Results**: no winner is inferred from `score || 0`; a validated winner requires `best_config_id` plus a measured composite. Running/paused runs no longer render as "unsuccessful".
- **Results**: prompt, thinking, model output and judge verdicts are HTML-escaped (XSS fix).
- **Results**: comparison rows parse `.3f`-style formats correctly; a shared `fmt()` distinguishes `0` from "not measured"; missing metrics show `—`, never `undefined tok/s`.
- **Results**: score breakdown ("why this won") shows components, weights, excluded measurements, scoring version and the run-relative caveat; first-pass-aware sandbox history columns added.
- **Results**: config shape is read from `c.config.*` consistently (table, charts, Pareto cards, tooltips); chart Quality tooltip reads `quality`; chart buttons bind once.
- **Results**: Ask Judge reads `data.models`, copy-JSON has a real listener, polling stops on 404/after a bounded number of attempts, per-model winners accept an object or a list, Local backend never keeps a cloud model.
- **History**: listeners bind once; filters and refresh re-render and re-attach every table/bulk handler; `const rel` reassignment crash fixed; sandbox detail uses `run-id` and a valid `<table>`; re-run carries the original advanced settings.
- **Settings**: single event binding, API token no longer echoed into the page, numeric-looking tokens stay strings, hardware overrides prefill and can be cleared, unimplemented reset/export/import are disabled with a reason.
- **Dashboard/WebSocket**: `wss://` on HTTPS, intentional disconnect no longer reconnects, `r` no longer blocks Ctrl/Cmd+R, history/settings use real navigation, beforeunload skips the intentional results redirect, optimize-all waits for a terminal status and carries advanced settings.
- **Model detail**: reads `?optimize=`, TTFT falls back to `avg_ttft_ms`, correct median for even samples, error state with retry instead of a permanent "Loading…".
- **Sandbox**: previews use `sandbox="allow-scripts"` (no same-origin), duel polling reports elapsed time and tolerates transient errors, A and B must differ.
- **Global**: unified navigation on all pages with automatic active state, mobile hamburger menu, pinned CDN versions, missing dark-mode colour classes, shared HTML escaping, unclosed table markup fixed.

### Changed
- **One web implementation**: removed the deprecated `ui/web.py` plus its legacy `optimizer/engine.py`, `storage/checkpoint.py` and `benchmark/runner.py` stack. `api/main.py` is the only web app and `services/optimizer.py` the only orchestrator; the two import cycles they caused are gone.
- **No GPUtil dependency**: GPU discovery now uses `nvidia-smi` (and `rocm-smi` on Linux); the unmaintained GPUtil package was removed from `pyproject.toml`.
- **Localhost-only by default**: `web_main` refuses a non-loopback bind unless `LM_OPTIMIZER_ALLOW_REMOTE=1`, matching the unauthenticated local-tool threat model.
- **Typed settings and shared workflow**: `AdvancedSettings` now owns advanced-settings defaults, and `services/optimization_workflow.py` is the single composition point for the CLI, API and auto-run (`build_optimizer`, `run_optimization_workflow`). Benchmark service wiring can no longer drift between entrypoints.
- **Visible tolerated failures**: 128 `except Exception: pass` blocks were replaced with `log_best_effort(...)`, which logs the operation, error and traceback at debug level. The layer error contract is documented in the client, benchmark and repository modules.
- **Typed LM Studio defaults**: the defaults document uses `DefaultsDocument`/`DefaultsField`/`DefaultsChange` TypedDicts; raw `Any` remains only at external judge/OS payloads.
- **Test markers**: root `conftest.py` marks `lm_optimizer/tests/` as `unit` and `tests/` as `integration`, so `pytest -m unit` / `-m integration` split the 1,500+ suite reliably.

### Added
- **Scoring version stamp** (WP-0): new `lm_optimizer/scoring/version.py`
  `SCORING_VERSION = 5`, stamped onto every new `sandbox_runs.jsonl` row,
  `quality_json.details` and `runs.benchmark_params_json`. Legacy rows without
  the field are classed `scoring_version = 0` and must never be averaged with
  versioned rows. Add `tests/test_scoring_version.py`.
- **Repair loop no longer leaks the answer** (WP-1): `SandboxCheck.hint` and
  generic feedback; vision tasks get `max_repair_attempts=0`; `first_pass_score`
  stored alongside `final_score`/`penalized_score`; answer-bearing check names
  renamed to neutral ids (e.g. `counts_twelve` -> `counts_target`). Add
  `tests/test_repair_feedback_no_leak.py`.
- **Reasoning correctness** (WP-2): `medium_reasoning` now grades the actual
  answer (extracted from the final sentence) instead of word count + keyword
  hunt. Added `expected_answer` to `BenchmarkPrompt`/`BenchmarkCase`, 4 new
  reasoning items, `answer_correct` critical check, think-tag stripping. Add
  `tests/test_quality_reasoning_correctness.py`.
- **Fill-ramp ladder** (context explorer Phase 2/3): new `fill_ramp.py` with
  `fill_ramp_ratios`, `max_usable_fill`, `ramp_stopped_reason` for gradual
  lorem-ipsum fill testing. Add `tests/test_fill_ramp.py`.
- **Coding task grades the code** (WP-3): the prompt no longer demands
  impossible O(1) extra space; `code_runner` writes `solution.py` and loads it
  from a separate `runner.py`, so `from __future__` and module docstrings work;
  hidden 200k-element performance cases reject O(n^2); syntax is checked with
  `ast.parse`; the module shape (imports, docstring, one function) is an AST
  check. Removed the `has_complexity`/`has_sort` keyword hunts and the dead
  `stop_sequences` (`stop` is rejected by the server). `SCORING_VERSION` -> 6.
  Add `tests/test_code_runner_hidden.py`.
- **Context-speed ladder**: every speed run now ends with a doubling ladder (2k, 4k, 8k, 16k, 32k, 64k, 128k, 256k, clamped to the model limit) measured on the fastest config. Each rung is a real load + short speed probe; the first load failure ends the ladder. Results persist on the winner and in phase params, and resume continues from the last measured rung. Skip explicitly with `--skip-phases context_speed`.
- **Per-model depth questions**: `optimize` and `auto` ask once per selected model (quick / standard / full / benchmark / skip) instead of a chain of yes/no prompts. `auto` also accepts `--model-detail pattern=level` for unattended runs and `--no-ask-tests`.
- **User speed threshold for max context**: `--min-context-speed` (Phase B) stops the optional absolute-maximum context search when a rung falls below the given tok/s or fails to load; prompted on a TTY when omitted.
- **Experiments run automatically when available**: RoPE, CPU-MoE and speculative probes no longer ask yes/no; explicit `--no-enable-*` still forces them off.
- **Load-response resilience**: when LM Studio loads a model but withholds the HTTP response, the client now polls the loaded instances and accepts the real server echo instead of stalling for the full request timeout. The host is also cleaned before the echo probe so a leftover model cannot block it.
- **Test manager + recommender** (integrated in `lab`): `lab test-manager` (intelligent ordering, MoE before dense, VRAM floor 250-500MB, partial results, assistant opt-in via `.env`); `lab recommend`; `lab clean`; `docs/specs/2026-10-28-test-manager-design.md` approved; no web access by default; folder-bound isolation.
- **Persistence loop**: timestamped backups (`optimizer-backup-<utc>`), keep newest 10, legacy `.optimizer-backup` recognized; `lab diff-default`, `lab restore-default`, `lab verify-default`; `GET /api/model-default`, `GET /api/runs/{run_id}/default-diff`, `POST /api/model-default/restore`, `POST /api/runs/{run_id}/verify-default`, `POST /api/runs/{run_id}/save-default?verify=true`; Results-page diff before save; model-detail "LM Studio default" card.
- **Persist the winner in LM Studio**: `lm-optimizer lab save-default <run-id>`,
  `POST /api/runs/{run-id}/save-default` and a Results-page **Save as LM Studio
  default** button write the validated winner into
  `~/.lmstudio/.internal/user-concrete-model-default-config/<model>.json`.
  The merge preserves unknown keys/presets, writes atomically, backs up the
  previous file, supports `--dry-run`, and never overwrites unreadable files.
  Verified live: `contextLength`, `llama.flashAttention` and
  `offloadKVCacheToGpu` are applied on the next load without an LM Studio
  restart. Config-export instructions updated accordingly.

## [1.8.0] - 2026-10-27

### Added
- **Presets** (`quick`, `standard`, `thorough`, `custom`) with frozen budgets persisted in `benchmark_params.resolved_settings`; resume restores them verbatim
- **Speed floor** (`--min-generation-tok-s`, default 2.0; `--no-enforce-min-generation-speed`) with explicit `NO_CONFIG_MEETS_SPEED_FLOOR` and a visible fastest diagnostic candidate
- **Stage selection** (`--stage`, custom preset) with dependency warnings; `--optimize-context` wins over a preset without the context stage
- **Context strategies** (`winner`, `gpu_resident`, `model_first_kv_cpu`, `system_spillover`) gated by capability/CLI channel
- **Scheduled artifact test** (`--artifact-test <builtin|custom:path>`): runs last on the exact winner, records applied config/echo, score only with checks, exposed for history/compare
- **Config export**: `GET /api/runs/{id}/export-config` and `lab export-config` (REST params, vLLM engine config, llama.cpp instructions)
- **Web UI**: single Brewery nav (Lab + Experiments), history bulk select/delete/re-run/compare, Ask Judge enabled, Save LM Studio config button, dashboard model dropdown, custom priorities 0.00-1.00 + hard speed target

### Fixed
- Variant models failed to load with HTTP 404 (`selected_variant` used as the load id instead of the LM Studio key)
- `max_speed_probes`, `validation_repetitions_min/max` and preset benchmark repetitions were stored but never applied
- Empty CLI lists (e.g. `--stage` unset) overrode preset stage/strategy defaults
- `no_winner_reason` was memory-only; now persisted in `benchmark_params`
- Unload verification cancelled live runs on a stale inventory entry (now 3 attempts with settle delays)
- `final_recommendation()` could promote a scoreless speed probe
- Reasoning-sweep levels were unscored (`0/0 checks`); unknown tests no longer score 1.0
- Sandbox presets aborted the page script (`renderPresets` before `PRESETS`); charts rendered twice; Ask Judge permanently disabled
- `Path(...).name` failed cross-platform for foreign path styles (CI)
- Python 3.12 annotation NameErrors missed locally on 3.14

## [1.6.0] - 2026-10-11

### Added
- **Phase skipping** (`--skip-phases speed,quality,recovery,validation,context`) on `optimize`, `auto`, `resume`, `resume-menu --all` — skips persist in run checkpoints and survive restarts
- **Quality ladder** (`ctx --quality-rungs N --quality-threshold 0.97`) runs full quality suites on top-N stable ladder rungs (ctx, tok/s, quality, checks, VRAM, TTFT, PASS/FAIL table)
- **Faster tests**: `--warmup-runs 0-5` (default 1) on `optimize` / `auto` / `ctx` — `0` skips warmup suite pass per config (~15-20% faster, slightly noisier first measurements)
- **Richer reports**: `--report-sort run|speed|quality` reorders tested-configs table; Results block first, then best config, HW details, test details, tried configs, methodology last
- **Wider grid**: `--physical-batches 256,512,1024` adds eval batch size as search dimension (`optimize` / `auto`)
- **GUI Dashboard**: Skip phases checkboxes, Warmup runs input, Report sort selector
- **GUI History**: "Resume All Pending" finishes `paused`, `partial_success`, `interrupted` runs
- **Ollama probe matrix** (`ollama-probe`): connect/list/show/generate/think-fallback/ctx-timings/unload-verify
- **Ollama adapters**: `chat_completion` + `ensure_unloaded` + thinking capture
- **Ollama Modelfile workflow**: `--from-show` (live defaults) + `--probe-max-ctx` (ladder probe) + apply as `<base>-best`; config dir `ollama-configs/`
- **Apply-menu picker**: `apply-menu --backend lmstudio|ollama` (presets + modelfiles); `apply` failure hints (no preset / failed load)

### Fixed
- **Bugfix**: `_benchmark_config_obj` double-construction lost `max_tokens_scale` — now single construction with `warmup_runs`
- **macOS CI**: `get_cpu_info()` frequency fallback already in place (1.5.1)

## [1.5.1] - 2026-10-07

### Added
- **Web UI Pause/Resume**: Pause and Resume buttons on Results page for running/paused runs
- **Resume All Pending**: "Resume All Pending" button on History page to bulk-resume paused runs
- **API endpoints**: `POST /api/runs/{run_id}/pause` and `POST /api/runs/{run_id}/resume` for any run with checkpoint
- **Partial Success Resume**: Resume from checkpoint skips already-completed candidates (no re-runs)

### Fixed
- **DB Cleanup**: Removed 7 model entries not present in LM Studio
- **API imports**: Moved `checkpoint_dir`, `load_checkpoint`, `orjson`, `Path`, `datetime` to module level for testability

## [1.5.0b1] - 2026-10-03 - BETA

Ollama backend is beta (implemented, mocked-test evidence only, no live
server verification yet). llama.cpp backend is not implemented (explicit
phase-2 stub). LM Studio path is stable and unchanged by default.

### Added
- **Backend switch**: `--backend lm-studio|ollama|llama-cpp` (default
  `lm-studio`, byte-identical behavior), `BackendClient` seam.
- **Ollama (beta)**: options sweep (`num_ctx`, `num_batch`, `num_thread`,
  `num_gpu`, sampling), `ollama-export` / `ollama-apply` with editable
  `<model>-best.modelfile.md`, new-tag-only confirmed `/api/create`.

## [1.4.0] - 2026-10-02

### Added
- **Stage-4 grid unification**: eval batch default `[64, 128, 256, 512, 1024, 2048]`,
  parallels `[1, 2, 4, 8]` throughput-gated (interactive collapses to `[1]`);
  physical/checkpoints extended values opt-in only via `advanced_settings`.
- **MoE minimal gating**: max 3 derived expert variations (`default, /2, /4`),
  only when `is_moe`; `n-cpu-moe` documented manual (no verified channel).
- **Experimental opt-ins** (default OFF): `--enable-rope` / `--enable-cpu-moe` /
  `--enable-speculative` on `optimize` + `auto`, tty-gated prompt, run marked
  `is_experimental`.
- **Draft discovery**: extended hints + `RECOMMENDED_DRAFTS` (names only, never
  downloaded), `find_local_draft()`, skip-with-reason when absent.
- **Manual memory duel**: new `manual-memory-duel --model --stage mmap|keep` CLI —
  guided re-measure of the auto best after a manual GUI toggle, keep/revert
  verdict at +5% gen tok/s (TTFT tiebreak), fail-closed unload before+after.

## [1.3.0] - 2026-10-02

### Fixed
- **Settings layout**: `space-y-*` removed from grid containers (it offset form
  rows); Host/Port and settings pairs align in clean 2-col grids.
- **README**: screenshot slots for Profiles + CMD menu, trimmed success-report
  example, `docs/screenshots/` dir.
- **macOS CI**: `get_cpu_info()` no longer crashes where `psutil.cpu_freq` is
  missing (AttributeError on some runners) — frequency degrades to None,
  detection never fails. Regression tests included.

### Added
- **Denser speed grid**: eval batch {64, 128, 256, 1024, 2048}, MoE experts {2, 4, 8},
  parallel {1, 2, 8} (~+6 probes per model, still under the 25-probe cap).
- **Speculative token sweep**: `speculative_draft_max_tokens` {3, 8} with MTP whenever
  a draft model is discovered.
- **Sampling sweep**: opt-in `sample-sweep` CLI command — top_p/top_k ×
  precision/chat/creative from source-tagged publisher values, full suite +
  quality re-validation per combo, best-profile verdict.
- **BenchmarkCase top_p/top_k**: threaded from case definition through all
  generation paths (incl. reasoning retry and JSON nudge); defaults stay None
  (server defaults, comparability preserved).

### Fixed
- **CI red**: `GET /api/models/{id}` returns JSON 503 when LM Studio is unreachable
  instead of raising; error-shape test no longer needs a live server.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-08-27

### Added
- **Core Architecture**
  - Modular domain-driven design with clean separation (domain, services, database, API, UI, CLI)
  - Pydantic-based configuration management with `.env` support
  - Structured JSON logging with structlog

- **LM Studio Integration**
  - Async HTTP client with retry logic and capability discovery
  - Automatic detection of supported load parameters
  - Model listing, loading, unloading, and chat completion

- **Hardware Detection**
  - Cross-platform GPU detection (NVIDIA via GPUtil/nvidia-smi, AMD via rocm-smi, Apple Metal)
  - CPU, RAM, VRAM detection
  - Configurable hardware overrides

- **Benchmark Suite**
  - 5 deterministic tests: Short Instruction, Medium Reasoning, Long Context, Coding, Structured Output
  - Configurable repetitions with warmup runs
  - Median aggregation for robustness
  - Streaming-aware TTFT estimation

- **Quality Evaluation**
  - Multi-dimensional scoring (task completion, factual consistency, format compliance, coding correctness, truncation detection, malformed detection)
  - Category-specific evaluators (JSON, code, general text)
  - Configurable quality threshold (default 0.97)
  - Repetition detection

- **Optimization Engine**
  - 5-stage adaptive search: Discovery → Coarse Search → Refinement → Batch Optimization → Validation
  - Dynamic search space generation based on hardware, model, and LM Studio capabilities
  - Profile-based scoring (Speed, Balanced, Context, Quality, Custom)
  - Pareto frontier calculation
  - Checkpointing and resume capability
  - Pause/cancel/resume control

- **Database**
  - SQLite with versioned migrations
  - Repositories for hardware, models, runs, configurations, benchmarks, quality, presets, settings
  - Full run history with model-specific views

- **Web UI**
  - FastAPI + Jinja2 templates
  - Tailwind CSS for styling
  - Chart.js for visualizations
  - WebSocket for real-time progress updates
  - Dashboard, History, Results, Settings pages
  - Interactive charts (generation vs context, VRAM vs context, speed vs GPU ratio, quality vs speed, Pareto frontier)

- **CLI**
  - Typer-based commands: status, models, inspect, benchmark, optimize, apply, runs, presets, restore
  - Rich terminal output with tables and progress bars
  - Dry-run support for all commands

- **Preset Management**
  - Save/load/apply/delete presets
  - Export/import JSON
  - Model-specific preset history

- **Safety Features**
  - Automatic model unload between tests
  - Checkpointing every 5 configurations
  - Graceful pause/cancel/resume
  - Restore previous configuration
  - Timeout handling

### Security
- Default binding to localhost (127.0.0.1:8080)
- CORS restricted to localhost
- No credentials stored
- Input validation on all API endpoints

### Documentation
- Comprehensive README with installation, usage, and architecture
- CONTRIBUTING.md with development guidelines
- SECURITY.md with threat model and best practices
- CHANGELOG.md

### Tests
- Unit tests for config, hardware, benchmark suite, profiles, model capabilities
- Pytest with asyncio support
- Type checking with mypy (strict)
- Linting with ruff

### Configuration
- `.env.example` with all settings
- Pydantic Settings with validation
- Environment variable overrides for all settings

## [1.0.0-beta] - 2026-08-29

First public beta release.

### Highlights

- Hardware-aware optimization
- Adaptive benchmark/search pipeline
- Speed/Balanced/Context/Quality/Custom profiles
- LM Studio capability discovery
- Baseline comparison
- Correctness heuristics
- Pareto analysis
- SQLite history
- Presets
- Web UI
- CLI
- Configurable local/remote LM Studio endpoint

### Beta Status

Automated tests and static validation pass.

Physical end-to-end LM Studio validation is still pending.

> ⚠️ This is an untested beta. The developer machine is unavailable for repair, so no complete real-world optimization run has been performed for this release. Use with caution and verify generated configurations.

### Changed - Optimization Correctness (v0.1.1)
- **Hardware-agnostic scoring**: Removed hardcoded `50 tok/s`, `1000 prompt tok/s`, `2000ms TTFT`, `32768 context`, `6GB VRAM` assumptions. Speed/TTFT now run-relative, context model-relative, memory hardware-relative (15% headroom).
- **Memory scoring**: No longer “less VRAM is always better”; 5GB/30tok and 8GB/50tok both score 1.0 on 24GB GPU, OOM on 6GB.
- **Quality terminology**: Renamed to “Correctness / Quality (heuristic checks)”, shows `29/30 checks passed`, not false precision.
- **Profile thresholds**: Documented intentional differences (Speed 0.95, Balanced/Context 0.97, Quality 0.99) and validation that quality weight drives selection.
- **TTFT**: Renamed to `estimated_ttft_ms`, labeled “Est. TTFT (estimated, no streaming)” everywhere.
- **Coarse search**: Deterministic intelligent sampling covering low/high context, GPU, KV, Flash, batch (no longer first N).
- **Refinement**: Adaptive around top-3 Pareto candidates, interaction tests, avoids failed regions.
- **RoPE**: Experimental, disabled by default, requires explicit enable and stricter quality.
- **Baseline**: Captures actual current config, benchmarks it, shows % changes from real measurements.
- **Explainability**: Every winning config exposes `score_breakdown` per component.
- **Determinism**: Fixed prompts/seed 42, deterministic candidate generation, `benchmark_params` stored in DB.
- **Tests**: 46 new tests for arbitrary VRAM (4/6/12/24/48+GB), CPU-only, zero-range, OOM, Pareto, determinism.

### Changed - v1.0.0-beta Release Readiness
- **LM Studio URL**: Default changed from developer-specific `http://127.0.0.1:1234` to universal `http://127.0.0.1:1234`. Fully configurable via `.env`, Web UI Settings, and `lm-optimizer status --url <url>` (CLI override not persisted). Validated with user-friendly errors.
- **Developer data removed**: Eliminated personal IP, RTX 3060, 6GB hardcodes from source/docs; replaced with neutral `127.0.0.1` / `192.168.1.100` examples.
- **Configuration**: Storage moved to `data/` (`data/optimizer.db`, `data/reports/`, `data/presets/`, `data/logs/`). Added `DATABASE_PATH` to `config.py`. Legacy `config/optimizer.db` auto-migrated.
- **Repository hygiene**: Added `.env.example` and comprehensive `.gitignore` (covers `data/`, `*.db`, `__pycache__/`, `*.log` etc.). Removed generated `optimizer.db`/logs from tracking.
- **First-run**: App no longer crashes if LM Studio offline; shows “⚠ LM Studio is not available — Open Settings to configure”.
- **Model selection**: UI now requires explicit single model selection, shows metadata (arch, params, quant, context, MoE, size), search filter, and disables Start until selected. Different quantizations treated as separate targets.
- **Profile selection**: Explicit cards with descriptions; Custom validates weights total 100%.
- **Advanced settings**: Collapsed by default with “Normal users do not need to change these”; only supported params shown.
- **Pre-run review**: Confirmation screen shows model, profile, search space, estimated configs; large runs (>50) warn “Estimated tests: 384 — Continue?”.
- **Results**: Distinguishes baseline, best speed/balanced/context/quality, Pareto frontier with actual measured values only.
- **Apply**: Shows diff `Current → New`, verifies actual LM Studio config after load, restores on failure.
- **Presets**: First-class with model identity, hardware snapshot, metrics, version, timestamp; save/rename/apply/delete/export/import with compatibility check.
- **History**: Persists across restarts, shows date/model/quant/profile/speed/context/score/duration, deletable without accidental data loss.
- **Cleanup**: Consolidated duplicate hardware/benchmark/quality implementations; deprecated legacy `optimizer/engine.py` and `ui/web.py` (kept as wrappers). Single authoritative `hardware/`, `benchmark/suite.py`, `scoring/evaluator.py`, `services/lm_studio.py`.
- **Security**: Default `127.0.0.1`, CORS restricted to localhost, URL validation prevents SSRF, no secrets in logs.
- **Dependencies**: Audited `pyproject.toml`, pinned minimum versions, separated runtime/dev.
- **Installation**: Fresh `pip install -e .` in clean venv verified.
- **Documentation**: Rewrote README for public GitHub with beta status, problem statement, architecture, features, hardware support, limitations, safety; fixed outdated claims (no “objectively best”).
- **Version**: Bumped `0.1.0 → 1.0.0-beta` (PEP 440 `1.0.0b0` in package) across `pyproject.toml`, `__init__.py`, `api/main.py`, `domain/models.py`.
- **Tests & CI**: Added smoke tests for URL, disconnected LM Studio, model/profile selection, preset compatibility, DB init; `pytest 61 passed`, `ruff check`, `mypy`, `compileall` clean.

## [1.2.0] - 2026-10-01

### Added
- **Unload guard (`services/unload_guard.py`)**: fail-closed `assert_unloaded()` on every
  model boundary (auto/fit/ctx/matrix loops, optimize CLI, sandbox duels, config compare,
  web optimize start). A stuck model stops the run with a Keep-OFF hint instead of
  silently contaminating the next model's speed measurements.
- **Structured-output nudge**: one follow-up call (`Reply with ONLY the JSON object`)
  when a reasoning model thinks aloud without emitting JSON; original text kept as thinking.
- **Failed-run reports**: `results/<model>-failed-<stamp>.md` with per-config table,
  per-test breakdown of the closest config, full failed-test outputs and guidance.
- **Generation profiles**: measured benchmark settings + publisher recommendations
  (Precision / Chat / Creative) per architecture family, every value source-tagged;
  `GET /api/generation-profiles` + Results section.
- **Optimize-all**: dashboard queue (multi-model sequential runs with skip terms and
  stop-after-current), CMD menu item `[3]`, `run-model.bat ALL`, Linux passthrough docs.
- **Installers**: `install.bat` / `install.sh` (venv + `pip install -e .[dev]` + `.env`
  from example) and `.env.example`.
- **CI matrix**: GitHub Actions on `ubuntu-latest` + `macos-latest` (pytest + JS syntax).
- **Apple Silicon honesty**: unified-memory entry instead of fake VRAM errors; hardened
  snapshot formatting.

### Changed
- **Speed context capped at 4096** (was: full user cap up to 32768): cheaper loads/KV,
  quality phase still runs at the user cap.
- **Progress bar**: planned probe units instead of the Cartesian estimate; recovery
  budget planned upfront so the bar never dips mid-run.
- **KV-quant flash lesson persists** across runs (preskips known-impossible flash-off
  probes; self-heals when a flash-off load serves).
- **JSON fallback**: think-aloud-before-JSON extracts with `format 0.5` +
  `thinking_outside_json` flag and UI warning instead of auto-0; stray `</think>`
  penalized via `no_malformed`.
- **README rewritten** for v1.1.0+ reality (sandbox, duels, dark mode, per-OS launchers,
  screenshot slots, platform matrix); Troubleshooting §11 (two-models-loaded); Linux
  `.sh` launchers; `TROUBLESHOOTING.md` Keep-OFF prerequisite.

### Fixed
- **HTTP 500 on Start Optimization**: run+state prepared synchronously (`prepare_run()`
  / `execute()` split); background task continues from the prepared run.
- Menu batch fall-through in `run-model.bat`; launcher test updated for the new item.
- Stale `running` rows in `cleanup_test_runs` are listed, never auto-deleted.

## [1.1.0] - 2026-09-28

### Added
- **Model sandbox (`/sandbox`)**: text / HTML / 3D-scene duels model-vs-model (sequential with unload, server defaults), isolated output folders, iframe preview + file links, preset prompts per kind, model dropdowns.
- **Duel history**: `duels` table (migration 10), `GET /api/duels`, per-duel view, `DELETE` incl. files; History page section with bulk cleanup.
- **Run lifecycle**: `DELETE /api/runs/{id}` (guarded), `POST /api/runs/{id}/abandon` (dead runs → INTERRUPTED), `config_count` + `stale` flags, per-row Abandon/Delete buttons.
- **Results transparency**: per-test Prompt/Thinking/Output blocks with token counts, `thinking_text` plumbing (client → benchmark → DB → API → UI), full config detail + standalone JSON page, truthful zero-pass reasons incl. quality_rejected.
- **Dark mode**: OS-following with toggle, chart theming, contrast-checked overrides.
- **Nav unification**: identical header (logo, links, theme, status badge) on all pages; shared status poller.

### Changed
- Read-only API endpoints are load-free (`echo_probe=False`): `/api/status` ~0.5 s instead of timeouts; capability probing cached per server + warmed at startup.
- `/api/runs` lists skip corrupt rows (counted); scoreless configs serialize (`score: null`) instead of killing the endpoint.
- Apply is validated (404 unknown model), load-free, with one-shot confirmation.

### Fixed
- `websocket.js` class/comma SyntaxError whitescreening dashboard+results; JS syntax regression test over all UI scripts.
- Recommended card and table reading config from wrong level (always OFF/CPU/Auto); comparison modal X button (module-scope handler).
- Double-prefix route `/api/api/runs/...`; SPA nav hijack swallowing new pages; asset cache-busting versions.

## [1.7.0] - 2026-10-27

### Planned
- Docker support with GPU access
- LLM-as-judge quality evaluation (optional)
- Multi-GPU optimization support
- Export to CSV/HTML reports
- Webhook notifications for long runs
- Comparison view between runs
- Scheduled optimization runs
- Model quantization recommendations
- **Ollama defaults persistence**: lab ollama-save-default, lab ollama-diff-default, lab ollama-restore-default, GET /api/ollama-default, POST /api/runs/{run_id}/save-ollama-default, GET /api/runs/{run_id}/ollama-default-diff — mirrors LM Studio persistence loop for Ollama config.
- **Speculative decoding + KV cache auto-tuning**: uto_tune_speculative() (draftSimple, max_tokens=3), uto_tune_kv_cache() (VRAM-based q8_0/q4_0/f16 selection).
- **Monitoring integration**: wire_monitoring() connects HardwareDetector to TestManager for real-time VRAM profiling.
