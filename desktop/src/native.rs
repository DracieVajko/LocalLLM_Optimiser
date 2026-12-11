//! Native (pure Rust) window for the LocalLLM Optimiser.
//!
//! The Web UI is still served by the Python engine and stays usable in a
//! browser; this window is the optional desktop front-end. It talks to the
//! same REST API over HTTP, so both interfaces always show the same state.
//!
//! The UI is egui (immediate mode, GPU-rendered): no WebView, no Chromium. It
//! deliberately follows the Web UI's visual language (same palette, top bar,
//! side navigation, card layout, score pills) so the two front-ends feel like
//! one application.

use std::process::Child;
use std::time::Duration;

use eframe::egui;
use serde_json::Value;

const HOST: &str = "127.0.0.1";

// The Web UI's own design tokens (workspace.html): the native window uses
// the same palette, so both front-ends look like one product.
const BG: egui::Color32 = egui::Color32::from_rgb(0xf7, 0xf8, 0xfc); // --bg
const CARD: egui::Color32 = egui::Color32::from_rgb(0xff, 0xff, 0xff); // --surface
const BORDER: egui::Color32 = egui::Color32::from_rgb(0xdf, 0xe3, 0xed); // --border
const TEXT: egui::Color32 = egui::Color32::from_rgb(0x11, 0x18, 0x27); // --fg
const MUTED: egui::Color32 = egui::Color32::from_rgb(0x5f, 0x66, 0x74); // --muted
const PRIMARY: egui::Color32 = egui::Color32::from_rgb(0x4f, 0x46, 0xe5); // --accent
const SUCCESS: egui::Color32 = egui::Color32::from_rgb(0x10, 0xb9, 0x81); // --success
const SUCCESS_BG: egui::Color32 = egui::Color32::from_rgb(0xec, 0xfd, 0xf5);
const ERROR: egui::Color32 = egui::Color32::from_rgb(0xef, 0x44, 0x44); // --danger
const ERROR_BG: egui::Color32 = egui::Color32::from_rgb(0xfe, 0xf2, 0xf2);
const WARN: egui::Color32 = egui::Color32::from_rgb(0xd9, 0x77, 0x06);
const WARN_BG: egui::Color32 = egui::Color32::from_rgb(0xff, 0xfb, 0xeb);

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

/// Apply the Web UI palette to egui's light theme.
fn apply_theme(ctx: &egui::Context) {
    ctx.all_styles_mut(|style| {
        let mut visuals = egui::Visuals::light();
        visuals.panel_fill = BG;
        visuals.window_fill = CARD;
        visuals.extreme_bg_color = CARD;
        visuals.faint_bg_color = BG;
        visuals.override_text_color = Some(TEXT);
        visuals.hyperlink_color = PRIMARY;
        visuals.selection.bg_fill = PRIMARY.linear_multiply(0.25);
        visuals.selection.stroke = egui::Stroke::new(1.0, PRIMARY);
        visuals.window_stroke = egui::Stroke::new(1.0, BORDER);
        for widget in [
            &mut visuals.widgets.inactive,
            &mut visuals.widgets.hovered,
            &mut visuals.widgets.active,
            &mut visuals.widgets.open,
        ] {
            widget.corner_radius = egui::CornerRadius::same(10);
        }
        visuals.widgets.inactive.bg_fill = CARD;
        visuals.widgets.inactive.weak_bg_fill = CARD;
        visuals.widgets.inactive.bg_stroke = egui::Stroke::new(1.0, BORDER);
        visuals.widgets.hovered.bg_fill = BG;
        visuals.widgets.hovered.weak_bg_fill = BG;
        visuals.widgets.hovered.bg_stroke = egui::Stroke::new(1.0, PRIMARY);
        visuals.widgets.active.bg_fill = PRIMARY.linear_multiply(0.15);
        style.visuals = visuals;
        style.spacing.item_spacing = egui::vec2(8.0, 6.0);
        style.spacing.button_padding = egui::vec2(10.0, 5.0);
        use egui::{FontFamily, FontId, TextStyle};
        style.text_styles = [
            (TextStyle::Heading, FontId::new(19.0, FontFamily::Proportional)),
            (TextStyle::Body, FontId::new(13.5, FontFamily::Proportional)),
            (TextStyle::Button, FontId::new(13.0, FontFamily::Proportional)),
            (TextStyle::Small, FontId::new(11.0, FontFamily::Proportional)),
            (TextStyle::Monospace, FontId::new(12.0, FontFamily::Monospace)),
        ]
        .into();
    });
}

/// A rounded badge (the Web UI's status pill).
fn badge(ui: &mut egui::Ui, text: &str, fg: egui::Color32, bg: egui::Color32) {
    egui::Frame::NONE
        .fill(bg)
        .corner_radius(egui::CornerRadius::same(4))
        .inner_margin(egui::Margin::symmetric(6, 1))
        .show(ui, |ui| {
            ui.label(egui::RichText::new(text).small().strong().color(fg));
        });
}

/// A white card with a title, like the Web UI's panels.
fn card<R>(
    ui: &mut egui::Ui,
    title: &str,
    add: impl FnOnce(&mut egui::Ui) -> R,
) -> R {
    egui::Frame::NONE
        .fill(CARD)
        .stroke(egui::Stroke::new(1.0, BORDER))
        .corner_radius(egui::CornerRadius::same(16))
        .inner_margin(egui::Margin::same(12))
        .show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.label(egui::RichText::new(title).strong().size(14.0));
            ui.add_space(6.0);
            add(ui)
        })
        .inner
}

fn score_pill(ui: &mut egui::Ui, score: Option<f64>) {
    match score {
        Some(value) => {
            let (fg, bg) = if value >= 0.999 {
                (SUCCESS, SUCCESS_BG)
            } else if value > 0.0 {
                (WARN, WARN_BG)
            } else {
                (ERROR, ERROR_BG)
            };
            badge(ui, &format!("{value:.2}"), fg, bg);
        }
        None => {
            badge(ui, "-", MUTED, BG);
        }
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

    fn score_of(run: &Value, key: &str) -> Option<f64> {
        run.get(key).and_then(Value::as_f64)
    }

    fn text_of<'a>(run: &'a Value, key: &str) -> &'a str {
        run.get(key).and_then(Value::as_str).unwrap_or("")
    }

    fn overview(&mut self, ui: &mut egui::Ui) {
        card(ui, "Server", |ui| {
            egui::Grid::new("overview").num_columns(2).show(ui, |ui| {
                ui.label(egui::RichText::new("Version").color(MUTED));
                ui.label(if self.version.is_empty() { "-" } else { &self.version });
                ui.end_row();
                ui.label(egui::RichText::new("Port").color(MUTED));
                ui.monospace(
                    self.port
                        .map(|p| p.to_string())
                        .unwrap_or_else(|| "-".into()),
                );
                ui.end_row();
                ui.label(egui::RichText::new("Inference provider").color(MUTED));
                ui.label(if self.provider.is_empty() {
                    "-"
                } else {
                    &self.provider
                });
                ui.end_row();
                ui.label(egui::RichText::new("Loaded models").color(MUTED));
                ui.label(self.models.len().to_string());
                ui.end_row();
                ui.label(egui::RichText::new("Recorded sandbox runs").color(MUTED));
                ui.label(self.runs.len().to_string());
                ui.end_row();
            });
        });
        ui.add_space(10.0);
        card(ui, "Interfaces", |ui| {
            ui.label(
                "Both front-ends read the same local API: the Web UI in your \
                 browser and this native window.",
            );
            ui.add_space(6.0);
            if ui
                .add(
                    egui::Button::new(
                        egui::RichText::new("Open Web UI in browser").color(CARD),
                    )
                    .fill(PRIMARY),
                )
                .clicked()
            {
                if let Some(port) = self.port {
                    open_in_browser(port);
                }
            }
        });
    }

    fn models_view(&mut self, ui: &mut egui::Ui) {
        card(ui, "Loaded models", |ui| {
            if self.models.is_empty() {
                ui.label(egui::RichText::new("No model is loaded right now.").color(MUTED));
            }
            for model in &self.models {
                ui.monospace(model);
            }
        });
    }

    fn sandbox_view(&mut self, ui: &mut egui::Ui) {
        card(ui, "Sandbox runs", |ui| {
            ui.label(
                egui::RichText::new("Newest first. Click a run for its detail.")
                    .small()
                    .color(MUTED),
            );
            ui.add_space(4.0);
            egui::ScrollArea::vertical()
                .max_height(260.0)
                .id_salt("runs")
                .show(ui, |ui| {
                    egui::Grid::new("runs_table")
                        .striped(true)
                        .num_columns(6)
                        .spacing([12.0, 4.0])
                        .show(ui, |ui| {
                            for header in ["Time", "Model", "Task", "Final", "Best", "Result"] {
                                ui.label(
                                    egui::RichText::new(header)
                                        .small()
                                        .strong()
                                        .color(MUTED),
                                );
                            }
                            ui.end_row();
                            for index in 0..self.runs.len() {
                                let run = self.runs[index].clone();
                                let selected = self.selected == Some(index);
                                let ts = Self::text_of(&run, "ts");
                                let short_ts = ts.get(5..16).unwrap_or(ts);
                                let model = Self::text_of(&run, "model");
                                let task = Self::text_of(&run, "task");
                                let clicked = ui
                                    .selectable_label(selected, short_ts)
                                    .clicked();
                                let clicked = ui
                                    .selectable_label(selected, truncate(model, 28))
                                    .clicked()
                                    || clicked;
                                let clicked = ui
                                    .selectable_label(selected, truncate(task, 22))
                                    .clicked()
                                    || clicked;
                                score_pill(ui, Self::score_of(&run, "final_score"));
                                score_pill(ui, Self::score_of(&run, "best_score"));
                                let ok = run
                                    .get("final_success")
                                    .and_then(Value::as_bool)
                                    .unwrap_or(false);
                                if ok {
                                    badge(ui, "PASS", SUCCESS, SUCCESS_BG);
                                } else {
                                    badge(ui, "fail", ERROR, ERROR_BG);
                                }
                                ui.end_row();
                                if clicked {
                                    self.open_detail(index);
                                }
                            }
                        });
                });
        });
        if let Some(detail) = &self.detail {
            ui.add_space(10.0);
            let model = Self::text_of(detail, "model").to_string();
            let task = Self::text_of(detail, "task").to_string();
            card(ui, &format!("{task} - {model}"), |ui| {
                egui::Grid::new("detail").num_columns(2).show(ui, |ui| {
                    ui.label(egui::RichText::new("Final").color(MUTED));
                    score_pill(ui, Self::score_of(detail, "final_score"));
                    ui.end_row();
                    ui.label(egui::RichText::new("Best").color(MUTED));
                    score_pill(ui, Self::score_of(detail, "best_score"));
                    ui.end_row();
                    if let Some(groups) =
                        detail.get("score_groups").and_then(Value::as_object)
                    {
                        if !groups.is_empty() {
                            ui.label(egui::RichText::new("Groups").color(MUTED));
                            ui.horizontal(|ui| {
                                for (name, value) in groups {
                                    let score = value.as_f64().unwrap_or(0.0);
                                    badge(
                                        ui,
                                        &format!("{name} {score:.2}"),
                                        MUTED,
                                        BG,
                                    );
                                }
                            });
                            ui.end_row();
                        }
                    }
                    ui.label(egui::RichText::new("Status").color(MUTED));
                    ui.label(Self::text_of(detail, "status"));
                    ui.end_row();
                    if let Some(failures) =
                        detail.get("critical_failures").and_then(Value::as_array)
                    {
                        if !failures.is_empty() {
                            ui.label(egui::RichText::new("Critical").color(MUTED));
                            ui.label(
                                egui::RichText::new(
                                    failures
                                        .iter()
                                        .filter_map(Value::as_str)
                                        .collect::<Vec<_>>()
                                        .join(", "),
                                )
                                .color(ERROR),
                            );
                            ui.end_row();
                        }
                    }
                    let error = Self::text_of(detail, "error");
                    if !error.is_empty() {
                        ui.label(egui::RichText::new("Error").color(MUTED));
                        ui.label(egui::RichText::new(error).color(ERROR));
                        ui.end_row();
                    }
                    if let Some(artifacts) =
                        detail.get("artifacts").and_then(Value::as_array)
                    {
                        ui.label(egui::RichText::new("Artifacts").color(MUTED));
                        ui.label(
                            artifacts
                                .iter()
                                .filter_map(Value::as_str)
                                .collect::<Vec<_>>()
                                .join(", "),
                        );
                        ui.end_row();
                    }
                    ui.label(egui::RichText::new("Workdir").color(MUTED));
                    ui.monospace(Self::text_of(detail, "workdir"));
                    ui.end_row();
                });
            });
        }
    }
}

fn truncate(text: &str, max: usize) -> String {
    if text.chars().count() <= max {
        return text.to_string();
    }
    let short: String = text.chars().take(max.saturating_sub(1)).collect();
    format!("{short}…")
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
        egui::Panel::top("bar")
            .frame(egui::Frame::NONE.fill(CARD).inner_margin(egui::Margin::symmetric(14, 8)))
            .show(ui, |ui| {
                ui.horizontal(|ui| {
                    ui.label(egui::RichText::new("LocalLLM Optimiser").strong().size(17.0));
                    if !self.version.is_empty() {
                        badge(ui, &format!("v{}", self.version), PRIMARY, BG);
                    }
                    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                        if ui
                            .add(
                                egui::Button::new(
                                    egui::RichText::new("Quit").color(TEXT),
                                )
                                .fill(CARD),
                            )
                            .clicked()
                        {
                            ui.ctx().send_viewport_cmd(egui::ViewportCommand::Close);
                        }
                        if ui
                            .add(
                                egui::Button::new(
                                    egui::RichText::new("Refresh").color(TEXT),
                                )
                                .fill(CARD),
                            )
                            .clicked()
                        {
                            self.refresh();
                        }
                        if ui
                            .add(
                                egui::Button::new(
                                    egui::RichText::new("Open Web UI")
                                        .color(CARD),
                                )
                                .fill(PRIMARY),
                            )
                            .clicked()
                        {
                            if let Some(port) = self.port {
                                open_in_browser(port);
                            }
                        }
                    });
                });
                if !self.status.is_empty() {
                    ui.label(egui::RichText::new(&self.status).color(ERROR));
                }
            });
        egui::Panel::left("nav")
            .resizable(false)
            .exact_size(170.0)
            .frame(egui::Frame::NONE.fill(CARD).inner_margin(egui::Margin::symmetric(10, 12)))
            .show(ui, |ui| {
                ui.label(egui::RichText::new("NAVIGATION").small().strong().color(MUTED));
                ui.add_space(4.0);
                for (view, label) in [
                    (View::Overview, "Overview"),
                    (View::Models, "Models"),
                    (View::Sandbox, "Sandbox runs"),
                ] {
                    let width = ui.available_width();
                    if ui
                        .add_sized(
                            [width, 26.0],
                            egui::Button::selectable(self.view == view, label),
                        )
                        .clicked()
                    {
                        self.view = view;
                    }
                }
                ui.with_layout(egui::Layout::bottom_up(egui::Align::LEFT), |ui| {
                    ui.label(
                        egui::RichText::new("Native egui window - no WebView")
                            .small()
                            .color(MUTED),
                    );
                    ui.monospace(
                        self.port
                            .map(|p| format!("{HOST}:{p}"))
                            .unwrap_or_else(|| HOST.into()),
                    );
                });
            });
        egui::CentralPanel::default()
            .frame(egui::Frame::NONE.fill(BG).inner_margin(egui::Margin::same(14)))
            .show(ui, |ui| match self.view {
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
        Box::new(move |cc| {
            apply_theme(&cc.egui_ctx);
            Ok(Box::new(NativeApp::new(port, child)))
        }),
    )
}
