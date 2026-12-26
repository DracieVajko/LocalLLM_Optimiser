//! Desktop front-end for the LLMOptimiser.
//!
//! The window is pure Rust (egui): no WebView and no browser. It opens at once,
//! then `engine.rs` starts the local engine and the window shows the progress.

// Release builds are GUI apps: no console window. Debug builds keep the
// console so `--probe` can print.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod api;
mod engine;
mod i18n;
mod native;
mod update;

fn main() {
    // Headless self-check: which server owns which port?
    //   llm-optimiser-desktop --probe
    if std::env::args().any(|arg| arg == "--probe") {
        for port in engine::port_range() {
            if engine::port_open(port) {
                println!("port={port} open=true ours={:?}", engine::probe_version(port));
            }
        }
        return;
    }
    update::clean_old();
    if let Err(error) = native::run() {
        eprintln!("native UI failed: {error}");
    }
}
