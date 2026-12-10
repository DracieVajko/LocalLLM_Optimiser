//! Native (pure Rust) window for the LocalLLM Optimiser.
//!
//! The Web UI is still served by the Python engine and stays usable in a
//! browser; this window is the optional desktop front-end. It talks to the
//! same REST API over HTTP, so both interfaces always show the same state.
//!
//! The UI is egui (immediate mode, GPU-rendered): no WebView, no Chromium.

use std::process::Child;
use std::time::Duration;

use eframe::egui;
use serde_json::Value;

const HOST: &str = "127.0.0.1";

#[derive(Clone, Copy, PartialEq, Eq)]
enum View {
    Overview,
    Models,
    Sandbox,
}

/// One HTTP client for the local server. No TLS: the API is loopback HTTP.
fn agent() -> ureq::Agent {
    ureq::Agent::config_builder()
        .timeout_global(Some(Duration::from_secs(30)))
        .build()
        .new_agent()
}

fn get_json(agent: &ureq::Agent, port: u16, path: &str) -> Result<Value, String> {
    let url = format!("http://{HOST}:{port}{path}");
    let mut response = agent.get(&url).call().map_err(|e| e.to_string())?;
    let text = response
        .body_mut()
        .read_to_string()
        .map_err(|e| e.to_string())?;
    serde_json::from_str(&text).map_err(|e| format!("invalid JSON from {path}: {e}"))
}

fn open_in_browser(port: u16) {
    let url = format!("http://{HOST}:{port}/");
    #[cfg(windows)]
    {
        // `cmd /C start "" <url>` - the empty title argument is required.
        let _ = std::process::Command::new("cmd")
            .args(["/C", "start", "", &url])
            .spawn();
    }
    #[cfg(not(windows))]
    {
        let _ = std::process::Command::new("xdg-open").arg(&url).spawn();
    }
}

pub struct NativeApp {
    agent: ureq::Agent,
    port: Option<u16>,
    /// The server this window started (killed when the window closes).
    child: Option<Child>,
    view: View,
    version: String,
    provider: String,
    models: Vec<String>,
    runs: Vec<Value>,
    selected: Option<usize>,
    detail: Option<Value>,
    status: String,
}

impl NativeApp {
    pub fn new(port: Option<u16>, child: Option<Child>) -> Self {
        let mut app = Self {
            agent: agent(),
            port,
            child,
            view: View::Overview,
            version: String::new(),
            provider: String::new(),
            models: Vec::new(),
            runs: Vec::new(),
            selected: None,
            detail: None,
            status: String::new(),
        };
        app.refresh();
        app
    }

    fn refresh(&mut self) {
        let Some(port) = self.port else {
            self.status = "No server: no free port in 8080-8099.".into();
            return;
        };
        self.status.clear();
        match get_json(&self.agent, port, "/api/version") {
            Ok(value) => {
                self.version = value
                    .get("version")
                    .and_then(Value::as_str)
                    .unwrap_or("?")
                    .to_string()
            }
            Err(error) => {
                self.status = format!("Server not reachable: {error}");
                return;
            }
        }
        if let Ok(value) = get_json(&self.agent, port, "/api/lab/loaded-models") {
            self.provider = value
                .get("provider")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string();
            self.models = value
                .get("models")
                .and_then(Value::as_array)
                .map(|items| {
                    items
                        .iter()
                        .map(|item| {
                            item.get("id")
                                .and_then(Value::as_str)
                                .map(str::to_string)
                                .unwrap_or_else(|| item.to_string())
                        })
                        .collect()
                })
                .unwrap_or_default();
        }
        if let Ok(value) = get_json(&self.agent, port, "/api/sandbox/runs?limit=50") {
            self.runs = value
                .get("runs")
                .and_then(Value::as_array)
                .cloned()
                .unwrap_or_default();
        }
    }

    fn open_detail(&mut self, index: usize) {
        self.selected = Some(index);
        self.detail = self
            .port
            .and_then(|port| get_json(&self.agent, port, &format!("/api/sandbox/run/{index}")).ok());
    }

    fn score_text(run: &Value, key: &str) -> String {
        match run.get(key) {
            Some(Value::Number(number)) => format!("{number:.2}"),
            _ => "-".into(),
        }
    }

    fn overview(&mut self, ui: &mut egui::Ui) {
        ui.heading("LocalLLM Optimiser");
        ui.add_space(4.0);
        ui.label(format!(
            "Server: {}  (port {})",
            if self.version.is_empty() { "-" } else { &self.version },
            self.port.map(|p| p.to_string()).unwrap_or_else(|| "-".into())
        ));
        if !self.provider.is_empty() {
            ui.label(format!("Inference provider: {}", self.provider));
        }
        ui.label(format!("Loaded models: {}", self.models.len()));
        ui.label(format!("Recorded sandbox runs: {}", self.runs.len()));
        ui.add_space(8.0);
        ui.label(
            "The same data is served to the Web UI in your browser; both read \
             the same local API.",
        );
    }

    fn models_view(&mut self, ui: &mut egui::Ui) {
        ui.heading("Loaded models");
        if self.models.is_empty() {
            ui.label("No model is loaded right now.");
        }
        for model in &self.models {
            ui.monospace(model);
        }
    }

    fn sandbox_view(&mut self, ui: &mut egui::Ui) {
        ui.heading("Sandbox runs");
        ui.label("Newest first. Click a run for its detail.");
        ui.add_space(6.0);
        egui::ScrollArea::vertical()
            .max_height(260.0)
            .show(ui, |ui| {
                for index in 0..self.runs.len() {
                    let run = self.runs[index].clone();
                    let model = run.get("model").and_then(Value::as_str).unwrap_or("?");
                    let task = run.get("task").and_then(Value::as_str).unwrap_or("?");
                    let ts = run.get("ts").and_then(Value::as_str).unwrap_or("");
                    let final_score = Self::score_text(&run, "final_score");
                    let best = Self::score_text(&run, "best_score");
                    let ok = run.get("final_success").and_then(Value::as_bool).unwrap_or(false);
                    let mark = if ok { "PASS" } else { "fail" };
                    let label = format!(
                        "{ts}  {model}  {task}  final={final_score}  best={best}  {mark}"
                    );
                    if ui
                        .selectable_label(self.selected == Some(index), label)
                        .clicked()
                    {
                        self.open_detail(index);
                    }
                }
            });
        ui.separator();
        if let Some(detail) = &self.detail {
            egui::ScrollArea::vertical().show(ui, |ui| {
                let model = detail.get("model").and_then(Value::as_str).unwrap_or("?");
                let task = detail.get("task").and_then(Value::as_str).unwrap_or("?");
                ui.heading(format!("{task} - {model}"));
                ui.label(format!(
                    "final {}   best {}   status {}",
                    Self::score_text(detail, "final_score"),
                    Self::score_text(detail, "best_score"),
                    detail.get("status").and_then(Value::as_str).unwrap_or("?")
                ));
                if let Some(groups) = detail.get("score_groups").and_then(Value::as_object) {
                    if !groups.is_empty() {
                        let text = groups
                            .iter()
                            .map(|(name, value)| format!("{name} {value}"))
                            .collect::<Vec<_>>()
                            .join("   ");
                        ui.label(text);
                    }
                }
                if let Some(failures) = detail.get("critical_failures").and_then(Value::as_array) {
                    if !failures.is_empty() {
                        ui.colored_label(
                            egui::Color32::from_rgb(220, 80, 80),
                            format!(
                                "critical: {}",
                                failures
                                    .iter()
                                    .filter_map(Value::as_str)
                                    .collect::<Vec<_>>()
                                    .join(", ")
                            ),
                        );
                    }
                }
                if let Some(error) = detail.get("error").and_then(Value::as_str) {
                    if !error.is_empty() {
                        ui.label(format!("error: {error}"));
                    }
                }
                if let Some(artifacts) = detail.get("artifacts").and_then(Value::as_array) {
                    ui.label(format!(
                        "artifacts: {}",
                        artifacts
                            .iter()
                            .filter_map(Value::as_str)
                            .collect::<Vec<_>>()
                            .join(", ")
                    ));
                }
                if let Some(workdir) = detail.get("workdir").and_then(Value::as_str) {
                    ui.monospace(workdir);
                }
            });
        }
    }
}

impl Drop for NativeApp {
    fn drop(&mut self) {
        // Stop only the server this window started.
        if let Some(server) = self.child.as_mut() {
            let _ = server.kill();
        }
    }
}

impl eframe::App for NativeApp {
    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        egui::Panel::top("bar").show(ui, |ui| {
            ui.horizontal(|ui| {
                ui.heading("LocalLLM Optimiser");
                ui.separator();
                if ui.button("Refresh").clicked() {
                    self.refresh();
                }
                if ui.button("Open Web UI").clicked() {
                    if let Some(port) = self.port {
                        open_in_browser(port);
                    }
                }
                if ui.button("Quit").clicked() {
                    ui.ctx().send_viewport_cmd(egui::ViewportCommand::Close);
                }
            });
            if !self.status.is_empty() {
                ui.colored_label(egui::Color32::from_rgb(220, 80, 80), &self.status);
            }
        });
        egui::Panel::left("nav").show(ui, |ui| {
            ui.add_space(8.0);
            for (view, label) in [
                (View::Overview, "Overview"),
                (View::Models, "Models"),
                (View::Sandbox, "Sandbox runs"),
            ] {
                if ui.selectable_label(self.view == view, label).clicked() {
                    self.view = view;
                }
            }
        });
        egui::CentralPanel::default().show(ui, |ui| match self.view {
            View::Overview => self.overview(ui),
            View::Models => self.models_view(ui),
            View::Sandbox => self.sandbox_view(ui),
        });
    }
}

/// Open the native window. Blocks until it is closed.
pub fn run(port: Option<u16>, child: Option<Child>) -> eframe::Result<()> {
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_inner_size([1200.0, 800.0])
            .with_title("LocalLLM Optimiser"),
        ..Default::default()
    };
    eframe::run_native(
        "LocalLLM Optimiser",
        options,
        Box::new(move |_cc| Ok(Box::new(NativeApp::new(port, child)))),
    )
}
