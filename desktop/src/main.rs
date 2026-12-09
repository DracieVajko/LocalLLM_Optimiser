//! Native desktop window for the LocalLLM Optimiser Web UI.
//!
//! The engine stays the Python package (one source of truth): this binary is
//! a native Rust shell that starts the local web server when it is not already
//! running and shows it in an embedded WebView window. Closing the window
//! stops only the server this app started. The CLI remains a separate,
//! optional interface - nothing here replaces it.

use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::process::{Child, Command};
use std::time::{Duration, Instant};

use tao::dpi::LogicalSize;
use tao::event::{Event, WindowEvent};
use tao::event_loop::{ControlFlow, EventLoopBuilder};
use tao::window::WindowBuilder;
use wry::WebViewBuilder;

const HOST: &str = "127.0.0.1";

fn port() -> u16 {
    std::env::var("WEB_UI_PORT")
        .ok()
        .and_then(|value| value.parse().ok())
        .unwrap_or(8080)
}

fn address() -> Option<SocketAddr> {
    format!("{HOST}:{}", port()).parse().ok()
}

/// True when something accepts connections on the port.
fn port_open() -> bool {
    match address() {
        Some(address) => TcpStream::connect_timeout(&address, Duration::from_millis(250)).is_ok(),
        None => false,
    }
}

/// The version body of *our* server, or None when the port is free or served
/// by a different program. Another app on the same port must never be shown
/// as if it were this UI.
fn probe_version() -> Option<String> {
    let mut stream = TcpStream::connect_timeout(&address()?, Duration::from_millis(500)).ok()?;
    stream
        .set_read_timeout(Some(Duration::from_secs(3)))
        .ok()?;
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

/// Start the web server unless our server already serves the port.
///
/// `python` is the usual launcher; `py` (the Windows launcher) is the
/// fallback. The returned child is the server we own and may stop.
fn start_server() -> Option<Child> {
    for launcher in ["python", "py"] {
        let child = Command::new(launcher)
            .args(["-m", "lm_optimizer.web_main"])
            .env("WEB_UI_PORT", port().to_string())
            .spawn();
        if let Ok(child) = child {
            return Some(child);
        }
    }
    None
}

fn wait_until_ready(deadline: Duration) -> bool {
    let started = Instant::now();
    while started.elapsed() < deadline {
        if probe_version().is_some() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(200));
    }
    false
}

fn error_page(message: &str) -> String {
    format!(
        "data:text/html,<body style='font:15px system-ui;padding:2rem'>\
         <h1>LocalLLM Optimiser</h1><p>{message}</p>\
         <p>Start it with <code>python -m lm_optimizer.web_main</code> \
         (optionally <code>WEB_UI_PORT=8090</code>) and reopen this window.</p>",
    )
}

fn main() {
    // Headless self-check: which server owns the port?
    //   llm-optimiser-desktop --probe
    if std::env::args().any(|arg| arg == "--probe") {
        let ours = probe_version();
        println!("port={} open={} ours={:?}", port(), port_open(), ours);
        return;
    }

    let foreign = probe_version().is_none() && port_open();
    let mut child = if foreign { None } else { start_server() };
    let ready = !foreign && (probe_version().is_some() || wait_until_ready(Duration::from_secs(90)));

    let event_loop = EventLoopBuilder::new().build();
    let window = WindowBuilder::new()
        .with_title("LocalLLM Optimiser")
        .with_inner_size(LogicalSize::new(1440.0, 900.0))
        .build(&event_loop)
        .expect("window");

    let url = if foreign {
        error_page(&format!(
            "Port {} is used by another program - refusing to show it as this UI.",
            port()
        ))
    } else if ready {
        format!("http://{HOST}:{}/", port())
    } else {
        error_page("The local server did not start.")
    };

    let _webview = WebViewBuilder::new()
        .with_url(url)
        .build(&window)
        .expect("webview");

    event_loop.run(move |event, _, control_flow| {
        *control_flow = ControlFlow::Wait;
        if let Event::WindowEvent {
            event: WindowEvent::CloseRequested,
            ..
        } = event
        {
            // Stop only the server this app started.
            if let Some(server) = child.as_mut() {
                let _ = server.kill();
            }
            *control_flow = ControlFlow::Exit;
        }
    });
}
