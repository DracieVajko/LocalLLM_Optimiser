# Desktop shell (Rust)

A native window for the LocalLLM Optimiser Web UI, written in Rust with
[`wry`](https://github.com/tauri-apps/wry) (WebView) and
[`tao`](https://github.com/tauri-apps/tao) (window/event loop).

It is deliberately a **shell**, not a second implementation:

- the engine stays the Python package (`lm_optimizer`) - one source of truth,
- the CLI stays a separate, optional interface and is not replaced,
- the shell starts `python -m lm_optimizer.web_main` when no server is
  running, shows it, and stops only the server it started,
- it scans ports 8080-8099: a running instance of this UI is reused on
  whatever port it uses, otherwise a free port is chosen (so another program
  on 8080 cannot block it), and a foreign program is never shown as this UI,
- release builds have no console window (`windows_subsystem`), and the server
  child is spawned with `CREATE_NO_WINDOW` - no popup, no admin prompt.

It refuses to show a foreign program that happens to own the port: it asks
`GET /api/version` first and only accepts a server that answers like this UI.

## Requirements

- Rust (the GNU Windows target works with MinGW-w64).
- The WebView2 runtime (part of Windows 10/11 via Edge).
- The Python package installed and on `PATH` (`python` or `py`).

## Build

```powershell
# From this directory. On Windows with the GNU toolchain, put MinGW on PATH:
#   $env:PATH = "<mingw64>\bin;" + $env:PATH
cargo +stable-x86_64-pc-windows-gnu build --release

# The WebView2 loader must sit next to the exe:
powershell -ExecutionPolicy Bypass -File .\build.ps1   # builds + copies WebView2Loader.dll
```

## Run

```powershell
.\target\release\llm-optimiser-desktop.exe
$env:WEB_UI_PORT = "8090"; .\target\release\llm-optimiser-desktop.exe

# Headless self-check: which server owns the port?
.\target\release\llm-optimiser-desktop.exe --probe
# port=8080 open=true ours=None   -> another program owns 8080, the app refuses it
# port=8090 open=true ours=Some("{\"version\":\"1.9.0\"}")
```
