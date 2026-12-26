//! Finds, starts and watches the local engine (the Python API server).
//!
//! The window opens first and shows what happens here. Order of preference:
//! an engine of the same version that already runs, the packaged engine next to
//! the program, the project's virtual environment, a Python on PATH that has the
//! package installed.

use crate::i18n::tr;
use crate::trf;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

pub const HOST: &str = "127.0.0.1";
const FIRST_PORT: u16 = 8080;
const LAST_PORT: u16 = 8099;
const START_LIMIT: Duration = Duration::from_secs(90);

/// The engine process this window owns. Shared with the thread that starts it,
/// so closing the window during the start still stops it.
pub type SharedChild = Arc<Mutex<Option<Child>>>;

pub fn stop(child: &SharedChild) {
    let owned = child.lock().ok().and_then(|mut slot| slot.take());
    if let Some(mut process) = owned {
        let _ = process.kill();
        let _ = process.wait();
    }
}

pub fn port_range() -> Vec<u16> {
    // WEB_UI_PORT pins one port (used by the tests and by people who care).
    match std::env::var("WEB_UI_PORT").ok().and_then(|v| v.parse().ok()) {
        Some(port) => vec![port],
        None => (FIRST_PORT..=LAST_PORT).collect(),
    }
}

pub fn port_open(port: u16) -> bool {
    let address = SocketAddr::from(([127, 0, 0, 1], port));
    TcpStream::connect_timeout(&address, Duration::from_millis(200)).is_ok()
}

/// The version of *our* engine on this port. None when the port is free or
/// belongs to another program (Ollama also answers `/api/version`).
pub fn probe_version(port: u16) -> Option<String> {
    let address = SocketAddr::from(([127, 0, 0, 1], port));
    let mut stream = TcpStream::connect_timeout(&address, Duration::from_millis(400)).ok()?;
    stream.set_read_timeout(Some(Duration::from_secs(3))).ok()?;
    stream
        .write_all(b"GET /api/version HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")
        .ok()?;
    let mut text = String::new();
    stream.take(64 * 1024).read_to_string(&mut text).ok()?;
    engine_version(text.split("\r\n\r\n").nth(1)?)
}

fn engine_version(body: &str) -> Option<String> {
    let value: serde_json::Value = serde_json::from_str(body.trim()).ok()?;
    if value.get("app")?.as_str()? != "llmoptimiser" {
        return None;
    }
    Some(value.get("version")?.as_str()?.to_string())
}

/// Per-user data folder of an installed app (mirrored in `lm_optimizer/paths.py`).
pub fn data_home() -> PathBuf {
    let from = |name: &str| std::env::var_os(name).filter(|v| !v.is_empty()).map(PathBuf::from);
    let base = if cfg!(windows) {
        from("LOCALAPPDATA").map(|dir| dir.join("LLMOptimiser"))
    } else if cfg!(target_os = "macos") {
        from("HOME").map(|dir| dir.join("Library/Application Support/LLMOptimiser"))
    } else {
        from("XDG_DATA_HOME")
            .or_else(|| from("HOME").map(|dir| dir.join(".local/share")))
            .map(|dir| dir.join("llmoptimiser"))
    };
    base.unwrap_or_else(|| std::env::temp_dir().join("llmoptimiser"))
}

pub fn log_path() -> PathBuf {
    data_home().join("logs").join("engine.log")
}

/// The source checkout this program was built in, if any.
pub fn checkout() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    exe.ancestors()
        .skip(1)
        .find(|dir| dir.join("pyproject.toml").is_file() && dir.join("lm_optimizer").is_dir())
        .map(Path::to_path_buf)
}

/// Folder for `data/` and `results/`: LM_OPTIMIZER_HOME, the checkout, or one
/// folder per user. Never the folder the program was opened from.
fn app_root() -> PathBuf {
    std::env::var_os("LM_OPTIMIZER_HOME")
        .filter(|home| !home.is_empty())
        .map(PathBuf::from)
        .or_else(checkout)
        .unwrap_or_else(data_home)
}

fn bundled_engine() -> Option<PathBuf> {
    let name = if cfg!(windows) { "llmoptimiser-engine.exe" } else { "llmoptimiser-engine" };
    let exe = std::env::current_exe().ok()?;
    let folder = exe.parent()?;
    [folder.join("engine"), folder.join("../Resources/engine")]
        .into_iter()
        .map(|dir| dir.join(name))
        .find(|path| path.is_file())
}

/// Absolute path of a program on PATH. A bare name would let Windows pick a
/// file from the current folder first.
pub fn find_on_path(names: &[&str]) -> Vec<PathBuf> {
    let path = std::env::var_os("PATH").unwrap_or_default();
    let folders: Vec<PathBuf> = std::env::split_paths(&path).filter(|dir| dir.is_absolute()).collect();
    names
        .iter()
        .flat_map(|name| folders.iter().map(move |dir| dir.join(name)))
        .filter(|file| file.is_file())
        .collect()
}

/// A command that never flashes a console window.
pub fn quiet(program: impl AsRef<std::ffi::OsStr>) -> Command {
    #[allow(unused_mut)]
    let mut command = Command::new(program);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        command.creation_flags(CREATE_NO_WINDOW);
    }
    command.stdin(Stdio::null());
    command
}

/// True when this Python can import the engine and its web server.
fn has_package(python: &Path, root: &Path) -> bool {
    quiet(python)
        .args(["-c", "import importlib.util as u, sys; sys.exit(not (u.find_spec('lm_optimizer') and u.find_spec('uvicorn')))"])
        .current_dir(root)
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .is_ok_and(|status| status.success())
}

fn find_engine(root: &Path) -> Option<(PathBuf, Vec<&'static str>)> {
    if let Some(engine) = bundled_engine() {
        return Some((engine, vec!["web"]));
    }
    let venv = if cfg!(windows) { ".venv/Scripts/python.exe" } else { ".venv/bin/python" };
    let names: &[&str] = if cfg!(windows) { &["python.exe", "py.exe"] } else { &["python3", "python"] };
    checkout()
        .into_iter()
        .map(|dir| dir.join(venv))
        .filter(|python| python.is_file())
        .chain(find_on_path(names))
        .find(|python| has_package(python, root))
        .map(|python| (python, vec!["-m", "lm_optimizer.web_main"]))
}

fn log_tail() -> String {
    let bytes = std::fs::read(log_path()).unwrap_or_default();
    let text = String::from_utf8_lossy(&bytes);
    let lines: Vec<&str> = text.lines().filter(|line| !line.trim().is_empty()).collect();
    lines[lines.len().saturating_sub(3)..].join("\n")
}

/// Use a running engine or start one. Blocks: call it from a worker thread.
pub fn launch(child: &SharedChild) -> Result<u16, String> {
    let ports = port_range();
    let ours = env!("CARGO_PKG_VERSION");
    let mut free = None;
    for port in ports {
        if !port_open(port) {
            free = free.or(Some(port));
        } else if probe_version(port).as_deref() == Some(ours) {
            return Ok(port);
        }
    }
    let port = free.ok_or(tr("Every port from 8080 to 8099 is used by another program. Close one of them and try again."))?;
    let root = app_root();
    std::fs::create_dir_all(&root).map_err(|e| trf!("The data folder {} cannot be created: {}", root.display(), e))?;
    let (program, arguments) = find_engine(&root).ok_or(
        tr("The engine is missing. Download the complete package again and unpack the whole folder, not only the program file."),
    )?;
    let log = log_path();
    if let Some(dir) = log.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    let output = std::fs::File::create(&log).map_err(|e| trf!("{} cannot be written: {}", log.display(), e))?;
    let errors = output.try_clone().map_err(|e| e.to_string())?;
    let process = quiet(&program)
        .args(arguments)
        .env("WEB_UI_PORT", port.to_string())
        .env("LM_OPTIMIZER_HOME", &root)
        .env("LM_OPTIMIZER_PARENT_PID", std::process::id().to_string())
        .env("PYTHONUNBUFFERED", "1")
        .env("PYTHONUTF8", "1")
        .current_dir(&root)
        .stdout(output)
        .stderr(errors)
        .spawn()
        .map_err(|e| trf!("The engine cannot be started: {}", e))?;
    *child.lock().map_err(|_| tr("The engine state is unavailable."))? = Some(process);

    let started = Instant::now();
    while started.elapsed() < START_LIMIT {
        if probe_version(port).is_some() {
            return Ok(port);
        }
        let ended = child
            .lock()
            .ok()
            .and_then(|mut slot| slot.as_mut().map(|process| process.try_wait()))
            .is_none_or(|state| !matches!(state, Ok(None)));
        if ended {
            stop(child);
            return Err(trf!("The engine stopped during its start.\n{}", log_tail()));
        }
        std::thread::sleep(Duration::from_millis(150));
    }
    stop(child);
    Err(tr("The engine did not answer within 90 seconds.").into())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_our_engine_is_recognised() {
        let ours = r#"{"app":"llmoptimiser","version":"1.2.3","engine":"bundled"}"#;
        assert_eq!(engine_version(ours).as_deref(), Some("1.2.3"));
        // Ollama answers the same address with only a version.
        assert_eq!(engine_version(r#"{"version":"0.5.1"}"#), None);
        assert_eq!(engine_version("<html>"), None);
    }

    #[test]
    fn stopping_twice_is_harmless() {
        let child = SharedChild::default();
        stop(&child);
        stop(&child);
    }
}
