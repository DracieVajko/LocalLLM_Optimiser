//! The optional Web UI shell: the Web UI inside a native wry/tao window.
//!
//! Compiled only with `--features webui`. The native egui window is the
//! default and needs no WebView at all.

use std::process::Child;

use tao::dpi::LogicalSize;
use tao::event::{Event, WindowEvent};
use tao::event_loop::{ControlFlow, EventLoopBuilder};
use tao::window::WindowBuilder;
use wry::WebViewBuilder;

use crate::HOST;

fn error_page(message: &str) -> String {
    format!(
        "data:text/html,<body style='font:15px system-ui;padding:2rem'>\
         <h1>LocalLLM Optimiser</h1><p>{message}</p>\
         <p>Start it with <code>python -m lm_optimizer.web_main</code> \
         (optionally <code>WEB_UI_PORT=8090</code>) and reopen this window.</p>",
    )
}

pub fn run(port: Option<u16>, mut child: Option<Child>) {
    let event_loop = EventLoopBuilder::new().build();
    let window = WindowBuilder::new()
        .with_title("LocalLLM Optimiser")
        .with_inner_size(LogicalSize::new(1440.0, 900.0))
        .build(&event_loop)
        .expect("window");

    let url = match port {
        Some(port) => format!("http://{HOST}:{port}/"),
        None => error_page("No free port in 8080-8099 and no running server found."),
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
