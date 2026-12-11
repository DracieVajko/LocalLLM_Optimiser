//! Desktop front-end for the LocalLLM Optimiser.
//!
//! Two interchangeable front-ends over the same Python engine:
//!
//! - **native** (default): a pure-Rust egui window (no WebView, no Chromium)
//!   that talks to the local REST API and starts the server when needed.
//! - **webui** (`--webui`, only when built with `--features webui`): the
//!   wry/tao shell that embeds the Web UI.
//!
//! The Web UI itself stays fully usable in a normal browser either way. The
//! engine stays the Python package (one source of truth); the CLI remains a
//! separate, optional interface.
//!
//! Double-clicking the release exe opens the native window with no console,
//! no popup and no admin prompt. It looks for our server on ports 8080-8099,
//! starts one on the first free port when none is running, and never shows a
//! foreign program that happens to own a port.

// Release builds are GUI apps: no console window. Debug builds keep the
// console so `--probe` can print.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod native;
#[cfg(feature = "webui")]
mod webui;

use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::process::{Child, Command};
use std::time::{Duration, Instant};

const HOST: &str = "127.0.0.1";
const FIRST_PORT: u16 = 8080;
const LAST_PORT: u16 = 8099;

fn port_range() -> Vec<u16> {
    // WEB_UI_PORT pins one port (used by the tests and by people who care).
    match std::env::var("WEB_UI_PORT").ok().and_then(|v| v.parse().ok()) {
        Some(port) => vec![port],
        None => (FIRST_PORT..=LAST_PORT).collect(),
    }
}

fn port_open(port: u16) -> bool {
    match format!("{HOST}:{port}").parse::<SocketAddr>() {
        Ok(address) => TcpStream::connect_timeout(&address, Duration::from_millis(200)).is_ok(),
        Err(_) => false,
    }
}

/// The version body of *our* server on this port, or None when the port is
/// free or served by a different program. Another app on the same port must
/// never be shown as if it were this UI.
fn probe_version(port: u16) -> Option<String> {
    let address: SocketAddr = format!("{HOST}:{port}").parse().ok()?;
    let mut stream = TcpStream::connect_timeout(&address, Duration::from_millis(400)).ok()?;
    stream.set_read_timeout(Some(Duration::from_secs(3))).ok()?;
    stream
        .write_all(b"GET /api/version HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")
        .ok()?;
    let mut text = String::new();
    stream.read_to_string(&mut text).ok()?;
    let body = text.split("\r\n\r\n").nth(1).unwrap_or("").trim();
    if body.contains("\"version\"") {
        Some(body.to_string())
    } else {
        None
    }
}

/// Per-user data directory for an installed app (never the exe's folder).
fn data_home() -> std::path::PathBuf {
    use std::path::PathBuf;

    #[cfg(windows)]
    {
        if let Ok(base) = std::env::var("LOCALAPPDATA") {
            return PathBuf::from(base).join("LocalLLM Optimiser");
        }
    }
    #[cfg(target_os = "macos")]
    {
        if let Ok(home) = std::env::var("HOME") {
            return PathBuf::from(home)
                .join("Library")
                .join("Application Support")
                .join("LocalLLM Optimiser");
        }
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        if let Ok(base) = std::env::var("XDG_DATA_HOME") {
            return PathBuf::from(base).join("local-llm-optimiser");
        }
        if let Ok(home) = std::env::var("HOME") {
            return PathBuf::from(home)
                .join(".local")
                .join("share")
                .join("local-llm-optimiser");
        }
    }
    std::env::temp_dir().join("local-llm-optimiser")
}

/// Working directory for the server: its `data/`, `results/` and `logs/`
/// land here instead of next to the exe (which may be Downloads or the
/// Desktop).
///
/// `LM_OPTIMIZER_HOME` wins; then a checkout (the exe lives inside the
/// repository, recognised by `pyproject.toml` + the package); otherwise one
/// per-user app folder.
fn app_root() -> std::path::PathBuf {
    if let Ok(home) = std::env::var("LM_OPTIMIZER_HOME") {
        if !home.trim().is_empty() {
            return std::path::PathBuf::from(home);
        }
    }
    if let Ok(exe) = std::env::current_exe() {
        for dir in exe.ancestors().skip(1) {
            if dir.join("pyproject.toml").is_file() && dir.join("lm_optimizer").is_dir() {
                return dir.to_path_buf();
            }
        }
    }
    data_home()
}

/// Start the web server on `port`; returns the child we own.
fn start_server(port: u16) -> Option<Child> {
    let root = app_root();
    let _ = std::fs::create_dir_all(&root);
    #[cfg(windows)]
    let launchers = ["python", "py"];
    #[cfg(not(windows))]
    let launchers = ["python3", "python"];
    for launcher in launchers {
        let mut command = Command::new(launcher);
        command
            .args(["-m", "lm_optimizer.web_main"])
            .env("WEB_UI_PORT", port.to_string())
            // Relative paths (data/, results/, logs/) resolve here, not in
            // whatever folder the exe was opened from.
            .current_dir(&root);
        // A GUI app must not flash a console window for its server.
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            command.creation_flags(CREATE_NO_WINDOW);
        }
        if let Ok(child) = command.spawn() {
            return Some(child);
        }
    }
    None
}

fn wait_until_ready(port: u16, deadline: Duration) -> bool {
    let started = Instant::now();
    while started.elapsed() < deadline {
        if probe_version(port).is_some() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(200));
    }
    false
}

/// Which port the app uses, and the server it had to start (if any).
fn resolve_port() -> (Option<u16>, Option<Child>) {
    let ports = port_range();
    // An already running instance of our UI wins, on whatever port it uses.
    for port in &ports {
        if probe_version(*port).is_some() {
            return (Some(*port), None);
        }
    }
    // Otherwise start on the first port nothing else owns.
    for port in &ports {
        if port_open(*port) {
            continue;
        }
        if let Some(child) = start_server(*port) {
            if wait_until_ready(*port, Duration::from_secs(90)) {
                return (Some(*port), Some(child));
            }
            return (None, Some(child));
        }
    }
    (None, None)
}

fn main() {
    // Headless self-check: which server owns which port?
    //   llm-optimiser-desktop --probe
    if std::env::args().any(|arg| arg == "--probe") {
        for port in port_range() {
            let ours = probe_version(port);
            if ours.is_some() || port_open(port) {
                println!("port={port} open=true ours={ours:?}");
            }
        }
        return;
    }

    // The Web UI shell is optional; the native window is the default.
    let webui = std::env::args().any(|arg| arg == "--webui");

    let (port, child) = resolve_port();

    if webui {
        #[cfg(feature = "webui")]
        {
            webui::run(port, child);
            return;
        }
        #[cfg(not(feature = "webui"))]
        {
            let mut child = child;
            if let Some(server) = child.as_mut() {
                let _ = server.kill();
            }
            eprintln!(
                "This build has no Web UI shell. Rebuild with --features webui, \
                 or use the Web UI in your browser: {}",
                port.map(|p| format!("http://{HOST}:{p}/"))
                    .unwrap_or_else(|| "start the server first".into())
            );
            return;
        }
    }
    if let Err(error) = native::run(port, child) {
        eprintln!("native UI failed: {error}");
    }
}
