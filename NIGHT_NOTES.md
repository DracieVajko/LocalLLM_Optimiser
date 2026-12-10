# Night notes - autonomous Blender MCP run (2026-12-10)

Started 00:14. Work window with the model + Blender: until 01:00. After that:
unload the model, stop Unsloth's benchmark server and Blender. Resume after
08:30 (automation `08:30 resume blender mcp plan`).

## Decisions (and why)

- **01:00 shutdown scope**: stop the `unsloth run` server on port 8890 (the
  benchmark model server) and the Blender GUI process started by the harness
  (automation `01:00 blender+model shutdown`). The Unsloth desktop app (8888)
  is left running: it hosts the session's own model, so stopping it would stop
  the very agent doing the work - and the 08:30 resume depends on it.
- **Blender is owned by the harness** (`tools/start_blender_mcp_owned.py`):
  the add-on refuses background mode, so it runs a GUI Blender that we own.
  The open scene is backed up to `pre_run_scene.blend` before the reset.

## Done

- Backend comparison series: every run records its backend, the backend is
  part of the test identity, `lab backend-compare --task X` shows
  score/speed per backend. Tests: 21 + 30.
- MCP call log keeps `code_preview` (first 300 chars per block) for
  post-mortems.
- MCP loop guards: repeated successful blocks are refused with a hint; a
  block that lowers the mesh count is flagged in the feedback.
- Unsloth Studio's internal API researched: `POST /api/inference/load`
  (`LoadRequest`, 59 fields), `/unload`, `/loaded-models` - an opt-in
  extension; `unsloth-managed` (the `run` CLI flags) stays the default.

## Results tonight

| Run | Model | Score | Notes |
|---|---|---|---|
| windmill (`blender_product` + custom brief) | Qwen4-35B-A3B | **0.0** | 20 turns, 19 tool calls, 0 errors, `scene.blend` saved but empty: 0 meshes/cameras/lights, 2 collections (Base, Windmill). The model built and then deleted its own geometry; the saved file has no render (no camera). |

The transcript for that run predates `code_preview`, so the exact deleting block
cannot be named - the next run can be post-mortemed precisely.

## In progress / next steps

1. Re-run the windmill with the current loop (code previews + mesh-drop
   warning) and read `mcp_calls.jsonl` for the block that deletes geometry.
2. Add a viewport screenshot tool to the MCP client (`get_viewport_screenshot`
   exists in the add-on) so the model can be shown what it built, and so the
   agent can read the PNG back (image reading verified: `read` on a PNG works).
3. If the model keeps emptying the scene, consider scoring the best snapshot
   it reached (separate, clearly labelled metric) instead of only the final
   scene - design decision, not done.
4. Backend comparison on the new PC: run one task with `BACKEND=lm-studio`
   and once with `BACKEND=unsloth`, then `lab backend-compare --task X`.

## Blocked

- (nothing critical)

## Resume command

```powershell
cd C:\Users\DracieVajko\Downloads\PC_Commands\AI\LM_Studio_Optimiser
& "C:\Program Files\Blender Foundation\Blender 5.3\blender.EXE" --factory-startup --python tools\start_blender_mcp_owned.py
unsloth run --model "unsloth/Qwen4-35B-A3B-GGUF" --api-only -p 8890 --disable-tools -c 16384
$env:BACKEND="unsloth"; $env:UNSLOTH_BASE_URL="http://127.0.0.1:8890"
python -m lm_optimizer.cli.main lab sandbox --task blender_product --blender-mode mcp --custom-prompt "Create a stylized low-poly windmill ..." --model "unsloth/Qwen4-35B-A3B-GGUF" --context 16384 --max-output-tokens 4096
```

## 2026-12-10 — Minecraft: creative brief + iterative mode

- The prompt is now short and creative (goal + runtime contract only). No
  prescribed trees, cabin, palette, HUD or object counts; the model designs the
  island. Atlas tile map stays because the harness injects the texture after
  generation and the model cannot inspect it.
- Two modes: `minecraft_world` (creative) and `minecraft_iterate` (improve an
  existing world). `lab sandbox-iterate --model X --steps 3` runs the creative
  step and two natural follow-ups, scoring every step; `--start-from` improves
  an existing file.
- Scoring is grouped: visual 50 %, functional 30 %, technical 20 %, reported as
  `score_groups`; unmeasured groups renormalise, critical checks still veto.
  `SCORING_VERSION` -> 9.
- The repair loop no longer pastes a full working HTML template into the
  feedback (it made the benchmark a paste task).
- Vision judge: task-owned question (polish, not object checklist) and it now
  uses the configured backend instead of always creating an LM Studio client.
- Output budget 12288 creative / 16384 iteration; timeout 1800 s.
- Web UI shows the per-group breakdown; `sandbox.js` cache-buster v46.
- Still CLI-only: the iteration chain has no Web UI/API endpoint yet. The UI can
  run the creative task as before.

## 2026-12-10 — Windmill post-mortem: the model deleted its own scene

Run: `results/sandbox/blender_product/20261210_104228_unsloth_Qwen4-35B-A3B-GGUF`.

19 model code blocks, 20 turns. Timeline from `mcp_calls.jsonl`:

- turns 1-15: tower, cap, blades, door, bushes, camera (one failed then fixed),
  sun. At turn 15 the windmill was complete and had camera + light.
- turn 16 (line 34): the model ran its setup block again — "Remove default
  objects: `for obj in bpy.data.objects: bpy.data.objects.remove(obj)`" — and
  deleted the entire windmill.
- turns 17-18: two more "clean up leftover data" blocks deleted everything it
  had just rebuilt.
- turn 19: materials only. The 20-turn cap ended the session with two ground
  meshes, no camera and no light → 0.0.

The harness warned about the mesh drop, but only after executing the block; the
model ignored the warning. The exact-hash repeat guard missed the blocks because
their text differed slightly.

Fix (this commit): before executing a block that follows existing geometry, the
agent refuses scene-wide deletion patterns (select-all + delete, loops over
bpy.data.objects/meshes/materials/collections, batch_remove,
read_factory_settings). The block is NOT executed, it is logged as a failed
tool call, and the model is told how many meshes exist and that it must modify
or remove objects by name instead of starting over. The repeated-code
fingerprint now ignores comments/whitespace. The MCP protocol states the rule.

Tests: `tests/test_blender_mcp.py` (19 passed), including a replay of the
windmill wipe. A live rerun is still needed to see whether the model recovers
after a refusal or keeps trying to reset.
