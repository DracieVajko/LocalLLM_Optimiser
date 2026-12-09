# Night notes - autonomous Blender MCP run (2026-12-10)

Started 00:14. The user is asleep. Work window with the model + Blender: until
01:00. After that: unload the model, stop Unsloth's benchmark server and
Blender. Resume the plan after 08:30.

## Decisions (and why)

- **01:00 shutdown scope**: stop the `unsloth run` server on port 8890 (the
  benchmark model server) and the Blender GUI process started by the harness.
  The Unsloth desktop app (8888) is left running: it hosts the session's own
  model, so stopping it would stop the very agent doing the work - and the
  08:30 resume depends on it. Reversible either way.
- **08:30 resume** is an automation prompt to this session (see
  `automation.list`). It can only run if the model provider is up.
- **Blender is owned by the harness** (`tools/start_blender_mcp_owned.py`):
  the user's own Blender may be closed, and the benchmark must not depend on
  it. The scene is reset per run, after saving the open scene aside.
- Notes live here (repo root) so a restart can read them.

## Done

- **Automations set** (see `automation.list`): `01:00 blender+model shutdown`
  (shell: stops the 8890 model server tree and Blender) and
  `08:30 resume blender mcp plan` (prompt to this session).
- Backend comparison series implemented: every run records its backend,
  backend is part of the test identity, and `lab backend-compare --task X`
  shows score/speed per backend. Tests: 21 + 30 passed.
- MCP call log now keeps `code_preview` (first 300 chars per executed block)
  so a post-mortem can see which block deleted what.
- Blender MCP runs are windowless and port-scanned; the desktop exe reuses a
  running server.

## In progress

- Windmill MCP run with Qwen4 (`blender_product` + custom brief), launched
  22:5x. Live scene went to 0 objects mid-run - suspected model-side deletion.
  Waiting for the run to finish to read `mcp_calls.jsonl` / `model_output.txt`.

## Blocked

- (none yet)

## Resume command

```powershell
cd C:\Users\DracieVajko\Downloads\PC_Commands\AI\LM_Studio_Optimiser
# Blender MCP (own instance, GUI is required by the add-on):
& "C:\Program Files\Blender Foundation\Blender 5.3\blender.EXE" --factory-startup --python tools\start_blender_mcp_owned.py
# model server:
unsloth run --model "unsloth/Qwen4-35B-A3B-GGUF" --api-only -p 8890 --disable-tools -c 16384
# run:
$env:BACKEND="unsloth"; $env:UNSLOTH_BASE_URL="http://127.0.0.1:8890"
python -m lm_optimizer.cli.main lab sandbox --task blender_product --blender-mode mcp --model "unsloth/Qwen4-35B-A3B-GGUF" --context 16384 --max-output-tokens 4096
```
