# Desktop front-end (Rust)

Two front-ends for the same engine, in one binary:

| Mode | How | What it is |
|---|---|---|
| **Native** (default) | `llm-optimiser-desktop.exe` | A pure-Rust [egui](https://github.com/emilk/egui) window (GPU-rendered, no WebView, no Chromium) that talks to the local REST API: overview, loaded models, sandbox runs with details, and a button that opens the Web UI in your browser. |
| **Web UI shell** (optional) | `llm-optimiser-desktop.exe --webui` | The original [`wry`](https://github.com/tauri-apps/wry) + [`tao`](https://github.com/tauri-apps/tao) window that embeds the Web UI. |

Either way the Python engine is the single source of truth: the binary starts
`python -m lm_optimizer.web_main` when no server is running, scans ports
8080-8099, reuses an existing instance, never shows a foreign program that owns
a port, and stops only the server it started. The Web UI stays fully usable in
a normal browser, and the CLI remains a separate, optional interface.

Release builds have no console window (`windows_subsystem`) and the server child
is spawned with `CREATE_NO_WINDOW` - no popup, no admin prompt.

## Requirements

- Rust (the GNU Windows target works with MinGW-w64).
- The Python package installed and on `PATH` (`python` or `py`).
- For `--webui` only: the WebView2 runtime (part of Windows 10/11 via Edge).

## Build

```powershell
# From this directory. On Windows with the GNU toolchain, put MinGW on PATH:
#   $env:PATH = "<mingw64>\bin;" + $env:PATH
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

`build.ps1` runs the release build and copies `WebView2Loader.dll` next to the
exe (needed only by the `--webui` mode; the native window does not use it).

## Run

```powershell
.\target\release\llm-optimiser-desktop.exe            # native window
.\target\release\llm-optimiser-desktop.exe --webui    # embedded Web UI
$env:WEB_UI_PORT = "8090"; .\target\release\llm-optimiser-desktop.exe

# Headless self-check: which server owns the port?
.\target\release\llm-optimiser-desktop.exe --probe
# port=8080 open=true ours=None   -> another program owns 8080, the app refuses it
# port=8090 open=true ours=Some("{\"version\":\"1.9.0\"}")
```
