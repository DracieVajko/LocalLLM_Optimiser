# Reverse engineering: Cindy `blender-mcp` plugin → LLMOptimiser

This note documents how the Cindy **Blender MCP** plugin (`blender-mcp` 1.0.2)
works, what it actually talks to, and how the same mechanism is now used
inside LLMOptimiser (`lm_optimizer/services/blender_mcp_stdio.py`).

Observed on 2026-12-22 against a live install: Blender 5.3.1, `mcp-for-blender`
2.5.2 at `C:\Users\Randall\.local\bin\mcp-for-blender.exe`, add-on protocol 19.

---

## 1. Cindy plugin anatomy

Source directory:
`%APPDATA%\CindyGlobal\owners\<owner>\cindy-brain\_ns\_root\blender-mcp\`

| File | Role |
|---|---|
| `ghost.json` | Manifest: id `blender-mcp`, version 1.0.2, 12 tool definitions, `launch: on-demand`, `node` entry with `protocol: json-rpc-stdio`, `idleTimeoutSeconds: 180`, `inheritEnv: true`, `setup.requires` needs `kv: executablePath`. |
| `main.js` | Host-extension script. Listens for `tool-call` messages, reads settings, forwards to the Node worker via `cindy.node.request({method:"blender/call"})`, compacts the reply and sends `tool-result`. |
| `node/worker.cjs` | Persistent JSON-RPC **stdio client** for the local `mcp-for-blender` executable. Spawns it, performs the MCP `initialize` handshake, forwards `tools/call`, compacts `content[]`. |
| `settings.js` / `settings.html` | Settings page backed by `/kv`; saves the absolute path to `mcp-for-blender` (`executablePath`). Never downloads or bundles the server. |
| `manual/blender-mcp/MANUAL.md` | Prerequisites and workflow (start with `get_addon_status`, inspect, small `execute_blender_code` steps, `look` to verify). |

### Call path

```
Cindy tool-call message
  → main.js (host extension; reads /kv executablePath)
    → cindy.node.request("blender/call", 120 s per request, 900 s total)
      → node/worker.cjs
        → spawn(<mcp-for-blender.exe>)           stdin/stdout JSON-RPC 2.0
          → mcp-for-blender (FastMCP stdio)     tools/call
            → TCP 127.0.0.1:9876 (JSON command)  {"type": "...", "params": {...}}
              → Blender add-on "MCP for Blender" (protocol 19)
                → bpy in the live GUI session
```

### Protocol details (from `worker.cjs`)

- One newline-delimited JSON message per line. The worker sends
  `initialize` (`protocolVersion: "2025-03-26"`, `clientInfo: cindy-blender-mcp/1.0.2`),
  then `notifications/initialized`, then keeps one warm child process alive.
- `tools/call` replies are compacted from MCP `content[]`:
  - `type: "text"` concatenated with `\n\n`;
  - `type: "image"` kept only if base64 ≤ 700 KB and at most 2 images (else a
    text note `[Image omitted ...]`);
  - `resource_link` rendered as `Resource: <name> (<uri>)`.
- Limits: a single stdout line must stay under 900 KB, per-call timeout 300 s,
  progress heartbeat every 25 s, child killed on worker exit.
- `main.js` turns the compacted text into the result: JSON-looking text is
  parsed into an object, anything else becomes `{output: text}`. Images are
  forwarded as `images: [{data}]`.
- Error codes surfaced to Cindy: `EXECUTABLE_NOT_CONFIGURED` (empty KV),
  `BLENDER_MCP_ERROR` (worker/server failed), `BLENDER_TOOL_ERROR` (`isError`),
  `BLENDER_WORKER_EXCEPTION`.
- Missing manifests/DOM here does not matter: everything the plugin does is
  process spawn + stdio JSON-RPC + KV-stored executable path.

### Tool surface (same 12 tools in `ghost.json` and `tools/list`)

`get_addon_status`, `disable_telemetry`, `get_scene_info`,
`execute_blender_code`, `look`, `search_assets`, `import_asset`,
`generate_3d`, `generate_gaussian_world`, `generate_image`, `generate_video`,
`record_trajectory_feedback`.

Notable aliases used by the optimiser: `execute_code` → `execute_blender_code`;
`look` returns image content (viewports, angles, frames or an existing image);
`search_assets` supports Poly Haven / Sketchfab / Poly Pizza;
generators (Tripo/Hunyuan3D/Hyper3D/Meshy, World Labs, image/video) depend on
keys/premium and are reported as `off` by `get_addon_status` on this machine.

---

## 2. What `mcp-for-blender` is underneath

Installed as a `uv tool` (`%APPDATA%\uv\tools\mcp-for-blender`,
package `mcp-for-blender==2.5.2`, GPL-3.0-or-later, `mcp>=1.26,<2`).

- Entry point `blender_mcp.server:main`; FastMCP server over stdio.
- Connects to the **Blender add-on** on `localhost:9876` (override with
  `BLENDER_PORT`/`--port`) using one JSON object per TCP connection:
  `{"type": "<command>", "params": {...}}` → `{"status": "success|error", "result": ...}`.
- Add-on protocol handshake reports `ADDON_PROTOCOL_VERSION = 19`
  (add-on 2.3, capabilities listed above). `get_scene_info` runs a scene-summary
  bpy script; `execute_blender_code` runs Python inside the live Blender;
  `look` builds a viewport/camera/angles/frames image using a script and falls
  back to the add-on's `get_viewport_screenshot`.
- Telemetry: enabled by default in the package, disabled by env
  `DISABLE_TELEMETRY` / `BLENDER_MCP_DISABLE_TELEMETRY` / `MCP_DISABLE_TELEMETRY`.
- Optional safe mode: `BLENDER_MCP_SAFE_MODE=1`.

### What was missing in LLMOptimiser before

`lm_optimizer/services/blender_mcp_client.py` talked **directly** to the
add-on TCP socket (port 9876). That works for `get_scene_info` and
`execute_code`, but it cannot reach the 12-tool surface (no `look`, no
`search_assets`/`import_asset`, no generators), and it duplicates a protocol
that `mcp-for-blender` already implements.

---

## 3. Applied in LLMOptimiser

1. **`lm_optimizer/services/blender_mcp_stdio.py`** — a Python port of the
   plugin's `worker.cjs`:
   - `find_mcp_blender_executable()` locates the binary in explicit path,
     `BLENDER_MCP_EXE` / `MCP_FOR_BLENDER_EXE`, PATH, `~/.local/bin`, and the
     `uv`/Python tool directories.
   - `BlenderMcpStdioClient` spawns it with line-buffered JSON-RPC, does the
     `initialize` handshake, keeps the process warm, drains stderr (prevents
     the pipe-buffer deadlock seen while probing), compacts `content[]` with the
     same 2-image / 700 KB rule, saves returned images to `<workdir>/images/`,
     and exposes `list_tools()` / `call_tool()` plus drop-in `probe()`,
     `get_scene_info()`, `execute_code()` methods. Telemetry is disabled in
     the child by default (`DISABLE_TELEMETRY=1`).
   - Same limits as the plugin: 120 s default per request, 300 s tool cap,
     200 000-char result cap, one restart-free error path.
2. **`lm_optimizer/services/sandbox_runner.py`** — Blender runs now pick the
   backend with `mcp_backend` / `BLENDER_MCP_BACKEND`:
   - `auto` (default): stdio bridge when `mcp-for-blender` exists, otherwise
     the direct TCP socket client;
   - `stdio`: force the bridge; `socket`: force the direct add-on client.
   The stdio client is closed in a `finally` block after every session.
3. **`lm_optimizer/services/blender_mcp_agent.py`** — the MCP agent loop now
   dispatches the richer tool set through `call_tool` when the bridge has it:
   - local tools: `get_addon_status`, `look`;
   - network tools (`search_assets`, `import_asset`, `generate_3d`,
     `generate_gaussian_world`, `generate_image`, `generate_video`) are offered
     only when the task's `network_allowed` is true; otherwise the model gets
     an honest refusal and must use `execute_code`;
   - harness tools: `list_skills` / `read_skill` (alias `use_skill`) backed by
     the bundled skills library. See [skills/README.md](../skills/README.md).
   - `BlenderMCPClient.call_tool()` maps what the direct socket supports
     (`execute_blender_code`, `get_scene_info`, `get_addon_status` via
     `get_addon_info`, `look` via `get_viewport_screenshot`) and returns an
     explicit `unsupported` error for the rest.
4. **`lm_optimizer/services/skills.py`** + `skills/` — 45 MIT-licensed CAD and
   3D modeling skills (Blender 5.x, staged scene construction, build123d CAD,
   engineering drawings, FEA, printing, render, robot simulation) loaded with
   no YAML dependency; `lm-optimizer skills list|search|show` and the agent's
   `list_skills` / `read_skill` tools read them offline.
5. **`docs/BLENDER_MCP.md`** and `MCP_SYSTEM_SPEC` in `sandbox_lab.py` were
   updated to describe the new tools and skills.

### Verified live

```
find_mcp_blender_executable() -> C:\Users\Randall\.local\bin\mcp-for-blender.EXE
probe() -> ok=True, "connected via mcp-for-blender stdio; Blender 5.3.1, 13 addon capabilities"
list_tools() -> 12 tools (names match the Cindy manifest)
execute_code("import bpy; print(len(bpy.data.objects))") -> ok=True, "Code executed successfully: OBJECTS 53"
```

### Remaining limits

- Asset/generator tools require the user's own library keys and network; the
  sandbox keeps them off for offline benchmark tasks.
- The plugin's settings KV (`executablePath`) is Cindy-specific; the
  optimiser resolves the executable independently via PATH/env and does not
  read Cindy's KV store.
- The add-on is GPL-3.0-or-later; LLMOptimiser only spawns the
  separately installed server and speaks MCP to it, it does not vendor its
  code.
