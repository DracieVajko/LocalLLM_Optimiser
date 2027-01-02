//! Native (pure Rust / egui) front-end for LLMOptimiser.
//!
//! The whole user interface lives here: sidebar, topbar, overview, runs,
//! sandbox, models, compare, ladder, image endpoint, artifacts, CLI reference,
//! MTP, schedule, system info and settings. There is **no** WebView and the
//! app never opens a browser for its own UI. It talks to the local Python API
//! over loopback HTTP only; the API server is the engine behind the window.
//!
//! Design tokens, icons and typography are mirrored 1:1 from the Web UI's
//! `workspace.html` stylesheet (same palette, radii, type scale and Lucide-style
//! stroke icons). Both interfaces read the same shared design tokens so the
//! native window and the optional browser UI stay visually identical.

use std::collections::{HashMap, HashSet};
use std::sync::mpsc::{self, Receiver, Sender};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant};

use eframe::egui::{self, Align, Align2, Color32, FontFamily, FontId, Layout, Pos2, Rect, Sense, Stroke, Vec2};
use serde_json::{json, Value};

use crate::api::{self, HOST};
use crate::engine::{self, SharedChild};
use crate::i18n::{self, tr, tr_any, Lang};
use crate::trf;
use crate::update::{self, InstallKind, Release};

mod cleanup;
mod connections;
mod look;
mod ratings;
mod results;
mod search;

use connections::Connections;
use look::{gap_size, round, scaled, Look};
use ratings::{Ratings, RatingsMsg};
use results::{Results, ResultsMsg};
use search::{profile_label, Search, SearchMsg};

/// Display family (Georgia / Palatino on Windows, system serif elsewhere).
fn serif_family() -> FontFamily {
    FontFamily::Name(Arc::from("display"))
}

fn display_text(text: impl Into<String>, size: f32) -> egui::RichText {
    egui::RichText::new(text.into()).font(FontId::new(size, serif_family()))
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Icon {
    Grid,
    Layers,
    Chart,
    Compare,
    Ladder,
    Image,
    Terminal,
    Cube,
    Calendar,
    Cpu,
    Settings,
    Search,
    Sun,
    Moon,
    Plus,
    ChevronLeft,
    Refresh,
    Check,
    Info,
    Alert,
    Bolt,
    Play,
    Sliders,
    Star,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum View {
    Overview,
    Results,
    Search,
    Models,
    Ratings,
    Compare,
    Prism,
    Ladder,
    Mtp,
    Schedule,
    Cli,
    System,
    Settings,
}

impl View {
    const ALL: [View; 13] = [
        View::Overview,
        View::Results,
        View::Search,
        View::Models,
        View::Ratings,
        View::Compare,
        View::Prism,
        View::Ladder,
        View::Mtp,
        View::Schedule,
        View::Cli,
        View::System,
        View::Settings,
    ];

    fn label(self) -> &'static str {
        match self {
            View::Overview => tr("Overview"),
            View::Search => tr("Best settings"),
            View::Results => tr("Results"),
            View::Models => tr("Models"),
            View::Ratings => tr("Model ratings"),
            View::Compare => tr("Compare"),
            View::Ladder => tr("Ladder"),
            View::Prism => tr("Image endpoint"),
            View::Cli => tr("CLI & scripts"),
            View::Mtp => tr("MTP models"),
            View::Schedule => tr("Schedule"),
            View::System => tr("System info"),
            View::Settings => tr("Settings"),
        }
    }

    fn icon(self) -> Icon {
        match self {
            View::Overview => Icon::Grid,
            View::Search => Icon::Sliders,
            View::Results => Icon::Chart,
            View::Models => Icon::Layers,
            View::Ratings => Icon::Star,
            View::Compare => Icon::Compare,
            View::Ladder => Icon::Ladder,
            View::Prism => Icon::Image,
            View::Cli => Icon::Terminal,
            View::Mtp => Icon::Cube,
            View::Schedule => Icon::Calendar,
            View::System => Icon::Cpu,
            View::Settings => Icon::Settings,
        }
    }

    fn section(self) -> &'static str {
        match self {
            View::Overview | View::Results | View::Search | View::Models | View::Ratings | View::Compare => tr("WORKSPACE"),
            _ => tr("TOOLS"),
        }
    }
}

#[derive(Clone, Copy)]
struct Palette {
    dark: bool,
    bg: Color32,
    card: Color32,
    card_alt: Color32,
    border: Color32,
    border_soft: Color32,
    text: Color32,
    muted: Color32,
    accent: Color32,
    accent_text: Color32,
    lime: Color32,
    lime_ink: Color32,
    sidebar: Color32,
    sidebar_text: Color32,
    sidebar_muted: Color32,
    sidebar_border: Color32,
    success: Color32,
    success_bg: Color32,
    error: Color32,
    error_bg: Color32,
    warn: Color32,
    warn_bg: Color32,
    input_bg: Color32,
}

impl Palette {
    /// Exact tokens from the Web UI `workspace.html` stylesheet.
    fn new(dark: bool) -> Self {
        if dark {
            Self {
                dark,
                bg: Color32::from_rgb(0x0b, 0x0e, 0x11),
                card: Color32::from_rgb(0x13, 0x17, 0x1c),
                card_alt: Color32::from_rgb(0x18, 0x1d, 0x23),
                border: Color32::from_rgb(0x25, 0x2c, 0x34),
                border_soft: Color32::from_rgb(0x1b, 0x20, 0x27),
                text: Color32::from_rgb(0xf2, 0xf1, 0xec),
                muted: Color32::from_rgb(0x8b, 0x91, 0x9c),
                accent: Color32::from_rgb(0xc8, 0xf1, 0x69),
                accent_text: Color32::from_rgb(0x10, 0x16, 0x0a),
                lime: Color32::from_rgb(0xc8, 0xf1, 0x69),
                lime_ink: Color32::from_rgb(0x10, 0x16, 0x0a),
                sidebar: Color32::from_rgb(0x0d, 0x10, 0x13),
                sidebar_text: Color32::from_rgb(0xaa, 0xb0, 0xbb),
                sidebar_muted: Color32::from_rgb(0x7c, 0x83, 0x8f),
                sidebar_border: Color32::from_rgb(0x1c, 0x21, 0x28),
                success: Color32::from_rgb(0x4a, 0xde, 0x80),
                success_bg: Color32::from_rgb(0x12, 0x26, 0x1d),
                error: Color32::from_rgb(0xfb, 0x71, 0x85),
                error_bg: Color32::from_rgb(0x2b, 0x14, 0x19),
                warn: Color32::from_rgb(0xfb, 0xbf, 0x24),
                warn_bg: Color32::from_rgb(0x2a, 0x21, 0x10),
                input_bg: Color32::from_rgb(0x0f, 0x13, 0x17),
            }
        } else {
            Self {
                dark,
                bg: Color32::from_rgb(0xf4, 0xf2, 0xec),
                card: Color32::from_rgb(0xff, 0xfe, 0xfa),
                card_alt: Color32::from_rgb(0xf8, 0xf6, 0xf0),
                border: Color32::from_rgb(0xe3, 0xdf, 0xd4),
                border_soft: Color32::from_rgb(0xef, 0xed, 0xe5),
                text: Color32::from_rgb(0x14, 0x16, 0x1a),
                muted: Color32::from_rgb(0x55, 0x5b, 0x66),
                accent: Color32::from_rgb(0x24, 0x52, 0xe0),
                accent_text: Color32::from_rgb(0xff, 0xff, 0xff),
                lime: Color32::from_rgb(0xc8, 0xf1, 0x69),
                lime_ink: Color32::from_rgb(0x10, 0x16, 0x0a),
                sidebar: Color32::from_rgb(0x11, 0x14, 0x18),
                sidebar_text: Color32::from_rgb(0xb7, 0xbc, 0xc6),
                sidebar_muted: Color32::from_rgb(0x7c, 0x83, 0x8f),
                sidebar_border: Color32::from_rgb(0x23, 0x27, 0x2d),
                success: Color32::from_rgb(0x0e, 0x7d, 0x57),
                success_bg: Color32::from_rgb(0xe7, 0xf6, 0xef),
                error: Color32::from_rgb(0xb3, 0x26, 0x1e),
                error_bg: Color32::from_rgb(0xfb, 0xe9, 0xe7),
                warn: Color32::from_rgb(0xa1, 0x5c, 0x07),
                warn_bg: Color32::from_rgb(0xfc, 0xf1, 0xdd),
                input_bg: Color32::from_rgb(0xff, 0xff, 0xff),
            }
        }
    }

}

fn install_fonts(ctx: &egui::Context) {
    use egui::epaint::text::{FontData, FontDefinitions};
    let mut fonts = FontDefinitions::default();
    let mut add_font = |name: &str, candidates: &[&str], families: &[FontFamily], front: bool| {
        for path in candidates {
            if let Ok(bytes) = std::fs::read(path) {
                fonts
                    .font_data
                    .insert(name.to_string(), Arc::new(FontData::from_owned(bytes)));
                for family in families {
                    let list = fonts.families.entry(family.clone()).or_default();
                    if front {
                        list.insert(0, name.to_string());
                    } else {
                        list.push(name.to_string());
                    }
                }
                return true;
            }
        }
        false
    };

    let win = std::env::var("WINDIR")
        .map(|dir| format!("{dir}\\Fonts"))
        .unwrap_or_else(|_| "C:\\Windows\\Fonts".to_string());
    let body_paths = [
        format!("{win}\\segoeui.ttf"),
        "/System/Library/Fonts/Supplemental/Arial.ttf".to_string(),
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf".to_string(),
    ];
    let serif_paths = [
        format!("{win}\\georgia.ttf"),
        format!("{win}\\pala.ttf"),
        "/System/Library/Fonts/Supplemental/Georgia.ttf".to_string(),
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf".to_string(),
    ];
    let mono_paths = [
        format!("{win}\\consola.ttf"),
        format!("{win}\\CascadiaMono.ttf"),
        "/System/Library/Fonts/SFNSMono.ttf".to_string(),
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf".to_string(),
    ];
    let body_refs: Vec<&str> = body_paths.iter().map(String::as_str).collect();
    let serif_refs: Vec<&str> = serif_paths.iter().map(String::as_str).collect();
    let mono_refs: Vec<&str> = mono_paths.iter().map(String::as_str).collect();
    add_font("body", &body_refs, &[FontFamily::Proportional], true);
    add_font("mono", &mono_refs, &[FontFamily::Monospace], true);
    let display_family = serif_family();
    let mut families = vec![display_family];
    if !add_font("display", &serif_refs, &families, true) {
        if let Some(prop) = fonts.families.get(&FontFamily::Proportional).cloned() {
            fonts.families.entry(FontFamily::Name(Arc::from("display"))).or_default().extend(prop);
        }
    }
    // Keep the default proportional stack as a glyph fallback after the
    // Windows/macOS/Linux system font at the front of each family.
    if let Some(fallback) = FontDefinitions::default().families.get(&FontFamily::Proportional).cloned() {
        let body_list = fonts.families.entry(FontFamily::Proportional).or_default();
        for name in fallback {
            if !body_list.contains(&name) {
                body_list.push(name);
            }
        }
    }
    let _ = &mut families;
    ctx.set_fonts(fonts);
}

fn apply_theme(ctx: &egui::Context, pal: &Palette) {
    ctx.all_styles_mut(|style| {
        let mut visuals = if pal.dark {
            egui::Visuals::dark()
        } else {
            egui::Visuals::light()
        };
        visuals.dark_mode = pal.dark;
        visuals.panel_fill = pal.bg;
        visuals.window_fill = pal.card;
        visuals.extreme_bg_color = pal.input_bg;
        visuals.faint_bg_color = pal.bg;
        visuals.override_text_color = Some(pal.text);
        visuals.hyperlink_color = pal.accent;
        visuals.selection.bg_fill = pal.accent.linear_multiply(0.25);
        visuals.selection.stroke = Stroke::new(1.0, pal.accent);
        visuals.window_stroke = Stroke::new(1.0, pal.border);
        visuals.window_corner_radius = round(16);
        for widget in [
            &mut visuals.widgets.inactive,
            &mut visuals.widgets.hovered,
            &mut visuals.widgets.active,
            &mut visuals.widgets.open,
        ] {
            widget.corner_radius = round(9);
            widget.fg_stroke = Stroke::new(1.5, pal.text);
        }
        visuals.widgets.noninteractive.bg_stroke = Stroke::new(1.0, pal.border);
        visuals.widgets.noninteractive.fg_stroke = Stroke::new(1.5, pal.text);
        visuals.widgets.inactive.bg_fill = pal.card;
        visuals.widgets.inactive.weak_bg_fill = pal.card;
        visuals.widgets.inactive.bg_stroke = Stroke::new(1.0, pal.border);
        visuals.widgets.hovered.bg_fill = pal.card_alt;
        visuals.widgets.hovered.weak_bg_fill = pal.card_alt;
        visuals.widgets.hovered.bg_stroke = Stroke::new(1.0, pal.accent);
        visuals.widgets.hovered.fg_stroke = Stroke::new(1.5, pal.accent);
        visuals.widgets.active.bg_fill = pal.accent.linear_multiply(if pal.dark { 0.30 } else { 0.12 });
        visuals.widgets.active.bg_stroke = Stroke::new(1.0, pal.accent);
        visuals.widgets.active.fg_stroke = Stroke::new(1.5, pal.text);
        style.visuals = visuals;
        style.spacing.item_spacing = egui::vec2(scaled(10.0), scaled(7.0));
        style.spacing.button_padding = egui::vec2(scaled(13.0), scaled(7.0));
        style.spacing.interact_size.y = scaled(34.0).max(26.0);
        use egui::{FontFamily, FontId as EFontId, TextStyle};
        style.text_styles = [
            (TextStyle::Heading, EFontId::new(28.0, serif_family())),
            (TextStyle::Body, EFontId::new(14.0, FontFamily::Proportional)),
            (TextStyle::Button, EFontId::new(13.5, FontFamily::Proportional)),
            (TextStyle::Small, EFontId::new(12.0, FontFamily::Proportional)),
            (TextStyle::Monospace, EFontId::new(12.5, FontFamily::Monospace)),
        ]
        .into();
    });
}

fn jstr<'a>(value: &'a Value, key: &str) -> &'a str {
    value.get(key).and_then(Value::as_str).unwrap_or("")
}

fn jf(value: &Value, key: &str) -> Option<f64> {
    value.get(key).and_then(|v| {
        v.as_f64()
            .or_else(|| v.as_i64().map(|n| n as f64))
            .or_else(|| v.as_u64().map(|n| n as f64))
    })
}

fn ji(value: &Value, key: &str) -> Option<i64> {
    value.get(key).and_then(|v| {
        v.as_i64()
            .or_else(|| v.as_u64().map(|n| n as i64))
            .or_else(|| v.as_f64().map(|n| n as i64))
    })
}

fn jbool(value: &Value, key: &str) -> bool {
    value.get(key).and_then(Value::as_bool).unwrap_or(false)
}

fn arr<'a>(value: &'a Value, key: &str) -> &'a [Value] {
    value
        .get(key)
        .and_then(Value::as_array)
        .map(Vec::as_slice)
        .unwrap_or(&[])
}

fn truncate(value: &str, max: usize) -> String {
    if value.chars().count() <= max {
        return value.to_string();
    }
    let short: String = value.chars().take(max.saturating_sub(1)).collect();
    format!("{short}…")
}

fn fmt_num(value: Option<f64>, decimals: usize) -> String {
    match value {
        Some(v) if v.is_finite() => format!("{v:.decimals$}"),
        _ => "—".into(),
    }
}

fn fmt_bytes(value: Option<f64>) -> String {
    match value {
        Some(v) if v > 0.0 => {
            if v >= 1e9 {
                format!("{:.2} GB", v / 1e9)
            } else if v >= 1e6 {
                format!("{:.1} MB", v / 1e6)
            } else {
                format!("{:.0} KB", v / 1e3)
            }
        }
        _ => "—".into(),
    }
}

fn path_of(value: &Value, keys: &[&str]) -> String {
    let mut current = value;
    for key in keys {
        match current.get(*key) {
            Some(next) => current = next,
            None => return String::new(),
        }
    }
    match current {
        Value::String(text) => text.clone(),
        Value::Number(number) => number.to_string(),
        Value::Bool(flag) => flag.to_string(),
        _ => String::new(),
    }
}

/// The model's own name from "owner/Model-GGUF".
fn without_owner(name: &str) -> &str {
    let name = name.rsplit('/').next().unwrap_or(name);
    name.strip_suffix("-GGUF").unwrap_or(name)
}

/// Column width that spreads a table over its panel. `first` is the room the first
/// column needs; the others share the rest.
fn column_width(ui: &egui::Ui, columns: usize, first: f32, gap: f32) -> f32 {
    let room = ui.available_width();
    let others = columns.saturating_sub(1).max(1) as f32;
    // The first column gets this width too, so no more than an equal share.
    ((room - first) / others - gap).min(room / columns.max(1) as f32 - gap).max(40.0)
}

fn model_short(id: &str) -> String {
    let id = id.rsplit('/').next().unwrap_or(id);
    // Some programs name a model by the hash of its download.
    let (hash, rest) = id.split_once('@').unwrap_or((id, ""));
    if hash.len() == 40 && hash.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        return trf!("Model {} {}", &hash[..8], rest).trim_end().to_string();
    }
    truncate(id, 26)
}

#[derive(Default, Clone, PartialEq)]
struct SettingsForm {
    lm_studio_url: String,
    prism_url: String,
    ollama_url: String,
    llamacpp_url: String,
    unsloth_url: String,
    unsloth_api_key: String,
    provider_override: String,
    web_port: String,
    default_profile: String,
    default_quality_threshold: String,
    default_benchmark_repetitions: String,
    default_validation_repetitions: String,
    auto_unload_after_tests: bool,
    ram_watchdog_enabled: bool,
    ram_watchdog_threshold_pct: String,
    min_speed_tok_s: String,
    sandbox_max_output_tokens: String,
    vision_model: String,
    timeout_seconds: String,
    gpu_vram_gb: String,
    system_ram_gb: String,
    gpu_name: String,
}

impl SettingsForm {
    fn from_value(value: &Value) -> Self {
        let s = |key: &str| jstr(value, key).to_string();
        let num = |key: &str| {
            value
                .get(key)
                .map(|v| match v {
                    Value::String(s) => s.clone(),
                    Value::Number(n) => n.to_string(),
                    Value::Bool(b) => b.to_string(),
                    Value::Null => String::new(),
                    other => other.to_string(),
                })
                .unwrap_or_default()
        };
        Self {
            lm_studio_url: s("lm_studio_url"),
            prism_url: s("prism_url"),
            ollama_url: s("ollama_url"),
            llamacpp_url: s("llamacpp_url"),
            unsloth_url: s("unsloth_url"),
            unsloth_api_key: String::new(),
            provider_override: s("provider_override"),
            web_port: num("web_port"),
            default_profile: {
                let profile = s("default_profile");
                if profile.is_empty() {
                    "balanced".into()
                } else {
                    profile
                }
            },
            default_quality_threshold: num("default_quality_threshold"),
            default_benchmark_repetitions: num("default_benchmark_repetitions"),
            default_validation_repetitions: num("default_validation_repetitions"),
            auto_unload_after_tests: value
                .get("auto_unload_after_tests")
                .and_then(Value::as_bool)
                .unwrap_or(true),
            ram_watchdog_enabled: value
                .get("ram_watchdog_enabled")
                .and_then(Value::as_bool)
                .unwrap_or(true),
            ram_watchdog_threshold_pct: num("ram_watchdog_threshold_pct"),
            min_speed_tok_s: num("min_speed_tok_s"),
            sandbox_max_output_tokens: num("sandbox_max_output_tokens"),
            vision_model: s("vision_model"),
            timeout_seconds: num("timeout_seconds"),
            gpu_vram_gb: num("gpu_vram_gb"),
            system_ram_gb: num("system_ram_gb"),
            gpu_name: s("gpu_name"),
        }
    }

    fn probe_target(&self, status: &Value) -> &'static str {
        let raw = self.provider_override.trim().to_ascii_lowercase();
        if raw.is_empty() {
            let provider = jstr(status.get("lm_studio").unwrap_or(&Value::Null), "provider")
                .to_ascii_lowercase();
            return match provider.as_str() {
                "ollama" => "ollama",
                "llama-cpp" | "llamacpp" => "llamacpp",
                "unsloth" | "unsloth-managed" => "unsloth",
                _ => "lmstudio",
            };
        }
        match raw.as_str() {
            "ollama" => "ollama",
            "llama-cpp" | "llamacpp" => "llamacpp",
            "unsloth" | "unsloth-managed" => "unsloth",
            _ => "lmstudio",
        }
    }
}

fn provider_label(provider: &str) -> &'static str {
    match provider {
        "ollama" => "Ollama",
        "llamacpp" => "llama.cpp",
        "unsloth" => "Unsloth",
        _ => "LM Studio",
    }
}

#[derive(Clone)]
struct RunRow {
    id: String,
    name: String,
    task: String,
    model_id: String,
    model_label: String,
    sandbox: bool,
    status: String,
    score: Option<f64>,
    decode_tps: Option<f64>,
    latency_s: Option<f64>,
    context: Option<i64>,
    created_at: String,
    raw: Value,
}

/// What the window knows about its engine.
enum EngineState {
    Starting(Instant),
    Ready,
    Failed(String),
}

enum UpdateState {
    Idle,
    Checking,
    Current,
    Available(Box<Release>),
    Installing,
    Installed,
    Failed(String),
}

pub struct NativeApp {
    tx: Sender<WorkerMsg>,
    rx: Receiver<WorkerMsg>,
    port: Option<u16>,
    child: SharedChild,
    engine: EngineState,
    exe: Option<std::path::PathBuf>,
    view: View,
    last_view: View,
    view_started: Instant,
    /// None follows the system.
    theme: Option<bool>,
    dark: bool,
    ui_scale: f32,
    look: Look,
    lang: Option<Lang>,
    reduced_motion: Option<bool>,
    guide: Option<bool>,
    saved_prefs: Prefs,
    search_run: Search,
    version: String,
    refreshing: bool,
    /// Answers of the current refresh that are still missing, and its problems.
    refresh_waiting: usize,
    refresh_errors: Vec<String>,
    /// Parts that arrived at least once since the program started.
    known: HashSet<&'static str>,
    probe_pending: Option<String>,
    probe_started: Option<Instant>,
    probe_refreshing: bool,
    settings_saving: bool,
    prism_running: Option<String>,
    toast: Option<(String, Instant, bool)>,
    errors: Vec<String>,
    info: String,
    models: Vec<Value>,
    runs: Vec<Value>,
    sandbox_runs: Vec<Value>,
    status: Value,
    stats: Value,
    loaded: Value,
    settings: Value,
    form: SettingsForm,
    /// The values as saved in the engine. A difference means unsaved edits.
    saved_form: SettingsForm,
    settings_error: String,
    prism: Value,
    prism_outputs: Vec<Value>,
    prism_results: HashMap<String, Value>,
    prism_last: String,
    mtp_models: Vec<Value>,
    schedule_jobs: Vec<Value>,
    schedule_quiet: Value,
    ladder: Vec<Value>,
    tasks: Vec<Value>,
    model_names: Value,
    update: UpdateState,
    restart_wanted: bool,
    components: Value,
    components_busy: bool,
    temp_files: Value,
    temp_files_busy: bool,
    component_paths: std::collections::HashMap<String, String>,
    search: String,
    model_filter: String,
    status_filter: String,
    range_filter: String,
    task_filter: String,
    results: Results,
    settings_tab: usize,
    model_detail: Option<String>,
    model_detail_data: Option<Value>,
    ratings: Ratings,
    cleanup: cleanup::Cleanup,
    model_search: String,
    show_gone: bool,
    new_run_open: bool,
    new_run_model: String,
    new_run_task: String,
    new_run_reasoning: String,
    new_run_cad: String,
    new_run_retakes: String,
    connections: Connections,
    /// Set when an update waits for the person to agree to stop a test.
    update_waits: Option<Release>,
    auto_update: Option<bool>,
    new_run_message: String,
}

/// Everything a refresh asks for. The parts arrive on their own: a slow answer
/// (a model program that is busy or closed) must never hide the others.
const PARTS: [(&str, &str); 16] = [
    ("version", "/api/version"),
    ("sandbox", "/api/sandbox/runs?limit=500"),
    ("runs", "/api/runs?limit=500"),
    ("names", "/api/model-names"),
    ("tasks", "/api/lab/sandbox-tasks"),
    ("settings", "/api/settings"),
    ("models", "/api/models"),
    ("status", "/api/status"),
    ("stats", "/api/stats"),
    ("loaded", "/api/lab/loaded-models"),
    ("outputs", "/api/prism/outputs"),
    ("schedule", "/api/schedule/jobs"),
    ("quiet", "/api/schedule/quiet"),
    ("ladder", "/api/lab/ladder"),
    ("prism", "/api/prism/tests"),
    ("mtp", "/api/lab/mtp-models"),
];

enum WorkerMsg {
    Search(SearchMsg),
    Results(ResultsMsg),
    Ratings(RatingsMsg),
    Cleanup(cleanup::CleanupMsg),
    Connections(Result<Value, String>),
    Engine(Result<u16, String>),
    SettingsSaved {
        sent: Box<SettingsForm>,
        result: Result<Value, String>,
    },
    UpdateChecked(Result<Release, String>),
    UpdateInstalled(Result<(), String>),
    Part(&'static str, Result<Value, String>),
    ProbeDone {
        target: String,
        status: Value,
        models: Value,
        loaded: Value,
        error: Option<String>,
        toast: String,
    },
    PrismDone {
        test_id: String,
        result: Result<Value, String>,
        outputs: Value,
    },
    ModelDetail {
        id: String,
        data: Value,
    },
    TempFiles(Result<Value, String>),
    Components {
        result: Result<Value, String>,
        toast: Option<String>,
        finished: bool,
    },
}

/// One request to the component routes; a refusal becomes its explanation.
fn component_request(agent: &ureq::Agent, port: u16, method: &str, path: &str, body: Option<&Value>) -> Result<Value, String> {
    let value = api::send_json(agent, port, method, &format!("/api/components{path}"), body)?;
    match value.get("detail") {
        Some(detail) => Err(detail.as_str().unwrap_or(tr("The request was refused")).to_string()),
        None => Ok(value),
    }
}

fn get_or_err(agent: &ureq::Agent, port: u16, path: &str, errors: &mut Vec<String>) -> Value {
    match api::get_json(agent, port, path) {
        Ok(value) => value,
        Err(error) => {
            if errors.len() < 6 {
                errors.push(format!("{path}: {error}"));
            }
            Value::Null
        }
    }
}

fn ui_prefs_path() -> std::path::PathBuf {
    if cfg!(test) {
        // A test must never read or change what the user chose.
        return std::env::temp_dir().join(format!("llmoptimiser-test-{}-{:?}.json", std::process::id(), thread::current().id()));
    }
    engine::data_home().join("ui_state.json")
}

/// What the user chose for the window; None = like the system (or automatic).
#[derive(Clone, Debug, PartialEq)]
struct Prefs {
    scale: f32,
    dark: Option<bool>,
    lang: Option<Lang>,
    reduced_motion: Option<bool>,
    guide: Option<bool>,
    updates: Option<bool>,
    look: Look,
}

impl Prefs {
    fn parse(raw: &str) -> Self {
        let value: Value = serde_json::from_str(raw).unwrap_or(Value::Null);
        let choice = |key: &str| value.get(key).and_then(Value::as_bool);
        let scale = jf(&value, "scale").map(|v| v as f32).filter(|v| (0.6..=2.5).contains(v)).unwrap_or(1.0);
        Self {
            scale,
            dark: choice("dark"),
            lang: Lang::from_code(jstr(&value, "language")),
            reduced_motion: choice("reduced_motion"),
            guide: choice("guide"),
            updates: choice("updates"),
            look: Look::parse(value.get("look").unwrap_or(&Value::Null)),
        }
    }

    fn to_json(&self) -> Value {
        json!({
            "scale": self.scale, "dark": self.dark, "language": self.lang.map(Lang::code),
            "reduced_motion": self.reduced_motion, "guide": self.guide, "updates": self.updates, "look": self.look.to_json(),
        })
    }
}

/// At most one automatic question to GitHub a day.
fn update_check_due() -> bool {
    let file = ui_prefs_path().with_file_name("last-update-check");
    let recent = std::fs::metadata(&file)
        .and_then(|data| data.modified())
        .is_ok_and(|at| at.elapsed().is_ok_and(|age| age < Duration::from_secs(86_400)));
    !cfg!(test) && !recent && std::fs::write(file, "").is_ok()
}

fn update_possible() -> bool {
    static KIND: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
    *KIND.get_or_init(|| update::install_root().is_some_and(|root| update::install_kind(&root) != InstallKind::Other))
}

/// True when the system asks programs for less motion.
fn system_reduces_motion() -> bool {
    static REDUCED: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
    *REDUCED.get_or_init(read_reduced_motion)
}

#[cfg(windows)]
fn read_reduced_motion() -> bool {
    #[link(name = "user32")]
    extern "system" {
        fn SystemParametersInfoW(action: u32, param: u32, value: *mut i32, flags: u32) -> i32;
    }
    const GET_CLIENT_AREA_ANIMATION: u32 = 0x1042;
    let mut animated = 1_i32;
    // SAFETY: this action writes one BOOL to `value`, which outlives the call.
    let ok = unsafe { SystemParametersInfoW(GET_CLIENT_AREA_ANIMATION, 0, &mut animated, 0) };
    ok != 0 && animated == 0
}

#[cfg(not(windows))]
fn read_reduced_motion() -> bool {
    let (tool, args, answer): (&str, &[&str], &str) = if cfg!(target_os = "macos") {
        ("/usr/bin/defaults", &["read", "com.apple.universalaccess", "reduceMotion"], "1")
    } else {
        ("/usr/bin/gsettings", &["get", "org.gnome.desktop.interface", "enable-animations"], "false")
    };
    std::process::Command::new(tool)
        .args(args)
        .output()
        .is_ok_and(|out| String::from_utf8_lossy(&out.stdout).trim() == answer)
}

const REDUCED_MOTION: &str = "reduced-motion";

fn motion_reduced(ctx: &egui::Context) -> bool {
    ctx.data(|d| d.get_temp(egui::Id::unique(REDUCED_MOTION)).unwrap_or(false))
}

/// A short transition, or none when less motion is wanted.
fn animate(ctx: &egui::Context, id: egui::Id, on: bool, seconds: f32) -> f32 {
    ctx.animate_bool_with_time(id, on, if motion_reduced(ctx) { 0.0 } else { seconds })
}

/// The time `days` ago as an ISO text, comparable with the times of the runs.
fn iso_day(days: i64) -> String {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |time| time.as_secs() as i64);
    iso_time(now - days * 86_400)
}

fn iso_time(seconds: i64) -> String {
    // Civil date from a day count (Howard Hinnant's algorithm).
    let (days, rest) = (seconds.div_euclid(86_400) + 719_468, seconds.rem_euclid(86_400));
    let era = days.div_euclid(146_097);
    let doe = days.rem_euclid(146_097);
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = yoe + era * 400 + i64::from(month <= 2);
    format!("{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}", rest / 3_600, rest / 60 % 60, rest % 60)
}

/// Server errors as one readable sentence (FastAPI returns a list for 422).
fn refusal(value: &Value) -> Option<String> {
    let detail = value.get("detail")?;
    if let Some(text) = detail.as_str() {
        return Some(text.to_string());
    }
    let parts: Vec<String> = detail
        .as_array()?
        .iter()
        .map(|item| {
            let name = item.get("loc").and_then(Value::as_array).and_then(|loc| loc.last()).and_then(Value::as_str);
            format!("{}: {}", name.unwrap_or("value").replace('_', " "), jstr(item, "msg"))
        })
        .collect();
    Some(parts.join("; "))
}

impl NativeApp {
    pub fn new() -> Self {
        let (tx, rx) = mpsc::channel();
        let prefs = Prefs::parse(&std::fs::read_to_string(ui_prefs_path()).unwrap_or_default());
        let auto_update = prefs.updates;
        Self {
            tx,
            rx,
            port: None,
            child: SharedChild::default(),
            engine: EngineState::Starting(Instant::now()),
            exe: std::env::current_exe().ok(),
            view: View::Overview,
            last_view: View::Overview,
            view_started: Instant::now(),
            theme: prefs.dark,
            dark: prefs.dark.unwrap_or(false),
            ui_scale: prefs.scale,
            look: prefs.look,
            lang: prefs.lang,
            reduced_motion: prefs.reduced_motion,
            guide: prefs.guide,
            saved_prefs: prefs,
            search_run: Search::default(),
            version: String::new(),
            refreshing: false,
            refresh_waiting: 0,
            refresh_errors: Vec::new(),
            known: HashSet::new(),
            probe_pending: None,
            probe_started: None,
            probe_refreshing: false,
            settings_saving: false,
            prism_running: None,
            toast: None,
            errors: Vec::new(),
            info: String::new(),
            models: Vec::new(),
            runs: Vec::new(),
            sandbox_runs: Vec::new(),
            status: Value::Null,
            stats: Value::Null,
            loaded: Value::Null,
            settings: Value::Null,
            form: SettingsForm::default(),
            saved_form: SettingsForm::default(),
            settings_error: String::new(),
            prism: Value::Null,
            prism_outputs: Vec::new(),
            prism_results: HashMap::new(),
            prism_last: String::new(),
            mtp_models: Vec::new(),
            schedule_jobs: Vec::new(),
            schedule_quiet: Value::Null,
            ladder: Vec::new(),
            tasks: Vec::new(),
            model_names: Value::Null,
            update: UpdateState::Idle,
            restart_wanted: false,
            components: Value::Null,
            components_busy: false,
            temp_files: Value::Null,
            temp_files_busy: false,
            component_paths: std::collections::HashMap::new(),
            search: String::new(),
            model_filter: "all".into(),
            status_filter: "all".into(),
            range_filter: "all".into(),
            task_filter: "all".into(),
            results: Results::default(),
            settings_tab: 0,
            model_detail: None,
            model_detail_data: None,
            ratings: Ratings::default(),
            cleanup: cleanup::Cleanup::default(),
            model_search: String::new(),
            show_gone: false,
            new_run_open: false,
            new_run_model: String::new(),
            new_run_task: String::new(),
            new_run_reasoning: "default".into(),
            new_run_cad: "build123d".into(),
            new_run_retakes: "improve".into(),
            connections: Connections::default(),
            update_waits: None,
            auto_update,
            new_run_message: String::new(),
        }
    }

    /// Start (or retry) the engine without blocking the window.
    fn start_engine(&mut self) {
        self.engine = EngineState::Starting(Instant::now());
        self.port = None;
        let tx = self.tx.clone();
        let child = self.child.clone();
        thread::spawn(move || {
            let _ = tx.send(WorkerMsg::Engine(engine::launch(&child)));
        });
    }

    fn engine_view(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        ui.add_space((ui.available_height() * 0.28).max(24.0));
        ui.vertical_centered(|ui| match &self.engine {
            EngineState::Failed(reason) => {
                let reason = reason.clone();
                let (rect, _) = ui.allocate_exact_size(Vec2::splat(36.0), Sense::hover());
                paint_icon(ui.painter(), rect, Icon::Alert, pal.error, 2.0);
                ui.add_space(8.0);
                ui.label(display_text(tr("The engine did not start"), 26.0).color(pal.text));
                ui.add_space(6.0);
                ui.label(egui::RichText::new(&reason).size(14.0).color(pal.text));
                ui.add_space(6.0);
                ui.label(egui::RichText::new(trf!("Details: {}", engine::log_path().display())).size(13.0).color(pal.muted));
                ui.add_space(14.0);
                if primary_button(ui, pal, None, tr("Try again")) {
                    self.start_engine();
                }
            }
            EngineState::Starting(since) => {
                let waited = since.elapsed();
                let (rect, _) = ui.allocate_exact_size(Vec2::splat(36.0), Sense::hover());
                paint_spinner(ui.painter(), rect.center(), 15.0, pal.accent, ui.input(|i| i.time) as f32);
                ui.add_space(8.0);
                ui.label(display_text(tr("Starting the engine…"), 26.0).color(pal.text));
                ui.add_space(6.0);
                let hint = if waited.as_secs() < 10 {
                    tr("This usually takes a few seconds.")
                } else {
                    tr("The first start takes longer while the system checks the new files.")
                };
                ui.label(egui::RichText::new(hint).size(14.0).color(pal.muted));
                ui.ctx().request_repaint_after(Duration::from_millis(33));
            }
            EngineState::Ready => {}
        });
    }

    fn save_ui_prefs(&mut self) {
        let prefs = Prefs {
            scale: self.ui_scale,
            dark: self.theme,
            lang: self.lang,
            reduced_motion: self.reduced_motion,
            guide: self.guide,
            updates: self.auto_update,
            look: self.look,
        };
        if prefs == self.saved_prefs {
            return;
        }
        if let Some(parent) = ui_prefs_path().parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        let _ = std::fs::write(ui_prefs_path(), prefs.to_json().to_string());
        self.saved_prefs = prefs;
    }

    #[cfg(test)]
    fn keep_prefs(&mut self) {
        self.saved_prefs = Prefs {
            scale: self.ui_scale,
            dark: self.theme,
            lang: self.lang,
            reduced_motion: self.reduced_motion,
            guide: self.guide,
            updates: self.auto_update,
            look: self.look,
        };
    }

    fn push_toast(&mut self, message: impl Into<String>) {
        self.toast = Some((message.into(), Instant::now(), false));
    }

    /// A message about a problem: marked as one and shown longer.
    fn push_error(&mut self, message: impl Into<String>) {
        self.toast = Some((message.into(), Instant::now(), true));
    }

    fn unsaved(&self) -> bool {
        self.form != self.saved_form
    }

    /// Take over one part of a refresh. A failed one keeps what was shown before.
    fn apply_part(&mut self, part: &'static str, answer: Result<Value, String>) {
        self.refresh_waiting = self.refresh_waiting.saturating_sub(1);
        match answer {
            Ok(value) => {
                self.known.insert(part);
                self.store_part(part, value);
            }
            Err(error) if self.refresh_errors.len() < 6 => self.refresh_errors.push(error),
            Err(_) => {}
        }
        if self.refresh_waiting == 0 {
            self.refreshing = false;
            self.errors = std::mem::take(&mut self.refresh_errors);
        }
    }

    fn store_part(&mut self, part: &str, value: Value) {
        let list = |key: &str| arr(&value, key).to_vec();
        match part {
            "version" => self.version = jstr(&value, "version").to_string(),
            "models" => self.models = list("models"),
            "names" => self.model_names = value,
            "runs" => self.runs = list("runs"),
            "sandbox" => self.sandbox_runs = list("runs"),
            "status" => self.status = value,
            "stats" => self.stats = value,
            "loaded" => self.loaded = value,
            "settings" if value.is_object() => {
                self.settings = value;
                let fresh = SettingsForm::from_value(&self.settings);
                // A refresh must never throw away what the user is typing.
                if !self.unsaved() {
                    self.form = fresh.clone();
                }
                self.saved_form = fresh;
            }
            "prism" => self.prism = value,
            "outputs" => self.prism_outputs = list("outputs"),
            "mtp" => self.mtp_models = list("models"),
            "schedule" => self.schedule_jobs = list("jobs"),
            "quiet" => self.schedule_quiet = value,
            "ladder" => self.ladder = list("models"),
            "tasks" => self.tasks = list("tasks"),
            _ => {}
        }
        match part {
            "sandbox" => self.results_refreshed(),
            "models" | "settings" | "runs" => self.search_refreshed(),
            _ => {}
        }
        if self.new_run_model.is_empty() {
            if let Some(first) = self.models.iter().find(|m| {
                let id = jstr(m, "id").to_ascii_lowercase();
                !id.contains("embed") && jstr(m, "type") != "embedding"
            }) {
                self.new_run_model = jstr(first, "id").to_string();
            }
        }
        if self.new_run_task.is_empty() {
            if let Some(first) = self.tasks.first() {
                self.new_run_task = jstr(first, "id").to_string();
            }
        }
    }

    /// True while a page would look empty only because its data is on the way.
    fn page_loading(&self) -> bool {
        let needed: &[&str] = match self.view {
            View::Overview | View::Results | View::Compare => &["sandbox", "runs"],
            View::Search | View::Models => &["models"],
            View::Prism => &["prism"],
            View::Ladder => &["ladder"],
            View::Mtp => &["mtp"],
            View::Schedule => &["schedule"],
            View::Settings => &["settings"],
            _ => &[],
        };
        self.refreshing && needed.iter().any(|part| !self.known.contains(part))
    }

    /// Refresh everything off the UI thread so the window keeps animating and
    /// stays responsive even while an endpoint probe is slow.
    fn refresh(&mut self) {
        let Some(port) = self.port else {
            return;
        };
        if self.refreshing {
            return;
        }
        self.refreshing = true;
        self.refresh_waiting = PARTS.len();
        self.info.clear();
        for (part, path) in PARTS {
            let tx = self.tx.clone();
            thread::spawn(move || {
                let answer = api::get_json(&api::agent(), port, path).map_err(|error| format!("{path}: {error}"));
                let _ = tx.send(WorkerMsg::Part(part, answer));
            });
        }
    }

    fn probe_provider(&self) -> &'static str {
        self.form.probe_target(&self.status)
    }

    fn refresh_probe_data(&mut self) {
        let Some(port) = self.port else { return };
        if self.probe_refreshing || self.probe_pending.is_some() {
            return;
        }
        self.probe_refreshing = true;
        self.probe_started = Some(Instant::now());
        let target = self.probe_provider().to_string();
        let toast_name = target.clone();
        let tx = self.tx.clone();
        thread::spawn(move || {
            let agent = api::agent();
            let mut errors = Vec::new();
            let status = get_or_err(&agent, port, "/api/status", &mut errors);
            let models = get_or_err(&agent, port, "/api/models", &mut errors);
            let loaded = get_or_err(&agent, port, "/api/lab/loaded-models", &mut errors);
            let error = if errors.is_empty() { None } else { Some(errors.join("; ")) };
            let toast = trf!("Refreshed {}", provider_label(&toast_name));
            let _ = tx.send(WorkerMsg::ProbeDone {
                target,
                status,
                models,
                loaded,
                error,
                toast,
            });
        });
    }

    /// Switch the probed endpoint optimistically and persist in the background.
    fn set_probe_target(&mut self, target: &str) {
        let Some(port) = self.port else { return };
        if self.probe_pending.as_deref() == Some(target) {
            return;
        }
        self.form.provider_override = target.to_string();
        self.saved_form.provider_override = target.to_string();
        self.probe_pending = Some(target.to_string());
        self.probe_started = Some(Instant::now());
        self.info = trf!("Switching probe target to {}…", provider_label(target));
        self.errors.clear();
        let payload = json!({ "provider_override": target });
        let target = target.to_string();
        let tx = self.tx.clone();
        thread::spawn(move || {
            let agent = api::agent();
            let mut errors = Vec::new();
            let error = api::send_json(&agent, port, "PUT", "/api/settings", Some(&payload))
                .err()
                .map(|e| trf!("The connection could not be changed: {}", e));
            let status = get_or_err(&agent, port, "/api/status", &mut errors);
            let models = get_or_err(&agent, port, "/api/models", &mut errors);
            let loaded = get_or_err(&agent, port, "/api/lab/loaded-models", &mut errors);
            let _ = tx.send(WorkerMsg::ProbeDone {
                target: target.clone(),
                status,
                models,
                loaded,
                error,
                toast: trf!("Probing only {}", provider_label(&target)),
            });
        });
    }

    /// The changed fields, or what is wrong with them. Only these are sent, so
    /// saving never overwrites a value changed elsewhere in the meantime.
    fn changed_settings(&self) -> Result<Value, String> {
        let (form, saved) = (&self.form, &self.saved_form);
        let mut changes = serde_json::Map::new();
        for (key, now, before) in [
            ("lm_studio_url", &form.lm_studio_url, &saved.lm_studio_url),
            ("prism_url", &form.prism_url, &saved.prism_url),
            ("ollama_url", &form.ollama_url, &saved.ollama_url),
            ("llamacpp_url", &form.llamacpp_url, &saved.llamacpp_url),
            ("unsloth_url", &form.unsloth_url, &saved.unsloth_url),
            ("unsloth_api_key", &form.unsloth_api_key, &saved.unsloth_api_key),
            ("provider_override", &form.provider_override, &saved.provider_override),
            ("default_profile", &form.default_profile, &saved.default_profile),
            ("vision_model", &form.vision_model, &saved.vision_model),
            ("gpu_name", &form.gpu_name, &saved.gpu_name),
        ] {
            if now != before {
                changes.insert(key.into(), Value::String(now.trim().to_string()));
            }
        }
        // (key, label, new text, saved text, whole number, may be empty)
        for (key, label, now, before, whole, optional) in [
            ("web_port", tr("Port"), &form.web_port, &saved.web_port, true, false),
            ("default_quality_threshold", tr("Quality threshold"), &form.default_quality_threshold, &saved.default_quality_threshold, false, false),
            ("default_benchmark_repetitions", tr("Benchmark repetitions"), &form.default_benchmark_repetitions, &saved.default_benchmark_repetitions, true, false),
            ("default_validation_repetitions", tr("Validation repetitions"), &form.default_validation_repetitions, &saved.default_validation_repetitions, true, false),
            ("ram_watchdog_threshold_pct", tr("Memory limit"), &form.ram_watchdog_threshold_pct, &saved.ram_watchdog_threshold_pct, false, false),
            ("min_speed_tok_s", tr("Minimum speed"), &form.min_speed_tok_s, &saved.min_speed_tok_s, false, false),
            ("sandbox_max_output_tokens", tr("Output limit"), &form.sandbox_max_output_tokens, &saved.sandbox_max_output_tokens, true, false),
            ("timeout_seconds", tr("Time limit"), &form.timeout_seconds, &saved.timeout_seconds, true, false),
            ("gpu_vram_gb", tr("Graphics memory"), &form.gpu_vram_gb, &saved.gpu_vram_gb, false, true),
            ("system_ram_gb", tr("System memory"), &form.system_ram_gb, &saved.system_ram_gb, false, true),
        ] {
            if now == before {
                continue;
            }
            let text = now.trim().replace(',', ".");
            let value = if text.is_empty() && optional {
                Value::Null
            } else if whole {
                json!(text.parse::<i64>().map_err(|_| trf!("{}: enter a whole number.", label))?)
            } else {
                let number = text.parse::<f64>().ok().filter(|n| n.is_finite());
                json!(number.ok_or_else(|| trf!("{}: enter a number.", label))?)
            };
            changes.insert(key.into(), value);
        }
        for (key, now, before) in [
            ("auto_unload_after_tests", form.auto_unload_after_tests, saved.auto_unload_after_tests),
            ("ram_watchdog_enabled", form.ram_watchdog_enabled, saved.ram_watchdog_enabled),
        ] {
            if now != before {
                changes.insert(key.into(), Value::Bool(now));
            }
        }
        Ok(Value::Object(changes))
    }

    fn save_settings(&mut self) {
        match self.changed_settings() {
            Ok(changes) => self.send_settings(changes, self.form.clone()),
            Err(problem) => self.settings_error = problem,
        }
    }

    /// `sent` is the form that counts as saved when the engine accepts it.
    fn send_settings(&mut self, changes: Value, sent: SettingsForm) {
        let Some(port) = self.port else { return };
        if self.settings_saving {
            return;
        }
        self.settings_error.clear();
        self.settings_saving = true;
        let sent = Box::new(sent);
        let tx = self.tx.clone();
        thread::spawn(move || {
            let result = api::send_json(&api::component_agent(), port, "PUT", "/api/settings", Some(&changes))
                .and_then(|value| refusal(&value).map_or(Ok(value), Err));
            let _ = tx.send(WorkerMsg::SettingsSaved { sent, result });
        });
    }

    fn settings_saved(&mut self, sent: SettingsForm, result: Result<Value, String>) {
        self.settings_saving = false;
        if let Err(problem) = result {
            self.settings_error = problem;
            return;
        }
        // Edits made while saving stay unsaved; the key is never kept here.
        self.saved_form = sent.clone();
        self.saved_form.unsloth_api_key.clear();
        if self.form.unsloth_api_key == sent.unsloth_api_key {
            self.form.unsloth_api_key.clear();
        }
        self.push_toast(tr("Settings saved"));
        self.refresh();
    }

    fn save_bar(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        let unsaved = self.unsaved();
        ui.horizontal(|ui| {
            let label = if self.settings_saving { tr("Saving…") } else { tr("Save settings") };
            if ui.add_enabled(unsaved && !self.settings_saving, egui::Button::new(label)).clicked() {
                self.save_settings();
            }
            if ui.add_enabled(unsaved && !self.settings_saving, egui::Button::new(tr("Discard changes"))).clicked() {
                self.form = self.saved_form.clone();
                self.settings_error.clear();
            }
            if !self.settings_error.is_empty() {
                ui.label(egui::RichText::new(&self.settings_error).size(13.0).color(pal.error));
            } else if unsaved {
                ui.label(egui::RichText::new(tr("You have unsaved changes.")).size(13.0).color(pal.muted));
            }
        });
        gap(ui);
    }

    fn measuring(&self) -> bool {
        self.results.running() > 0 || self.results.starting || self.search_run.active() || self.prism_running.is_some()
    }

    /// Install now, or ask first when that would stop a measurement.
    fn update_now(&mut self, release: Release) {
        if self.measuring() {
            self.update_waits = Some(release);
        } else {
            self.install_update(release);
        }
    }

    /// The button on every page: one click updates and starts again.
    fn update_button(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        match &self.update {
            UpdateState::Available(release) if update_possible() => {
                let release = (**release).clone();
                if primary_button(ui, pal, Some(Icon::Refresh), &trf!("Update to {}", release.version)) {
                    self.update_now(release);
                }
            }
            UpdateState::Installing => {
                ui.label(egui::RichText::new(tr("Updating…")).size(13.0).color(pal.muted));
                ui.spinner();
            }
            _ => {}
        }
    }

    fn update_question(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        let Some(release) = self.update_waits.clone() else { return };
        egui::Window::new(tr("Program update"))
            .collapsible(false)
            .resizable(false)
            .anchor(egui::Align2::CENTER_CENTER, [0.0, 0.0])
            .show(ui.ctx(), |ui| {
                ui.label(tr("A measurement is running. The update stops it."));
                ui.add_space(8.0);
                ui.horizontal(|ui| {
                    if primary_button(ui, pal, None, tr("Stop it and update")) {
                        self.update_waits = None;
                        self.install_update(release);
                    }
                    if ui.button(tr("Later")).clicked() {
                        self.update_waits = None;
                    }
                });
            });
    }

    fn check_update(&mut self) {
        self.update = UpdateState::Checking;
        let tx = self.tx.clone();
        thread::spawn(move || {
            let _ = tx.send(WorkerMsg::UpdateChecked(update::check()));
        });
    }

    fn install_update(&mut self, release: Release) {
        let Some(root) = update::install_root() else { return };
        self.update = UpdateState::Installing;
        let tx = self.tx.clone();
        let child = self.child.clone();
        thread::spawn(move || {
            let result = if update::install_kind(&root) == InstallKind::Git {
                std::env::current_exe()
                    .map_err(|error| error.to_string())
                    .and_then(|exe| update::update_checkout(&release, &root, &exe, || engine::stop(&child)))
            } else {
                update::install(&release, &root, || engine::stop(&child))
            };
            let _ = tx.send(WorkerMsg::UpdateInstalled(result));
        });
    }

    fn restart(&mut self, ctx: &egui::Context) {
        engine::stop(&self.child);
        let started = self.exe.as_ref().is_some_and(|exe| engine::quiet(exe).spawn().is_ok());
        if started {
            ctx.send_viewport_cmd(egui::ViewportCommand::Close);
        } else {
            self.push_toast(tr("Close the window and open LLMOptimiser again."));
        }
    }

    fn update_panel(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        panel(ui, pal, tr("Program update"), tr("Updates come from the project's page on GitHub"), |ui| {
            about_row(ui, pal, tr("Installed version"), env!("CARGO_PKG_VERSION"));
            ui.add_space(4.0);
            let kind = update::install_root().map_or(InstallKind::Other, |root| update::install_kind(&root));
            let text = |text: &str, color| egui::RichText::new(text.to_string()).size(13.0).color(color);
            match &self.update {
                UpdateState::Checking => {
                    ui.label(text(tr("Checking…"), pal.muted));
                }
                UpdateState::Installing => {
                    ui.label(text(tr("Downloading and installing. Keep the window open…"), pal.muted));
                }
                UpdateState::Installed => {
                    ui.label(text(tr("The update is installed."), pal.success));
                    if ui.button(tr("Restart now")).clicked() {
                        let ctx = ui.ctx().clone();
                        self.restart(&ctx);
                    }
                    return;
                }
                UpdateState::Current => {
                    ui.label(text(tr("You have the newest version."), pal.success));
                }
                UpdateState::Failed(reason) => {
                    ui.label(text(reason, pal.error));
                }
                UpdateState::Available(release) => {
                    let release = release.clone();
                    ui.label(text(&trf!("Version {} is available.", release.version), pal.text).strong());
                    if !release.notes.trim().is_empty() {
                        ui.label(text(&truncate(release.notes.trim(), 600), pal.muted));
                    }
                    ui.hyperlink_to(tr("What is new"), &release.page);
                    if kind == InstallKind::Other {
                        ui.label(text(tr("Download the new package from that page and unpack it over this folder."), pal.muted));
                    } else {
                        if ui.button(tr("Update and restart")).clicked() {
                            self.update_now(*release);
                        }
                    }
                }
                UpdateState::Idle => {}
            }
            let busy = matches!(self.update, UpdateState::Checking | UpdateState::Installing);
            if ui.add_enabled(!busy, egui::Button::new(tr("Check for updates"))).clicked() {
                self.check_update();
            }
            let mut automatic = self.auto_update != Some(false);
            if ui.checkbox(&mut automatic, tr("Look for a new version on GitHub once a day")).changed() {
                self.auto_update = Some(automatic);
            }
        });
    }

    fn handle_worker(&mut self, message: WorkerMsg) {
        match message {
            WorkerMsg::Part(part, answer) => self.apply_part(part, answer),
            WorkerMsg::Engine(Ok(port)) => {
                self.port = Some(port);
                self.engine = EngineState::Ready;
                self.refresh();
                // The new version works, so the previous one is not needed.
                thread::spawn(update::clean_old);
                if self.auto_update != Some(false) && update_check_due() {
                    self.check_update();
                }
            }
            WorkerMsg::Search(message) => self.search_message(message),
            WorkerMsg::Results(message) => self.results_message(message),
            WorkerMsg::Ratings(message) => self.ratings_message(message),
            WorkerMsg::Cleanup(message) => self.cleanup_message(message),
            WorkerMsg::Connections(answer) => self.connections_message(answer),
            WorkerMsg::Engine(Err(reason)) => self.engine = EngineState::Failed(reason),
            WorkerMsg::SettingsSaved { sent, result } => self.settings_saved(*sent, result),
            WorkerMsg::UpdateChecked(result) => {
                self.update = match result {
                    Ok(release) if update::is_newer(&release.version, env!("CARGO_PKG_VERSION")) => {
                        UpdateState::Available(Box::new(release))
                    }
                    Ok(_) => UpdateState::Current,
                    Err(reason) => UpdateState::Failed(reason),
                }
            }
            WorkerMsg::UpdateInstalled(result) => {
                self.update = match result {
                    Ok(()) => UpdateState::Installed,
                    Err(reason) => {
                        self.push_error(reason.clone());
                        UpdateState::Failed(reason)
                    }
                };
                self.restart_wanted = matches!(self.update, UpdateState::Installed);
                // The update stopped the engine; bring it back when it failed.
                let gone = self.child.lock().is_ok_and(|child| child.is_none());
                if matches!(self.update, UpdateState::Failed(_)) && gone {
                    self.start_engine();
                }
            }
            WorkerMsg::ProbeDone {
                target,
                status,
                models,
                loaded,
                error,
                toast,
            } => {
                self.probe_pending = None;
                self.probe_refreshing = false;
                if status.is_object() {
                    self.status = status;
                }
                if !models.is_null() {
                    self.models = arr(&models, "models").to_vec();
                }
                if !loaded.is_null() {
                    self.loaded = loaded;
                }
                if let Some(error) = error {
                    self.errors.push(error);
                    self.info.clear();
                } else {
                    self.errors.clear();
                    if !target.is_empty() {
                        self.info = trf!("Probing only {}.", provider_label(&target));
                    }
                    self.push_toast(toast);
                }
            }
            WorkerMsg::Components { result, toast, finished } => {
                if finished {
                    self.components_busy = false;
                }
                match result {
                    Ok(value) => {
                        let failed = value.pointer("/job/status").and_then(Value::as_str) == Some("failed");
                        self.components = value;
                        match toast {
                            Some(toast) if failed => self.push_error(toast),
                            Some(toast) => self.push_toast(toast),
                            None => {}
                        }
                    }
                    Err(error) => self.push_error(error),
                }
            }
            WorkerMsg::TempFiles(result) => {
                self.temp_files_busy = false;
                match result {
                    Ok(value) => {
                        if let Some(done) = value.get("done") {
                            let freed = fmt_bytes(done.get("freed_bytes").and_then(Value::as_f64));
                            self.push_toast(if ji(done, "left").unwrap_or(0) > 0 {
                                trf!("Freed {}. Some files are still in use and stayed.", freed)
                            } else {
                                trf!("Freed {}.", freed)
                            });
                        }
                        self.temp_files = value;
                    }
                    Err(error) => {
                        // Not null: a null value would ask again in every frame.
                        self.temp_files = serde_json::json!({});
                        self.push_error(error);
                    }
                }
            }
            WorkerMsg::ModelDetail { id, data } => {
                if self.model_detail.as_deref() == Some(id.as_str()) {
                    self.model_detail_data = Some(data);
                }
            }
            WorkerMsg::PrismDone {
                test_id,
                result,
                outputs,
            } => {
                self.prism_running = None;
                match result {
                    Ok(result) => {
                        let ok = result.get("ok").and_then(Value::as_bool).unwrap_or(false)
                            || result.get("success").and_then(Value::as_bool).unwrap_or(false);
                        self.prism_last = if ok {
                            let output = jstr(&result, "output");
                            if output.is_empty() {
                                serde_json::to_string_pretty(&result).unwrap_or_default()
                            } else {
                                output.to_string()
                            }
                        } else {
                            jstr(&result, "error").to_string()
                        };
                        self.prism_results.insert(test_id.clone(), result);
                        if !outputs.is_null() {
                            self.prism_outputs = arr(&outputs, "outputs").to_vec();
                        }
                        self.info = trf!("Image test {} finished.", test_id);
                        self.push_toast(trf!("Image test {} finished", test_id));
                    }
                    Err(error) => {
                        self.errors.push(trf!("Image test {} failed: {}", test_id, error));
                        self.info.clear();
                    }
                }
            }
        }
    }

    fn poll_worker(&mut self) {
        while let Ok(message) = self.rx.try_recv() {
            self.handle_worker(message);
        }
    }

    fn model_label(&self, id: &str) -> String {
        if let Some(model) = self.models.iter().find(|m| jstr(m, "id") == id) {
            let name = jstr(model, "name");
            if !name.is_empty() {
                // "owner/Model-GGUF" would be cut to the owner; two owners of one name keep it.
                let short = without_owner(name);
                let twins = self.models.iter().filter(|m| without_owner(jstr(m, "name")) == short).count();
                return if twins > 1 { name.to_string() } else { short.to_string() };
            }
        }
        // The model program is closed or no longer has it: the name from its last use.
        let known = jstr(&self.model_names, id);
        if known.is_empty() { model_short(id) } else { known.to_string() }
    }

    fn loaded_ids(&self) -> HashSet<String> {
        arr(&self.loaded, "models")
            .iter()
            .filter_map(|m| m.get("id").and_then(Value::as_str).map(str::to_string))
            .collect()
    }

    fn all_runs(&self) -> Vec<RunRow> {
        let mut rows = Vec::new();
        for run in &self.runs {
            let id = jstr(run, "id").to_string();
            let model_id = path_of(run, &["model", "id"]);
            let model_label = {
                let name = path_of(run, &["model", "name"]);
                if name.is_empty() {
                    self.model_label(&model_id)
                } else {
                    name
                }
            };
            let profile = jstr(run, "profile").to_string();
            let status = normalize_optimize_status(jstr(run, "status"));
            let created = {
                let started = jstr(run, "started_at");
                if started.is_empty() {
                    jstr(run, "created_at").to_string()
                } else {
                    started.to_string()
                }
            };
            let name = if profile.is_empty() { tr("Best settings").to_string() } else { format!("{} · {}", tr("Best settings"), tr_any(&profile)) };
            rows.push(RunRow {
                id,
                name,
                task: "optimize".into(),
                model_id,
                model_label,
                sandbox: false,
                status,
                score: jf(run, "best_quality").map(|v| v * 100.0),
                decode_tps: jf(run, "best_gen_tok_s"),
                latency_s: jf(run, "duration_seconds"),
                context: ji(run, "best_context_length"),
                created_at: created,
                raw: run.clone(),
            });
        }
        for run in &self.sandbox_runs {
            let model_id = jstr(run, "model").to_string();
            let task = jstr(run, "task").to_string();
            let status = normalize_sandbox_status(jstr(run, "status"), run);
            let score = jf(run, "final_score").map(|v| v * 100.0);
            let context = run
                .get("settings")
                .and_then(|s| ji(s, "context_length"));
            rows.push(RunRow {
                id: format!(
                    "{}:{}:{}",
                    jstr(run, "run_id"),
                    model_id,
                    jstr(run, "ts")
                ),
                name: self.test_label(&task),
                task: task.clone(),
                model_id: model_id.clone(),
                model_label: self.model_label(&model_id),
                sandbox: true,
                status,
                score,
                decode_tps: jf(run, "generation_tok_s"),
                latency_s: jf(run, "duration_s"),
                context,
                created_at: jstr(run, "ts").to_string(),
                raw: run.clone(),
            });
        }
        rows.sort_by(|a, b| b.created_at.cmp(&a.created_at));
        rows
    }

    fn filtered_rows(&self) -> Vec<RunRow> {
        let query = self.search.trim().to_ascii_lowercase();
        let oldest = match self.range_filter.as_str() {
            "24h" => Some(iso_day(1)),
            "7d" => Some(iso_day(7)),
            "30d" => Some(iso_day(30)),
            _ => None,
        };
        let rows: Vec<RunRow> = self
            .all_runs()
            .into_iter()
            .filter(|row| {
                if oldest.as_ref().is_some_and(|day| row.created_at < *day) {
                    return false;
                }
                if self.model_filter != "all" && row.model_id != self.model_filter {
                    return false;
                }
                if self.task_filter != "all" && row.task != self.task_filter {
                    return false;
                }
                if self.status_filter != "all" && row.status != self.status_filter {
                    return false;
                }
                if !query.is_empty() {
                    let hay = format!(
                        "{} {} {} {} {}",
                        row.name, row.model_id, row.model_label, row.task, row.status
                    )
                    .to_ascii_lowercase();
                    if !hay.contains(&query) {
                        return false;
                    }
                }
                true
            })
            .collect();
        rows
    }

    fn status_probe(&self) -> (String, bool, String) {
        let provider = self.probe_provider();
        let lm = self.status.get("lm_studio").unwrap_or(&Value::Null);
        let connected = lm.get("connected").and_then(Value::as_bool).unwrap_or(false);
        let url = jstr(lm, "url").to_string();
        (provider_label(provider).to_string(), connected, url)
    }

    fn prism_online(&self) -> bool {
        self.prism.get("reachable").and_then(Value::as_bool).unwrap_or(false)
    }

    // ------------------------------------------------------------------
    // Top-level layout
    // ------------------------------------------------------------------

    fn sidebar(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        ui.set_width(ui.available_width());
        ui.spacing_mut().item_spacing = Vec2::new(6.0, 2.0);
        ui.horizontal(|ui| {
            let (rect, _) = ui.allocate_exact_size(Vec2::new(38.0, 38.0), Sense::hover());
            ui.painter().rect_filled(rect, round(10), pal.lime);
            paint_bolt(ui.painter(), rect.shrink(8.0), pal.lime_ink);
            ui.add_space(4.0);
            ui.vertical(|ui| {
                ui.add_space(1.0);
                ui.label(display_text("LLMOptimiser", 19.0).strong().color(Color32::from_rgb(0xf4, 0xf4, 0xf0)));
                ui.label(
                    egui::RichText::new(tr("LOCAL MODEL WORKBENCH"))
                        .size(13.0)
                        .color(pal.sidebar_muted),
                );
            });
        });
        gap(ui);
        let runs_count = self.runs.len() + self.sandbox_runs.len();
        let mut section = "";
        let mut clicked: Option<View> = None;
        let nav_height = (ui.available_height() - 204.0).max(140.0);
        // In a low window the items move closer, so that none hides below the edge.
        let item_height = ((nav_height - 72.0) / 11.0 - 2.0).clamp(27.0, 34.0);
        egui::ScrollArea::vertical()
            .id_salt("sidebar-nav")
            .max_height(nav_height)
            .auto_shrink([false, false])
            .show(ui, |ui| {
                for view in View::ALL {
                    if view == View::Settings {
                        continue;
                    }
                    if view.section() != section {
                        section = view.section();
                        if section == tr("TOOLS") {
                            ui.add_space(10.0);
                        }
                        sidebar_heading(ui, pal, section, None);
                    }
                    let badge = if view == View::Results && runs_count > 0 {
                        Some(runs_count.to_string())
                    } else {
                        None
                    };
                    if sidebar_item(ui, pal, item_height, view.icon(), view.label(), self.view == view, badge.as_deref()) {
                        clicked = Some(view);
                    }
                }
            });
        if let Some(view) = clicked {
            self.view = view;
            self.model_detail = None;
            self.info.clear();
        }

        let provider = self.probe_provider();
        let (_, lm_online, _) = self.status_probe();
        let image_online = self.prism_online();
        let mut new_probe: Option<&'static str> = None;
        let mut open_settings = false;
        let (line, _) = ui.allocate_exact_size(Vec2::new(ui.available_width(), 9.0), Sense::hover());
        ui.painter().hline(line.x_range(), line.center().y, Stroke::new(1.0, mix_color(pal.sidebar, Color32::WHITE, 0.12)));
        let busy = self.probe_pending.is_some() || self.probe_refreshing;
        let since = busy.then(|| self.probe_started.map_or(0.0, |start| start.elapsed().as_secs_f32()));
        sidebar_heading(ui, pal, tr("PROBE ENDPOINT"), since);
        let pending = self.probe_pending.clone();
        ui.columns(2, |cols| {
            let items = [
                ("lmstudio", "LM Studio"),
                ("unsloth", "Unsloth"),
                ("ollama", "Ollama"),
                ("llamacpp", "llama.cpp"),
            ];
            for (index, (value, label)) in items.iter().enumerate() {
                let col = &mut cols[index % 2];
                let active = provider == *value;
                let is_pending = pending.as_deref() == Some(*value);
                if probe_chip(col, pal, value, label, active, is_pending) {
                    new_probe = Some(*value);
                }
                if index < 2 {
                    col.add_space(4.0);
                }
            }
        });
        ui.add_space(6.0);
        sidebar_status(ui, pal, lm_online, &format!("{} · {}", provider_label(provider), if lm_online { tr("online") } else { tr("offline") }));
        sidebar_status(ui, pal, image_online, &trf!("Image endpoint · {}", (if image_online { tr("online") } else { tr("offline") })));
        ui.add_space(4.0);
        if sidebar_item(ui, pal, 34.0, Icon::Settings, tr("Settings"), self.view == View::Settings, None) {
            open_settings = true;
        }
        if open_settings {
            self.view = View::Settings;
            self.model_detail = None;
        }
        if let Some(target) = new_probe {
            self.set_probe_target(target);
        }
    }

    fn topbar(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        ui.horizontal_centered(|ui| {
            // Everything in this bar is as tall as its buttons.
            ui.spacing_mut().interact_size.y = 40.0;
            if icon_button(ui, pal, Icon::ChevronLeft, tr("Back to overview")) {
                self.model_detail = None;
                if self.view != View::Overview {
                    self.view = View::Overview;
                }
            }
            ui.add_space(2.0);
            ui.label(egui::RichText::new(tr("Workspace")).size(13.5).color(pal.muted));
            ui.label(egui::RichText::new("/").size(13.5).color(pal.border));
            let crumb = match &self.model_detail {
                Some(id) => trf!("Models / {}", model_short(id)),
                None => self.view.label().to_string(),
            };
            ui.label(egui::RichText::new(crumb).strong().size(13.5).color(pal.text));
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                let new_run = primary_button(ui, pal, Some(Icon::Plus), tr("New run"));
                if new_run {
                    self.new_run_open = true;
                    self.new_run_message.clear();
                }
                let theme_icon = if self.dark { Icon::Sun } else { Icon::Moon };
                if icon_button(ui, pal, theme_icon, tr("Toggle light / dark theme")) {
                    self.theme = Some(!self.dark);
                }
                if icon_button(ui, pal, Icon::Refresh, tr("Refresh all data")) {
                    self.refresh();
                }
                self.update_button(ui, pal);
                let picker = egui::ComboBox::from_id_salt("ui-scale-quick")
                    .width(68.0)
                    .selected_text(egui::RichText::new(format!("{:.0}%", self.ui_scale * 100.0)).size(13.0))
                    .show_ui(ui, |ui| {
                        for preset in [0.9_f32, 1.0, 1.1, 1.25, 1.5, 1.75, 2.0] {
                            if ui
                                .selectable_label(
                                    (self.ui_scale - preset).abs() < 0.01,
                                    format!("{:.0}%", preset * 100.0),
                                )
                                .clicked()
                            {
                                self.ui_scale = preset;
                            }
                        }
                    }).response;
                picker.widget_info(|| egui::WidgetInfo::labeled(egui::Role::ComboBox, true, tr("Interface size")));
                ui.add_space(2.0);
                egui::Frame::NONE
                    .fill(pal.card)
                    .stroke(Stroke::new(1.0, pal.border))
                    .corner_radius(round(9))
                    .inner_margin(egui::Margin::symmetric(10, 0))
                    .show(ui, |ui| {
                        ui.spacing_mut().interact_size.y = 38.0;
                        ui.horizontal(|ui| {
                            let (rect, _) = ui.allocate_exact_size(Vec2::splat(16.0), Sense::hover());
                            paint_icon(ui.painter(), rect, Icon::Search, pal.muted, 1.75);
                            let response = ui.add(
                                egui::TextEdit::singleline(&mut self.search)
                                    .frame(egui::Frame::NONE)
                                    .align(egui::Align2::LEFT_CENTER)
                                    .hint_text(tr("Search runs…"))
                                    .desired_width((ui.available_width() - 40.0).clamp(80.0, 170.0)),
                            );
                            if response.lost_focus()
                                && ui.input(|i| i.key_pressed(egui::Key::Enter))
                            {
                                self.view = View::Results;
                                self.model_detail = None;
                            }
                        });
                    });
            });
        });
        if !self.info.is_empty() || !self.errors.is_empty() {
            ui.add_space(2.0);
            if !self.info.is_empty() {
                toast_line(ui, pal, Icon::Check, &self.info, pal.success);
            }
            for error in &self.errors {
                toast_line(ui, pal, Icon::Alert, error, pal.error);
            }
        }
    }

    // ------------------------------------------------------------------
    // Pages
    // ------------------------------------------------------------------

    fn page_header(&mut self, ui: &mut egui::Ui, pal: &Palette, subtitle: &str) {
        ui.label(display_text(self.view.label(), 28.0).strong().color(pal.text));
        ui.label(egui::RichText::new(subtitle).size(13.0).color(pal.muted));
        gap(ui);
    }

    fn overview(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        ui.horizontal(|ui| {
            ui.label(display_text(View::Overview.label(), 28.0).strong().color(pal.text));
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| self.range_picker(ui));
        });
        ui.add_space(6.0);
        if self.guide_visible() {
            self.guide_panel(ui, pal);
            gap(ui);
        }
        let running = self.results.live.iter().find(|job| matches!(jstr(job, "status"), "pending" | "running")).cloned();
        if let Some(job) = running {
            let test = trf!("{} is working on: {}", self.model_label(jstr(&job, "model")), self.test_label(jstr(&job, "task")));
            panel(ui, pal, &test, "", |ui| {
                ui.horizontal(|ui| {
                    ui.spinner();
                    if ui.button(tr("Watch it live")).clicked() {
                        self.results.selected = None;
                        self.view = View::Results;
                    }
                });
            });
            gap(ui);
        }
        // Only the time range counts here; the other filters belong to Results.
        let oldest = match self.range_filter.as_str() {
            "24h" => iso_day(1),
            "7d" => iso_day(7),
            "30d" => iso_day(30),
            _ => String::new(),
        };
        let rows: Vec<RunRow> = self.all_runs().into_iter().filter(|row| row.created_at >= oldest).collect();
        let scores = results::by_model(&rows, results::test_score, "");
        let speeds = results::by_model(&rows, |row| row.decode_tps.filter(|value| *value > 0.0), "tok/s");
        let passed = rows.iter().filter(|row| row.status == "success").count();
        let count = |value: usize| value.to_string();
        card_row(ui, "kpi", 4, |cols| {
            kpi_card(&mut cols[0], pal, tr("Runs"), &count(rows.len()), "", &trf!("{} passed", passed));
            kpi_card(&mut cols[1], pal, tr("Models tested"), &count(rows.iter().map(|row| &row.model_id).collect::<HashSet<_>>().len()), "", &trf!("{} on this computer", self.models.len()));
            let best = scores.first();
            kpi_card(&mut cols[2], pal, tr("Best score"), &fmt_num(best.map(|bar| bar.value), 0), "/100", best.map_or("", |bar| &bar.label));
            let fastest = speeds.first();
            kpi_card(&mut cols[3], pal, tr("Fastest model"), &fmt_num(fastest.map(|bar| bar.value), 1), "tok/s", fastest.map_or("", |bar| &bar.label));
        });
        gap(ui);
        let mut model = None;
        card_row(ui, "blocks", 2, |cols| {
            results::chart_card(&mut cols[0], pal, tr("Average test score"), tr("Out of 100. Click a model to see its runs."), |ui| {
                model = results::bar_chart(ui, pal, &scores, 100.0, "", 8);
            });
            results::chart_card(&mut cols[1], pal, tr("Writing speed"), tr("Average number of generated tokens per second."), |ui| {
                let max = speeds.first().map_or(1.0, |bar| bar.value);
                if let Some(id) = results::bar_chart(ui, pal, &speeds, max, "t/s", 8) {
                    model = Some(id);
                }
            });
        });
        if let Some(id) = model {
            self.clear_filters();
            self.model_filter = id;
            self.results.selected = None;
            self.view = View::Results;
        }
        gap(ui);
        card_row(ui, "blocks", 2, |cols| {
            panel(&mut cols[0], pal, tr("Score over time"), "", |ui| {
                let points: Vec<f64> = rows.iter().rev().filter_map(results::test_score).collect();
                line_chart(ui, pal, &points, 150.0);
            });
            panel(&mut cols[1], pal, tr("Latest runs"), "", |ui| {
                if rows.is_empty() {
                    empty_state(ui, pal, tr("No runs yet."));
                }
                for row in rows.iter().take(5) {
                    let (icon, color, state) = results::state_of(pal, &row.status);
                    ui.horizontal(|ui| {
                        let (rect, _) = ui.allocate_exact_size(Vec2::splat(14.0), Sense::hover());
                        paint_icon(ui.painter(), rect, icon, color, 2.0);
                        let text = egui::RichText::new(truncate(&row.name, 34)).size(13.5).color(pal.text);
                        if ui.add(egui::Button::new(text).frame(false)).on_hover_text(state).clicked() {
                            self.results.select(row.id.clone());
                            self.view = View::Results;
                        }
                        ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                            ui.add(egui::Label::new(egui::RichText::new(truncate(&row.model_label, 26)).size(13.0).color(pal.muted)).truncate());
                        });
                    });
                }
            });
        });
        gap(ui);
        self.system_snapshot(ui, pal);
    }

    fn system_snapshot(&self, ui: &mut egui::Ui, pal: &Palette) {
        let hw = self.status.get("hardware").unwrap_or(&Value::Null);
        let gpu = hw
            .get("gpus")
            .and_then(Value::as_array)
            .and_then(|g| g.first())
            .unwrap_or(&Value::Null);
        let loaded_ids = self.loaded_ids();
        let loaded_names: Vec<String> = loaded_ids.iter().map(|id| model_short(id)).collect();
        let cpu = jstr(hw, "cpu_name");
        let cores = trf!(
            "{} cores / {} threads",
            ji(hw, "cpu_cores_physical").unwrap_or(0),
            ji(hw, "cpu_cores_logical").unwrap_or(0)
        );
        let gpu_name = if jstr(gpu, "name").is_empty() { tr("unknown").to_string() } else { jstr(gpu, "name").to_string() };
        let gpu_extra = {
            let driver = jstr(gpu, "driver_version");
            if driver.is_empty() { tr("GPU reported by backend").to_string() } else { trf!("Driver {}", driver) }
        };
        let vram = fmt_num(jf(gpu, "vram_gb"), 2);
        let loaded_text = if loaded_names.is_empty() { tr("None").to_string() } else { loaded_names.join(", ") };
        let loaded_sub = trf!("{} of {} resident", loaded_ids.len(), self.models.len());
        let mem_total = jf(hw, "total_ram_gb");
        let mem_free = jf(hw, "mem_free_gb");
        let disk_total = jf(hw, "disk_total_gb");
        let disk_free = jf(hw, "disk_free_gb");
        let items = [
            ("CPU", cpu.to_string(), cores),
            ("GPU", gpu_name, gpu_extra),
            ("VRAM", if vram == "—" { "—".into() } else { format!("{vram} GB") }, tr("reported by GPU").into()),
            (tr("LOADED"), loaded_text, loaded_sub),
            (tr("MEMORY"), format!("{} GB", fmt_num(mem_total, 1)), trf!("{} GB free", fmt_num(mem_free, 1))),
            (tr("DISK"), format!("{} GB", fmt_num(disk_total, 0)), trf!("{} GB free", fmt_num(disk_free, 0))),
        ];
        card(ui, pal, |ui| {
                ui.columns(6, |cols| {
                    for (index, (label, value, sub)) in items.iter().enumerate() {
                        let ui = &mut cols[index];
                        ui.label(egui::RichText::new(*label).size(13.0).strong().color(pal.muted));
                        ui.add(egui::Label::new(egui::RichText::new(value).strong().size(13.0).color(pal.text)).truncate()).on_hover_text(value);
                        ui.label(egui::RichText::new(truncate(sub, 26)).size(13.0).color(pal.muted));
                    }
                });
            });
    }

    fn models_view(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        if let Some(model_id) = self.model_detail.clone() {
            self.model_detail(ui, pal, &model_id);
            return;
        }
        self.page_header(ui, pal, tr("Models installed locally, with their measured runs and best configuration."));
        let loaded = self.loaded_ids();
        let runs = self.all_runs();
        ui.horizontal_wrapped(|ui| {
            let search = ui.add(egui::TextEdit::singleline(&mut self.model_search).hint_text(tr("Search models…")).desired_width(220.0));
            search.widget_info(|| egui::WidgetInfo::labeled(egui::Role::TextInput, true, tr("Search models…")));
            let views = [("0", tr("List")), ("1", tr("1 in a row")), ("2", tr("2 in a row")), ("3", tr("3 in a row")), ("4", tr("4 in a row"))];
            let mut view = self.look.models.to_string();
            results::picker(ui, "models-view", tr("View"), &mut view, &views.map(|(id, name)| (id.to_string(), name.to_string())));
            self.look.models = view.parse().unwrap_or(2);
            ui.checkbox(&mut self.show_gone, tr("Show models that are gone"));
            if ui.button(tr("Delete results…")).clicked() {
                self.cleanup_choose("gone", "all");
            }
        });
        gap(ui);
        let mut model_list = self.models.clone();
        if self.show_gone {
            if self.cleanup_unknown() {
                self.ask_models_here();
            }
            model_list.extend(self.gone_models().into_iter().filter(|id| !self.models.iter().any(|model| jstr(model, "id") == id)).map(|id| json!({"id": id, "gone": true})));
        }
        if model_list.is_empty() {
            empty_state(ui, pal, tr("No models reported by the active backend."));
            return;
        }
        let wanted = self.model_search.trim().to_lowercase();
        model_list.retain(|model| wanted.is_empty() || jstr(model, "id").to_lowercase().contains(&wanted) || self.model_label(jstr(model, "id")).to_lowercase().contains(&wanted));
        if model_list.is_empty() {
            empty_state(ui, pal, tr("No model fits this search."));
            return;
        }
        // Tested models first: they have something to show.
        model_list.sort_by_key(|model| std::cmp::Reverse(runs.iter().filter(|run| run.model_id == jstr(model, "id")).count()));
        let mut open_model: Option<String> = None;
        let mut results_of: Option<String> = None;
        if self.look.models == 0 {
            self.model_list(ui, pal, &model_list, &runs, &mut open_model, &mut results_of);
        } else {
        // A narrow window has no room for many columns.
        let columns = usize::from(self.look.models).min((ui.available_width() / 230.0) as usize).max(1);
        egui::ScrollArea::vertical().id_salt("models_scroll").show(ui, |ui| {
            let mut index = 0;
            while index < model_list.len() {
                card_row(ui, ("models", columns), columns, |cols| {
                    for (col, column) in cols.iter_mut().enumerate() {
                        let Some(model) = model_list.get(index + col) else { continue };
                        let id = jstr(model, "id");
                        let label = self.model_label(id);
                        let model_runs: Vec<&RunRow> = runs.iter().filter(|r| r.model_id == id).collect();
                        let scores: Vec<f64> = model_runs.iter().filter_map(|r| r.score).collect();
                        let best = scores.iter().cloned().fold(None, |acc: Option<f64>, v| Some(acc.map_or(v, |a| a.max(v))));
                        let is_loaded = loaded.contains(id);
                        let clicked = panel(column, pal, &label, &truncate(id, 52), |ui| {
                            ui.horizontal_wrapped(|ui| {
                                if jbool(model, "gone") {
                                    badge(ui, pal, tr("not on this computer"), pal.warn, pal.warn_bg);
                                }
                                if is_loaded {
                                    badge(ui, pal, tr("LOADED"), pal.success, pal.success_bg);
                                }
                                let kind = if jstr(model, "type") == "embedding" || id.contains("embed") { tr("embedding") } else { tr("chat") };
                                badge(ui, pal, kind, pal.muted, pal.card_alt);
                                if jbool(model, "is_moe") {
                                    badge(ui, pal, "MoE", pal.accent, pal.card_alt);
                                }
                                if model.get("supports_vision").and_then(Value::as_bool).unwrap_or(false) {
                                    badge(ui, pal, tr("vision"), pal.success, pal.success_bg);
                                }
                            });
                            ui.add_space(2.0);
                            // Only what the program reported, not a row of question marks.
                            let mut facts = Vec::new();
                            facts.extend(ji(model, "parameter_count").map(|count| trf!("{} params", count)));
                            facts.extend(Some(jstr(model, "quantization").to_string()).filter(|quant| !quant.is_empty()));
                            facts.extend(ji(model, "context_limit").map(|limit| trf!("ctx {}", fmt_context(Some(limit)))));
                            if !facts.is_empty() {
                                ui.label(egui::RichText::new(facts.join(" · ")).size(13.0).color(pal.muted));
                            }
                            let mut measured = vec![format!("{}: {}", tr("Runs"), model_runs.len())];
                            measured.extend(best.map(|score| format!("{}: {}", tr("Best score"), fmt_num(Some(score), 1))));
                            measured.extend(jf(model, "size_bytes").map(|size| fmt_bytes(Some(size))));
                            ui.label(egui::RichText::new(measured.join(" · ")).size(13.0).color(pal.muted));
                            ui.horizontal_wrapped(|ui| {
                                if !model_runs.is_empty() && ui.button(tr("All results")).clicked() {
                                    results_of = Some(id.to_string());
                                }
                                ui.button(tr("Open model")).clicked()
                            }).inner
                        });
                        if clicked {
                            open_model = Some(id.to_string());
                        }
                    }
                });
                gap(ui);
                index += columns;
            }
        });
        }
        if let Some(id) = results_of {
            self.results_of(&id);
        }
        if let Some(id) = open_model {
            self.model_detail = Some(id.clone());
            self.model_detail_data = None;
            // The backend may be off; the window must not wait for it.
            if let Some(port) = self.port {
                let tx = self.tx.clone();
                thread::spawn(move || {
                    let path = format!("/api/models/{}", api::encode_segment(&id));
                    if let Ok(data) = api::get_json(&api::agent(), port, &path) {
                        let _ = tx.send(WorkerMsg::ModelDetail { id, data });
                    }
                });
            }
        }
    }

    /// Every result of one model, in Results, where tests can be searched and filtered.
    fn results_of(&mut self, model: &str) {
        self.clear_filters();
        self.model_filter = model.into();
        self.model_detail = None;
        self.results.selected = None;
        self.view = View::Results;
    }

    fn model_list(&self, ui: &mut egui::Ui, pal: &Palette, models: &[Value], runs: &[RunRow], open: &mut Option<String>, results_of: &mut Option<String>) {
        egui::ScrollArea::vertical().id_salt("models_list").show(ui, |ui| {
            egui::Grid::new("models-list").num_columns(6).min_col_width(column_width(ui, 6, 300.0, 12.0)).striped(true).spacing([12.0, 6.0]).show(ui, |ui| {
                table_header(ui, pal, &[tr("Model"), tr("Runs"), tr("Passed"), tr("Best score"), tr("Context"), ""]);
                for model in models {
                    let id = jstr(model, "id");
                    let own: Vec<&RunRow> = runs.iter().filter(|run| run.model_id == id).collect();
                    let best = own.iter().filter_map(|run| run.score).max_by(f64::total_cmp);
                    let name = egui::RichText::new(truncate(&self.model_label(id), 46)).strong().color(if jbool(model, "gone") { pal.warn } else { pal.text });
                    if ui.add(egui::Button::new(name).frame(false)).on_hover_text(id).clicked() {
                        *open = Some(id.to_string());
                    }
                    ui.label(own.len().to_string());
                    ui.label(own.iter().filter(|run| run.status == "success").count().to_string());
                    ui.label(fmt_num(best, 0));
                    ui.label(fmt_context(ji(model, "context_limit")));
                    if ui.add_enabled(!own.is_empty(), egui::Button::new(tr("All results"))).clicked() {
                        *results_of = Some(id.to_string());
                    }
                    ui.end_row();
                }
            });
        });
    }

    fn model_detail(&mut self, ui: &mut egui::Ui, pal: &Palette, model_id: &str) {
        ui.horizontal(|ui| {
            let back = egui::Button::new(egui::RichText::new(tr("← All models")).size(13.0).color(pal.text))
                .fill(pal.card)
                .stroke(Stroke::new(1.0, pal.border));
            if ui.add(back).clicked() {
                self.model_detail = None;
                self.model_detail_data = None;
            }
            if ui.button(tr("All results")).clicked() {
                self.results_of(model_id);
            }
            if ui.button(tr("Delete results…")).clicked() {
                self.cleanup_choose(model_id, "all");
            }
        });
        gap(ui);
        let model = self
            .models
            .iter()
            .find(|m| jstr(m, "id") == model_id)
            .cloned()
            .or_else(|| self.model_detail_data.clone())
            .unwrap_or(Value::Null);
        let label = {
            let name = jstr(&model, "name");
            if name.is_empty() { model_id.to_string() } else { name.to_string() }
        };
        ui.label(egui::RichText::new(tr("MODEL DETAIL")).size(13.0).strong().color(pal.accent));
        ui.label(egui::RichText::new(label).size(32.0).strong().color(pal.text));
        ui.label(egui::RichText::new(trf!(
            "{} · {} · {} · context {}",
            model_id,
            ji(&model, "parameter_count").map_or("?".into(), |n| n.to_string()),
            {
                let q = jstr(&model, "quantization");
                if q.is_empty() { tr("unknown quant").into() } else { q.to_string() }
            },
            fmt_context(ji(&model, "context_limit"))
        )).size(13.0).color(pal.muted));
        gap(ui);
        let runs: Vec<RunRow> = self.all_runs().into_iter().filter(|r| r.model_id == model_id).collect();
        let optimize_runs: Vec<&RunRow> = runs.iter().filter(|r| !r.sandbox).collect();
        let sandbox_runs: Vec<&RunRow> = runs.iter().filter(|r| r.sandbox).collect();
        let scores: Vec<f64> = runs.iter().filter_map(|r| r.score).collect();
        let avg_score = if scores.is_empty() { None } else { Some(scores.iter().sum::<f64>() / scores.len() as f64) };
        let best_decode = runs.iter().filter_map(|r| r.decode_tps).fold(None, |acc: Option<f64>, v| Some(acc.map_or(v, |a| a.max(v))));
        card_row(ui, "kpi", 4, |cols| {
            kpi_card(&mut cols[0], pal, tr("RUNS"), &runs.len().to_string(), "", "");
            kpi_card(&mut cols[1], pal, tr("AVG SCORE"), &fmt_num(avg_score, 1), "/100", "");
            kpi_card(&mut cols[2], pal, tr("BEST DECODE"), &fmt_num(best_decode, 1), "tok/s", "");
            kpi_card(&mut cols[3], pal, tr("QUANT"), jstr(&model, "quantization"), "", "");
        });
        gap(ui);
        panel(ui, pal, tr("Best configuration"), tr("From the highest-scoring run"), |ui| {
            if let Some(best) = runs.iter().filter(|r| r.score.is_some()).max_by(|a, b| a.score.partial_cmp(&b.score).unwrap_or(std::cmp::Ordering::Equal)) {
                ui.label(egui::RichText::new(trf!("{} · score {}", best.name, fmt_num(best.score, 1))).strong());
                ui.label(egui::RichText::new(trf!("decode {} t/s · context {}", fmt_num(best.decode_tps, 1), fmt_context(best.context))).size(13.0).color(pal.muted));
                if let Some(config) = best.raw.get("config").or_else(|| best.raw.get("config").and_then(|c| c.get("context_size"))) {
                    let _ = config;
                }
                let pretty = serde_json::to_string_pretty(&best.raw).unwrap_or_default();
                ui.collapsing(tr("Raw run record"), |ui| {
                    egui::ScrollArea::vertical().max_height(220.0).show(ui, |ui| {
                        ui.add(egui::Label::new(egui::RichText::new(pretty).monospace().size(13.0)));
                    });
                });
            } else {
                empty_state(ui, pal, tr("No scored run for this model yet."));
            }
        });
        gap(ui);
        panel(ui, pal, tr("Run tables"), &trf!("{} optimisation · {} sandbox runs", optimize_runs.len(), sandbox_runs.len()), |ui| {
            if runs.is_empty() {
                empty_state(ui, pal, tr("No runs recorded for this model yet."));
                return;
            }
            egui::Grid::new("model_runs").num_columns(5).min_col_width(column_width(ui, 5, 300.0, 12.0)).striped(true).spacing([12.0, 5.0]).show(ui, |ui| {
                table_header(ui, pal, &[tr("Run"), tr("Kind"), tr("Status"), tr("Score"), tr("Decode")]);
                for run in runs.iter().take(40) {
                    ui.label(egui::RichText::new(truncate(&run.name, 34)).size(13.0));
                    ui.label(if run.sandbox { tr("sandbox") } else { tr("optimize") });
                    status_pill(ui, pal, &run.status);
                    score_pill(ui, pal, run.score);
                    ui.label(fmt_num(run.decode_tps, 1));
                    ui.end_row();
                }
            });
        });
    }

    fn ladder_view(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        self.page_header(ui, pal, tr("Read-only context-ladder evidence: rung speeds, chosen context and recall verdicts."));
        if self.ladder.is_empty() {
            empty_state(ui, pal, tr("No ladder evidence recorded yet."));
            return;
        }
        let models = self.ladder.clone();
        for item in models {
            let model = jstr(&item, "model").to_string();
            let chosen = ji(&item, "chosen_ctx");
            let peak = jf(&item, "peak_tok_s");
            let chosen_tps = jf(&item, "chosen_tok_s");
            let recall = jstr(item.get("recall").unwrap_or(&Value::Null), "status");
            panel(ui, pal, &truncate(&model, 40), &trf!("source {}", jstr(&item, "source")), |ui| {
                ui.horizontal(|ui| {
                    badge(ui, pal, &trf!("ctx {}", fmt_context(chosen)), pal.accent, pal.card_alt);
                    badge(ui, pal, &trf!("peak {} t/s", fmt_num(peak, 1)), pal.success, pal.success_bg);
                    badge(ui, pal, &trf!("chosen {} t/s", fmt_num(chosen_tps, 1)), pal.muted, pal.card_alt);
                    if !recall.is_empty() {
                        badge(ui, pal, &trf!("recall {}", tr_any(recall)), pal.warn, pal.warn_bg);
                    }
                });
                let rungs = arr(&item, "rungs");
                if !rungs.is_empty() {
                    ui.add_space(4.0);
                    egui::Grid::new(format!("ladder_{model}")).num_columns(3).striped(true).spacing([14.0, 4.0]).show(ui, |ui| {
                        table_header(ui, pal, &[tr("Context"), "tok/s", tr("Recall")]);
                        for rung in rungs {
                            ui.label(fmt_context(ji(rung, "ctx")));
                            ui.label(fmt_num(jf(rung, "tok_s"), 1));
                            ui.label(tr_any(jstr(rung, "recall")));
                            ui.end_row();
                        }
                    });
                }
            });
            ui.add_space(8.0);
        }
    }

    fn prism_view(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        self.page_header(ui, pal, tr("Live image, audio and vision tests against the local image endpoint."));
        panel(ui, pal, tr("Image endpoint"), jstr(&self.prism, "url"), |ui| {
            ui.horizontal(|ui| {
                let reachable = self.prism_online();
                badge(ui, pal, if reachable { tr("ONLINE") } else { tr("OFFLINE") }, if reachable { pal.success } else { pal.error }, if reachable { pal.success_bg } else { pal.error_bg });
                let version = jstr(&self.prism, "version");
                if !version.is_empty() {
                    badge(ui, pal, &trf!("version {}", version), pal.muted, pal.card_alt);
                }
            });
        });
        gap(ui);
        let tests = arr(&self.prism, "tests").to_vec();
        panel(ui, pal, tr("Built-in tests"), tr("Real tool operations"), |ui| {
            if tests.is_empty() {
                empty_state(ui, pal, tr("No tests available."));
                return;
            }
            egui::Grid::new("prism_tests").num_columns(5).min_col_width(column_width(ui, 5, 520.0, 12.0)).striped(true).spacing([12.0, 6.0]).show(ui, |ui| {
                table_header(ui, pal, &[tr("Test"), tr("Input"), tr("Output"), tr("Note"), ""]);
                let mut run_test: Option<String> = None;
                for test in &tests {
                    let id = jstr(test, "id");
                    ui.label(egui::RichText::new(tr_any(jstr(test, "name"))).strong());
                    ui.label(jstr(test, "input"));
                    ui.label(jstr(test, "output"));
                    ui.label(egui::RichText::new(truncate(&tr_any(jstr(test, "note")), 38)).size(13.0).color(pal.muted));
                    let label = if self.prism_results.contains_key(id) { tr("Run again") } else { tr("Run") };
                    if ui.button(label).clicked() {
                        run_test = Some(id.to_string());
                    }
                    ui.end_row();
                    if let Some(result) = self.prism_results.get(id) {
                        let ok = result.get("ok").and_then(Value::as_bool).unwrap_or(false) || result.get("success").and_then(Value::as_bool).unwrap_or(false);
                        let text = if ok {
                            let output = jstr(result, "output");
                            if output.is_empty() { tr("Completed").to_string() } else { truncate(output, 120) }
                        } else {
                            truncate(jstr(result, "error"), 120)
                        };
                        ui.label("");
                        ui.label("");
                        ui.label("");
                        ui.label("");
                        ui.label(egui::RichText::new(text).color(if ok { pal.success } else { pal.error }).size(13.0));
                        ui.end_row();
                    }
                }
                if let Some(id) = run_test {
                    self.run_prism_test(&id);
                }
            });
        });
        gap(ui);
        if !self.prism_last.is_empty() {
            panel(ui, pal, tr("Last test output"), "", |ui| {
                ui.label(egui::RichText::new(&self.prism_last).size(13.0));
            });
            ui.add_space(8.0);
        }
        panel(ui, pal, tr("Saved outputs"), tr("Real files produced by the local image/audio endpoint"), |ui| {
            if self.prism_outputs.is_empty() {
                empty_state(ui, pal, tr("No image or audio outputs yet."));
            }
            for output in &self.prism_outputs {
                ui.horizontal(|ui| {
                    badge(ui, pal, jstr(output, "type"), pal.accent, pal.card_alt);
                    ui.label(egui::RichText::new(jstr(output, "name")).strong());
                    ui.label(egui::RichText::new(fmt_bytes(jf(output, "size"))).size(13.0).color(pal.muted));
                });
            }
        });
    }

    fn run_prism_test(&mut self, test_id: &str) {
        let Some(port) = self.port else { return };
        if self.prism_running.is_some() {
            return;
        }
        self.prism_running = Some(test_id.to_string());
        self.info = trf!("Running image test {}…", test_id);
        let test_id = test_id.to_string();
        let tx = self.tx.clone();
        let path = format!("/api/prism/tests/{}", api::encode_segment(&test_id));
        thread::spawn(move || {
            let agent = api::long_agent();
            let result = api::send_json(&agent, port, "POST", &path, Some(&json!({})));
            let outputs = match api::get_json(&agent, port, "/api/prism/outputs") {
                Ok(value) => value,
                Err(_) => Value::Null,
            };
            let _ = tx.send(WorkerMsg::PrismDone {
                test_id,
                result,
                outputs,
            });
        });
    }

    fn cli_view(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        self.page_header(ui, pal, tr("Copyable command reference and the current effective settings."));
        let commands = [
            (tr("Connection status"), "llmoptimiser status --quick"),
            (tr("List models"), "llmoptimiser models --full-ids"),
            (tr("Quick optimisation"), "llmoptimiser optimize <model> --preset quick --no-ask-tests"),
            (tr("Benchmark"), "llmoptimiser benchmark <model> --context 2048 --repetitions 1"),
            (tr("Sandbox task"), "llmoptimiser lab sandbox --task <task> --model <model>"),
            (tr("Sandbox suite"), "llmoptimiser lab sandbox-all --model <model> --tasks all"),
            (tr("Compare configs"), "llmoptimiser compare <model> --config-a a.json --config-b b.json"),
            (tr("Engine status"), "llmoptimiser --backend unsloth models"),
        ];
        panel(ui, pal, tr("CLI commands"), tr("Run these in a terminal from the project root"), |ui| {
            egui::Grid::new("cli_commands").num_columns(2).striped(true).spacing([16.0, 6.0]).show(ui, |ui| {
                for (label, command) in commands {
                    ui.label(egui::RichText::new(label).strong().size(13.0));
                    fill_cell(ui, |ui| ui.label(egui::RichText::new(command).monospace().size(13.0).color(pal.accent)));
                    ui.end_row();
                }
            });
        });
        gap(ui);
        panel(ui, pal, tr("Configuration"), tr("The settings in use"), |ui| {
            let pretty = serde_json::to_string_pretty(&self.settings).unwrap_or_default();
            egui::ScrollArea::vertical().max_height(360.0).id_salt("settings_json").show(ui, |ui| {
                ui.add(egui::Label::new(egui::RichText::new(pretty).monospace().size(13.0)));
            });
        });
    }

    fn mtp_view(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        self.page_header(ui, pal, tr("Models with MTP built into the model versus models that need a separate draft model."));
        let builtin: Vec<&Value> = self.mtp_models.iter().filter(|m| jstr(m, "mtp") == "yes").collect();
        let draft: Vec<&Value> = self.mtp_models.iter().filter(|m| jstr(m, "mtp") != "yes").collect();
        panel(ui, pal, tr("Built-in MTP"), &trf!("{} model(s) with MTP inside the model file", builtin.len()), |ui| {
            if builtin.is_empty() {
                empty_state(ui, pal, tr("No built-in MTP models found."));
            }
            table_models(ui, pal, &builtin, true);
        });
        gap(ui);
        panel(ui, pal, tr("Draft-model speculative"), &trf!("{} model(s) without built-in MTP", draft.len()), |ui| {
            if draft.is_empty() {
                empty_state(ui, pal, tr("No draft-based candidates."));
            }
            table_models(ui, pal, &draft, false);
        });
    }

    fn schedule_view(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        self.page_header(ui, pal, tr("Planned model tests, quiet hours and post-job actions."));
        panel(ui, pal, tr("Scheduled jobs"), &trf!("{} job(s)", self.schedule_jobs.len()), |ui| {
            if self.schedule_jobs.is_empty() {
                empty_state(ui, pal, tr("No scheduled jobs yet."));
                return;
            }
            egui::Grid::new("schedule_jobs").num_columns(6).min_col_width(column_width(ui, 6, 320.0, 12.0)).striped(true).spacing([12.0, 5.0]).show(ui, |ui| {
                table_header(ui, pal, &["ID", tr("Kind"), tr("Models"), tr("Trigger"), tr("Status"), tr("Next run")]);
                for job in &self.schedule_jobs {
                    ui.label(jstr(job, "id"));
                    ui.label(tr_any(jstr(job, "kind")));
                    let models: Vec<String> = arr(job, "models").iter().filter_map(Value::as_str).map(str::to_string).collect();
                    ui.label(truncate(&models.join(", "), 28));
                    ui.label(tr_any(jstr(job.get("trigger").unwrap_or(&Value::Null), "type")));
                    ui.label(tr_any(jstr(job, "status")));
                    ui.label(jstr(job, "next_run_at"));
                    ui.end_row();
                }
            });
        });
        gap(ui);
        panel(ui, pal, tr("Quiet hours"), tr("The scheduler skips these hours"), |ui| {
            ui.label(trf!(
                "enabled: {} · {} – {}",
                if jbool(&self.schedule_quiet, "enabled") { tr("Yes") } else { tr("No") },
                jstr(&self.schedule_quiet, "start"),
                jstr(&self.schedule_quiet, "end")
            ));
        });
    }

    fn system_view(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        self.page_header(ui, pal, tr("Hardware snapshot, selected backend endpoint health, installed models and update check."));
        self.system_snapshot(ui, pal);
        gap(ui);
        let provider = self.probe_provider();
        let (_, online, url) = self.status_probe();
        panel(ui, pal, tr("Selected backend endpoint"), tr("Only the endpoint selected in the probe toggles is queried"), |ui| {
            ui.horizontal(|ui| {
                ui.label(egui::RichText::new(provider_label(provider)).strong());
                ui.label(egui::RichText::new(url).monospace().size(13.0).color(pal.muted));
                badge(ui, pal, if online { tr("ONLINE") } else { tr("OFFLINE") }, if online { pal.success } else { pal.error }, if online { pal.success_bg } else { pal.error_bg });
            });
            ui.add_space(4.0);
            let image_url = jstr(&self.prism, "url");
            let image_online = self.prism_online();
            ui.horizontal(|ui| {
                ui.label(egui::RichText::new(tr("Image endpoint")).strong());
                ui.label(egui::RichText::new(image_url).monospace().size(13.0).color(pal.muted));
                badge(ui, pal, if image_online { tr("ONLINE") } else { tr("OFFLINE") }, if image_online { pal.success } else { pal.error }, if image_online { pal.success_bg } else { pal.error_bg });
            });
            ui.add_space(4.0);
            if ui.button(tr("Refresh selected endpoint")).clicked() {
                self.refresh_probe_data();
            }
        });
        gap(ui);
        panel(ui, pal, tr("Installed models"), &trf!("{} models reported by the active backend", self.models.len()), |ui| {
            if self.models.is_empty() {
                empty_state(ui, pal, tr("No models reported."));
                return;
            }
            egui::Grid::new("system_models").num_columns(5).min_col_width(column_width(ui, 5, 420.0, 12.0)).striped(true).spacing([12.0, 5.0]).show(ui, |ui| {
                table_header(ui, pal, &[tr("Model"), tr("Params"), tr("Quantisation"), tr("Runs"), tr("State")]);
                let loaded = self.loaded_ids();
                let all = self.all_runs();
                for model in self.models.iter().take(40) {
                    let id = jstr(model, "id");
                    ui.label(egui::RichText::new(truncate(&self.model_label(id), 52)).size(13.0));
                    ui.label(ji(model, "parameter_count").map_or("—".into(), |n| n.to_string()));
                    let q = jstr(model, "quantization");
                    ui.label(if q.is_empty() { "—" } else { q });
                    ui.label(all.iter().filter(|r| r.model_id == id).count().to_string());
                    ui.label(if loaded.contains(id) { tr("loaded") } else { tr("available") });
                    ui.end_row();
                }
            });
        });
        gap(ui);
        self.update_panel(ui, pal);
    }

    fn settings_view(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        self.page_header(
            ui,
            pal,
            tr("Saved on this computer and used by this window, the browser page and the command line.")
        );
        let tabs = [tr("General"), tr("Endpoints"), tr("Benchmark defaults"), tr("Safety & advanced"), tr("Components"), tr("Shortcuts & about")];
        ui.horizontal_wrapped(|ui| {
            for (index, label) in tabs.iter().enumerate() {
                let active = self.settings_tab == index;
                let button = egui::Button::new(
                    egui::RichText::new(*label).strong().size(13.0).color(if active { pal.accent_text } else { pal.text }),
                )
                .fill(if active { pal.accent } else { pal.card })
                .stroke(Stroke::new(1.0, if active { pal.accent } else { pal.border }))
                .corner_radius(round(7));
                if ui.add(button).clicked() {
                    self.settings_tab = index;
                    self.temp_files = Value::Null; // counted again when shown
                }
            }
        });
        gap(ui);
        if (1..=3).contains(&self.settings_tab) || self.unsaved() {
            self.save_bar(ui, pal);
        }
        match self.settings_tab {
            0 => self.settings_general(ui, pal),
            1 => self.settings_endpoints(ui, pal),
            2 => self.settings_defaults(ui, pal),
            3 => self.settings_safety(ui, pal),
            4 => self.settings_components(ui, pal),
            _ => self.settings_about(ui, pal),
        }
    }

    fn settings_general(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        card_row(ui, "appearance", 2, |cols| {
            panel(&mut cols[0], pal, tr("Appearance"), tr("Theme and size of the interface"), |ui| {
                choices(ui, pal, tr("Language"), &mut self.lang, &[
                    (None, tr("Like the system")),
                    (Some(Lang::En), Lang::En.label()),
                    (Some(Lang::Sk), Lang::Sk.label()),
                    (Some(Lang::Cs), Lang::Cs.label()),
                    (Some(Lang::De), Lang::De.label()),
                    (Some(Lang::Pl), Lang::Pl.label()),
                    (Some(Lang::Hu), Lang::Hu.label()),
                    (Some(Lang::Uk), Lang::Uk.label()),
                    (Some(Lang::Es), Lang::Es.label()),
                    (Some(Lang::Fr), Lang::Fr.label()),
                ]);
                choices(ui, pal, tr("Theme"), &mut self.theme, &[(None, tr("Like the system")), (Some(false), tr("Light")), (Some(true), tr("Dark"))]);
                choices(ui, pal, tr("Motion"), &mut self.reduced_motion, &[(None, tr("Like the system")), (Some(false), tr("Full")), (Some(true), tr("Reduced"))]);
                if !self.guide_visible() && ui.horizontal(|ui| ui.button(tr("Show the first steps on Overview")).clicked()).inner {
                    self.guide = Some(true);
                    self.view = View::Overview;
                }
                ui.add_space(8.0);
                ui.label(egui::RichText::new(trf!("Interface scale — {}% (Ctrl + / Ctrl − / Ctrl 0)", (format!("{:.0}", self.ui_scale * 100.0)))).size(13.0).color(pal.muted));
                ui.add_space(2.0);
                ui.horizontal_wrapped(|ui| {
                    for preset in [0.9_f32, 1.0, 1.1, 1.25, 1.5, 1.75, 2.0] {
                        let active = (self.ui_scale - preset).abs() < 0.01;
                        let label = format!("{:.0}%", preset * 100.0);
                        let button = egui::Button::new(
                            egui::RichText::new(label)
                                .strong()
                                .size(13.0)
                                .color(if active { pal.accent_text } else { pal.text }),
                        )
                        .fill(if active { pal.accent } else { pal.card })
                        .stroke(Stroke::new(1.0, if active { pal.accent } else { pal.border }));
                        if ui.add(button).clicked() {
                            self.ui_scale = preset;
                        }
                    }
                });
                ui.add_space(6.0);
                notice(ui, pal, tr("Prompts, answers and hardware data stay on this computer unless you enter the address of another one."));
            });
            panel(&mut cols[1], pal, tr("Look"), tr("Changes at once and is remembered"), |ui| look::chooser(ui, pal, &mut self.look));
        });
        gap(ui);
        card_row(ui, "workspace", 1, |cols| {
            panel(&mut cols[0], pal, tr("Workspace"), tr("What this workspace is looking at right now"), |ui| {
                let loaded = self.loaded_ids();
                about_row(ui, pal, tr("Models installed"), &self.models.len().to_string());
                about_row(ui, pal, tr("Runs loaded"), &(self.runs.len() + self.sandbox_runs.len()).to_string());
                about_row(ui, pal, tr("Loaded in memory"), &if loaded.is_empty() { tr("None").into() } else { loaded.iter().map(|id| model_short(id)).collect::<Vec<_>>().join(", ") });
                about_row(ui, pal, tr("Probe endpoint"), provider_label(self.probe_provider()));
                ui.add_space(6.0);
                if ui.horizontal(|ui| ui.button(tr("Refresh selected connection")).clicked()).inner {
                    self.refresh_probe_data();
                    self.refresh();
                }
            });
        });
    }

    fn settings_endpoints(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        let current = self.probe_provider().to_string();
        let mut chosen: Option<&'static str> = None;
        let key_saved = jbool(&self.settings, "unsloth_api_key_set");
        panel(ui, pal, tr("Inference endpoints"), tr("The program that runs your models. Choose exactly one."), |ui| {
            notice(ui, pal, tr("Only the selected program is asked for models and speed, so results of several programs never mix."));
            ui.add_space(6.0);
            ui.horizontal_wrapped(|ui| {
                for (value, label) in [
                    ("lmstudio", "LM Studio"),
                    ("unsloth", "Unsloth Desktop"),
                    ("ollama", "Ollama"),
                    ("llamacpp", "llama.cpp"),
                ] {
                    let active = current == value;
                    let text = if active { trf!("{} (in use)", label) } else { label.to_string() };
                    let button = egui::Button::new(
                        egui::RichText::new(text).strong().size(13.0).color(if active { pal.lime_ink } else { pal.text }),
                    )
                    .fill(if active { pal.lime } else { pal.card })
                    .stroke(Stroke::new(1.0, if active { pal.lime } else { pal.border }))
                    .corner_radius(round(7));
                    if ui.add(button).clicked() && !active {
                        chosen = Some(value);
                    }
                }
            });
            ui.add_space(8.0);
            form_grid(ui, 2, |ui| {
                field(ui, tr("LM Studio URL"), &mut self.form.lm_studio_url);
                field(ui, tr("Image endpoint URL"), &mut self.form.prism_url);
                field(ui, tr("Ollama URL"), &mut self.form.ollama_url);
                field(ui, tr("llama.cpp URL"), &mut self.form.llamacpp_url);
                field(ui, tr("Unsloth URL"), &mut self.form.unsloth_url);
                secret_field(ui, tr("Unsloth API key"), &mut self.form.unsloth_api_key, key_saved);
            });
            if key_saved && ui.add_enabled(!self.settings_saving, egui::Button::new(tr("Remove the saved key"))).clicked() {
                self.send_settings(json!({ "clear_unsloth_api_key": true }), self.saved_form.clone());
            }
        });
        if let Some(target) = chosen {
            self.set_probe_target(target);
        }
    }

    fn settings_defaults(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        panel(ui, pal, tr("Optimisation defaults"), tr("Applied when you start an optimisation, benchmark or sandbox run"), |ui| {
            form_grid(ui, 2, |ui| {
                profile_combo(ui, tr("Default profile"), &mut self.form.default_profile, &["speed", "balanced", "context", "quality"]);
                field(ui, tr("Quality threshold"), &mut self.form.default_quality_threshold);
                field(ui, tr("Benchmark repetitions"), &mut self.form.default_benchmark_repetitions);
                field(ui, tr("Validation repetitions"), &mut self.form.default_validation_repetitions);
                field(ui, tr("Timeout (seconds)"), &mut self.form.timeout_seconds);
                field(ui, tr("Min speed for sandbox timeout (tok/s)"), &mut self.form.min_speed_tok_s);
                field(ui, tr("Sandbox output cap (tokens, 0 = default)"), &mut self.form.sandbox_max_output_tokens);
                field(ui, tr("Vision model for HTML verification"), &mut self.form.vision_model);
            });
        });
    }

    fn settings_safety(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        panel(ui, pal, tr("Safety & resource limits"), tr("Protect the machine while benchmarks load and unload models"), |ui| {
            ui.checkbox(&mut self.form.auto_unload_after_tests, tr("Auto unload after each test"));
            ui.checkbox(&mut self.form.ram_watchdog_enabled, tr("RAM watchdog (unload model on high memory)"));
            form_grid(ui, 2, |ui| {
                field(ui, tr("RAM watchdog threshold (0.5–0.99)"), &mut self.form.ram_watchdog_threshold_pct);
                field(ui, tr("Port when the engine is started without this window"), &mut self.form.web_port);
                field(ui, tr("GPU VRAM (GB, empty = auto)"), &mut self.form.gpu_vram_gb);
                field(ui, tr("System RAM (GB, empty = auto)"), &mut self.form.system_ram_gb);
                field(ui, tr("GPU name (empty = auto)"), &mut self.form.gpu_name);
            });
            ui.add_space(6.0);
            notice(ui, pal, tr("The watchdog only acts on models loaded by the optimiser. It never kills an unrelated process."));
        });
        ui.add_space(10.0);
        self.temp_files_panel(ui, pal);
    }

    fn temp_files_panel(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        if self.temp_files.is_null() && !self.temp_files_busy {
            self.temp_files_request(false);
        }
        let data = self.temp_files.clone();
        let items = ji(&data, "items").unwrap_or(0);
        let task = data.get("busy").and_then(Value::as_bool).unwrap_or(false);
        let mut remove = false;
        panel(ui, pal, tr("Temporary files"), tr("Leftovers of tests and saved previews. Models, results and settings stay."), |ui| {
            let size = if data.is_null() {
                tr("Counting…").to_string()
            } else if items > 0 {
                trf!("{} can be removed.", fmt_bytes(data.get("bytes").and_then(Value::as_f64)))
            } else {
                tr("Nothing to remove.").to_string()
            };
            ui.label(egui::RichText::new(size).color(pal.text));
            if task {
                ui.label(egui::RichText::new(tr("Wait until the running task ends.")).size(13.0).color(pal.muted));
            }
            ui.add_space(4.0);
            remove = ui
                .add_enabled(items > 0 && !task && !self.temp_files_busy, egui::Button::new(tr("Remove temporary files")))
                .clicked();
        });
        if remove {
            self.temp_files_request(true);
        }
    }

    fn temp_files_request(&mut self, clear: bool) {
        let Some(port) = self.port else { return };
        self.temp_files_busy = true;
        let tx = self.tx.clone();
        thread::spawn(move || {
            let agent = api::agent();
            let result = if clear {
                api::send_json(&agent, port, "POST", "/api/temp-files/clear", None)
            } else {
                api::get_json(&agent, port, "/api/temp-files")
            };
            let _ = tx.send(WorkerMsg::TempFiles(result));
        });
    }

    /// Run one component request in the background and refresh the list.
    fn component_action(&mut self, method: &'static str, path: String, body: Option<Value>, toast: Option<String>) {
        let Some(port) = self.port else { return };
        if self.components_busy {
            return;
        }
        self.components_busy = true;
        let tx = self.tx.clone();
        thread::spawn(move || {
            let agent = api::component_agent();
            let mut toast = toast;
            let mut result = component_request(&agent, port, method, &path, body.as_ref());
            if result.as_ref().is_ok_and(|value| value.get("components").is_none()) {
                // An install or update started: show it, then wait for its end.
                let list = component_request(&agent, port, "GET", "", None);
                let _ = tx.send(WorkerMsg::Components { result: list, toast: None, finished: false });
                loop {
                    thread::sleep(Duration::from_secs(2));
                    let Ok(value) = component_request(&agent, port, "GET", "/job", None) else { break };
                    let job = value.get("job").cloned().unwrap_or(Value::Null);
                    if jstr(&job, "status") != "running" {
                        toast = Some(jstr(&job, "message").to_string());
                        break;
                    }
                }
                result = component_request(&agent, port, "GET", "", None);
            }
            let _ = tx.send(WorkerMsg::Components { result, toast, finished: true });
        });
    }

    fn settings_components(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        if self.components.is_null() && !self.components_busy {
            self.component_action("GET", String::new(), None, None);
        }
        let flag = |item: &Value, key: &str| item.get(key).and_then(Value::as_bool).unwrap_or(false);
        self.connections_panel(ui, pal);
        gap(ui);
        let items = arr(&self.components, "components").to_vec();
        let job = self.components.get("job").cloned().unwrap_or(Value::Null);
        let running = jstr(&job, "status") == "running";
        let busy = self.components_busy || running;
        let mut request: Option<(&'static str, String, Option<Value>, Option<String>)> = None;
        panel(ui, pal, tr("Components"), tr("Programs LLMOptimiser can use. Installing one accepts its publisher's licence."), |ui| {
            if ui.add_enabled(!busy, egui::Button::new(tr("Check for updates"))).clicked() {
                request = Some(("POST", "/check".into(), None, Some(tr("Update check finished").into())));
            }
            if items.is_empty() {
                ui.label(egui::RichText::new(tr("Looking for installed programs…")).size(13.0).color(pal.muted));
            }
            for item in &items {
                let id = jstr(item, "id").to_string();
                let mine = jstr(&job, "component") == id;
                let installed = flag(item, "installed");
                let newer = flag(item, "update_available");
                ui.separator();
                ui.horizontal_wrapped(|ui| {
                    ui.label(egui::RichText::new(jstr(item, "name")).strong());
                    if mine && running {
                        badge(ui, pal, tr("WORKING"), pal.muted, pal.card_alt);
                    } else if flag(item, "damaged") {
                        badge(ui, pal, tr("DAMAGED"), pal.error, pal.error_bg);
                    } else if newer {
                        badge(ui, pal, tr("UPDATE AVAILABLE"), pal.accent_text, pal.accent);
                    } else if installed {
                        badge(ui, pal, tr("INSTALLED"), pal.success, pal.success_bg);
                    } else {
                        badge(ui, pal, tr("NOT FOUND"), pal.error, pal.error_bg);
                    }
                    let run = if flag(item, "can_install") {
                        Some((tr("Install"), "install"))
                    } else if flag(item, "can_update") {
                        Some((if flag(item, "damaged") { tr("Repair") } else { tr("Update") }, "update"))
                    } else {
                        None
                    };
                    if let Some((label, action)) = run {
                        if ui.add_enabled(!busy, egui::Button::new(label)).clicked() {
                            request = Some(("POST", format!("/{id}/{action}"), Some(serde_json::json!({ "confirm": true })), None));
                        }
                    } else if !installed {
                        ui.hyperlink_to(tr("Open website"), jstr(item, "url"));
                    }
                });
                let version = jstr(item, "version");
                let mut detail = tr_any(jstr(item, "purpose"));
                if newer {
                    detail += &trf!(" · {}, new {}", version, jstr(item, "latest"));
                } else if !version.is_empty() {
                    detail += &format!(" · {version}");
                }
                ui.label(egui::RichText::new(detail).size(13.0).color(pal.muted));
                if flag(item, "can_set_path") {
                    let custom = jstr(item, "custom_path");
                    let draft = self.component_paths.entry(id.clone()).or_insert_with(|| custom.to_string());
                    ui.horizontal_wrapped(|ui| {
                        let found = jstr(item, "path");
                        let hint = if found.is_empty() { tr("Full path to the program") } else { found };
                        ui.add(egui::TextEdit::singleline(draft).hint_text(hint).desired_width(420.0));
                        if ui.add_enabled(!busy, egui::Button::new(tr("Use path"))).clicked() {
                            request = Some(("PUT", format!("/{id}/path"), Some(serde_json::json!({ "path": draft.clone() })), Some(tr("Path saved").into())));
                        }
                        if ui.add_enabled(!busy, egui::Button::new(tr("Find automatically"))).clicked() {
                            draft.clear();
                            request = Some(("PUT", format!("/{id}/path"), Some(serde_json::json!({ "path": "" })), Some(tr("Finding it automatically").into())));
                        }
                    });
                } else if !jstr(item, "path").is_empty() {
                    ui.label(egui::RichText::new(jstr(item, "path")).monospace().size(13.0).color(pal.muted));
                }
                for key in ["path_error", "check_error", "manual"] {
                    let text = jstr(item, key);
                    if !text.is_empty() {
                        ui.label(egui::RichText::new(text).size(13.0).color(if key == "manual" { pal.muted } else { pal.error }));
                    }
                }
                if mine && !running {
                    let failed = jstr(&job, "status") == "failed";
                    ui.label(egui::RichText::new(jstr(&job, "message")).size(13.0).color(if failed { pal.error } else { pal.success }));
                    if failed && !jstr(&job, "log").is_empty() {
                        ui.collapsing(tr("Installer output"), |ui| {
                            ui.label(egui::RichText::new(jstr(&job, "log")).monospace().size(13.0));
                        });
                    }
                }
            }
        });
        if let Some((method, path, body, toast)) = request {
            self.component_action(method, path, body, toast);
        }
    }

    fn settings_about(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        card_row(ui, "shortcuts", 2, |cols| {
            panel(&mut cols[0], pal, tr("Keyboard shortcuts"), tr("Move without reaching for the mouse"), |ui| {
                for (label, key) in [
                    (tr("Search runs / navigate"), "Enter"),
                    (tr("Toggle light / dark theme"), "Shift D"),
                    (tr("Zoom in / out"), "Ctrl + / −"),
                    (tr("Reset zoom to 100%"), "Ctrl 0"),
                    (tr("Refresh data"), tr("Topbar refresh")),
                ] {
                    ui.horizontal(|ui| {
                        ui.label(egui::RichText::new(label).size(13.0));
                        ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                            badge(ui, pal, key, pal.muted, pal.card_alt);
                        });
                    });
                }
            });
            panel(&mut cols[1], pal, tr("About LLMOptimiser"), tr("Local model benchmarking workspace"), |ui| {
                about_row(ui, pal, tr("Version"), &self.version);
                about_row(ui, pal, tr("Front-end"), tr("Native window, no browser needed"));
                about_row(ui, pal, tr("Browser address"), &self.port.map_or("—".into(), |port| format!("http://{HOST}:{port}")));
                about_row(ui, pal, tr("Engine log"), &engine::log_path().display().to_string());
                about_row(ui, pal, tr("Network"), tr("Loopback only by default"));
                about_row(ui, pal, tr("Data"), tr("Local SQLite history and artifacts"));
            });
        });
    }

    // ------------------------------------------------------------------
    // Detail windows / new run dialog
    // ------------------------------------------------------------------

    fn new_run_window(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        if self.new_run_open {
            let mut open = self.new_run_open;
            egui::Window::new(tr("New run"))
                .collapsible(false)
                .resizable(false)
                .anchor(egui::Align2::CENTER_CENTER, [0.0, 0.0])
                .default_width(520.0)
                .frame(egui::Frame::window(ui.style()).inner_margin(egui::Margin::same(16)))
                .open(&mut open)
                .show(ui.ctx(), |ui| {
                    let models: Vec<(String, String)> = self
                        .models
                        .iter()
                        .filter(|model| jstr(model, "type") != "embedding")
                        .map(|model| (jstr(model, "id").to_string(), self.model_label(jstr(model, "id"))))
                        .collect();
                    let tasks: Vec<(String, String)> =
                        self.tasks.iter().map(|task| (jstr(task, "id").to_string(), self.test_label(jstr(task, "id")))).collect();
                    let levels = [
                        ("off", tr("Off")), ("low", tr("Low")), ("medium", tr("Medium")), ("high", tr("High")), ("default", tr("As the model wants")),
                    ];
                    let kind = self.tasks.iter().find(|task| jstr(task, "id") == self.new_run_task).map_or(String::new(), |task| jstr(task, "kind").to_string());
                    let current = |list: &[(String, String)], id: &str| {
                        truncate(list.iter().find(|item| item.0 == id).map_or(id, |item| &item.1), 48)
                    };
                    egui::Grid::new("new-run").num_columns(2).spacing([18.0, 10.0]).show(ui, |ui| {
                        ui.label(tr("Model"));
                        search::named_combo(ui, "new-run-model", tr("Model"), &current(&models, &self.new_run_model), |ui| {
                            for (id, label) in &models {
                                ui.selectable_value(&mut self.new_run_model, id.clone(), label);
                            }
                        });
                        ui.end_row();
                        ui.label(tr("Test"));
                        search::named_combo(ui, "new-run-task", tr("Test"), &current(&tasks, &self.new_run_task), |ui| {
                            for (id, label) in &tasks {
                                ui.selectable_value(&mut self.new_run_task, id.clone(), label);
                            }
                        });
                        ui.end_row();
                        ui.label(tr("Thinking"));
                        let level = levels.iter().find(|level| level.0 == self.new_run_reasoning).map_or(self.new_run_reasoning.clone(), |level| level.1.to_string());
                        search::named_combo(ui, "new-run-thinking", tr("Thinking"), &level, |ui| {
                            for (id, label) in levels {
                                ui.selectable_value(&mut self.new_run_reasoning, id.to_string(), label);
                            }
                        });
                        ui.end_row();
                        if kind != "blender" {
                            let choices = [
                                ("improve", tr("While it keeps improving")),
                                ("none", tr("One take, no retakes")),
                                ("1", tr("1 retake")),
                                ("2", tr("2 retakes")),
                                ("3", tr("3 retakes")),
                                ("5", tr("5 retakes")),
                            ];
                            ui.label(tr("Retakes"));
                            let name = choices.iter().find(|choice| choice.0 == self.new_run_retakes).map_or("", |choice| choice.1);
                            search::named_combo(ui, "new-run-retakes", tr("Retakes"), name, |ui| {
                                for (id, label) in choices {
                                    ui.selectable_value(&mut self.new_run_retakes, id.to_string(), label);
                                }
                            });
                            ui.end_row();
                        }
                        if self.new_run_task.starts_with("cad_") {
                            let engines = [("build123d", tr("Python script (build123d)")), ("sculta", tr("Sculta"))];
                            ui.label(tr("CAD program"));
                            let name = engines.iter().find(|engine| engine.0 == self.new_run_cad).map_or("", |engine| engine.1);
                            search::named_combo(ui, "new-run-cad", tr("CAD program"), name, |ui| {
                                for (id, label) in engines {
                                    ui.selectable_value(&mut self.new_run_cad, id.to_string(), label);
                                }
                            });
                            ui.end_row();
                        }
                    });
                    if kind != "blender" {
                        ui.add_space(4.0);
                        results::message(ui, pal, tr("The model always looks at its result and may correct it before it hands it in. That is not a retake."));
                    }
                    // The name of the test starts with the program it needs.
                    let program = self.new_run_task.split('_').next().unwrap_or_default().to_string();
                    if kind == "blender" || (kind == "cad" && program != "cad") {
                        self.connection_rows(ui, pal, Some(&program));
                    }
                    ui.add_space(8.0);
                    let ready = !self.results.starting && !self.new_run_model.is_empty() && !self.new_run_task.is_empty();
                    ui.add_enabled_ui(ready, |ui| {
                        if primary_button(ui, pal, Some(Icon::Play), if self.results.starting { tr("Starting…") } else { tr("Start") }) && ready {
                            self.start_test();
                        }
                    });
                    if models.is_empty() {
                        ui.label(egui::RichText::new(tr("No model found. Start your model program and download a model first.")).size(13.0).color(pal.muted));
                    }
                    if !self.new_run_message.is_empty() {
                        ui.label(egui::RichText::new(&self.new_run_message).size(13.0).color(pal.error));
                    }
                });
            self.new_run_open = open;
        }
    }
}

impl Drop for NativeApp {
    fn drop(&mut self) {
        // Stop only the server this window started.
        engine::stop(&self.child);
    }
}

impl eframe::App for NativeApp {
    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        let ctx = ui.ctx().clone();
        i18n::set(self.lang.unwrap_or_else(Lang::system));
        let reduced = self.reduced_motion.unwrap_or_else(system_reduces_motion);
        ctx.data_mut(|d| d.insert_temp(egui::Id::unique(REDUCED_MOTION), reduced));
        self.poll_worker();
        self.follow_search(&ctx);
        self.follow_live(&ctx);

        // Keyboard: Ctrl +/-/0 for zoom, Shift+D for theme.
        if ctx.input(|i| i.modifiers.ctrl && (i.key_pressed(egui::Key::Plus) || i.key_pressed(egui::Key::Equals))) {
            self.ui_scale = (self.ui_scale + 0.1).min(2.0);
        }
        if ctx.input(|i| i.modifiers.ctrl && i.key_pressed(egui::Key::Minus)) {
            self.ui_scale = (self.ui_scale - 0.1).max(0.7);
        }
        if ctx.input(|i| i.modifiers.ctrl && i.key_pressed(egui::Key::Num0)) {
            self.ui_scale = 1.0;
        }
        if !ctx.egui_wants_keyboard_input() && ctx.input(|i| i.modifiers.shift && i.key_pressed(egui::Key::D)) {
            self.theme = Some(!self.dark);
        }
        self.dark = self.theme.unwrap_or(ctx.system_theme() == Some(egui::Theme::Dark));
        self.save_ui_prefs();
        ctx.set_zoom_factor(self.ui_scale);

        if self.view != self.last_view {
            self.last_view = self.view;
            self.view_started = Instant::now();
        }
        let elapsed = self.view_started.elapsed().as_secs_f32();
        let progress = if reduced { 1.0 } else { (elapsed / 0.26).clamp(0.0, 1.0) };
        let eased = 1.0 - (1.0 - progress).powi(3);
        if progress < 1.0 {
            ctx.request_repaint();
        }
        let busy = self.refreshing
            || self.probe_pending.is_some()
            || self.probe_refreshing
            || self.settings_saving
            || matches!(self.update, UpdateState::Checking | UpdateState::Installing)
            || self.components_busy
            || self.prism_running.is_some()
            || self.search_run.active();
        if busy {
            ctx.request_repaint_after(Duration::from_millis(33));
        }

        if std::mem::take(&mut self.restart_wanted) {
            self.restart(&ctx);
        }
        look::set(self.look);
        let pal = self.look.colours.palette(self.dark);
        apply_theme(&ctx, &pal);
        ctx.data_mut(|d| d.insert_temp(egui::Id::unique("refreshing"), self.refreshing));

        egui::Panel::left("nav")
            .resizable(false)
            .exact_size(look::menu_width())
            .frame(
                egui::Frame::NONE
                    .fill(pal.sidebar)
                    .stroke(Stroke::new(1.0, pal.sidebar_border))
                    .inner_margin(egui::Margin::symmetric(16, 16)),
            )
            .show(ui, |ui| self.sidebar(ui, &pal));

        egui::Panel::top("topbar")
            .exact_size(66.0)
            .frame(
                egui::Frame::NONE
                    .fill(pal.bg)
                    .inner_margin(egui::Margin::symmetric(28, 12)),
            )
            .show(ui, |ui| {
                self.topbar(ui, &pal);
            });

        egui::CentralPanel::default()
            .frame(
                egui::Frame::NONE
                    .fill(pal.bg)
                    .inner_margin(egui::Margin::symmetric(28, 22)),
            )
            .show(ui, |ui| {
                let canvas = ui.max_rect();
                let dot_color = Color32::from_rgba_unmultiplied(
                    pal.text.r(),
                    pal.text.g(),
                    pal.text.b(),
                    if pal.dark { 12 } else { 16 },
                );
                let mut y = canvas.top() + 12.0;
                while y < canvas.bottom() {
                    let mut x = canvas.left() + 12.0;
                    while x < canvas.right() {
                        ui.painter().circle_filled(Pos2::new(x, y), 1.0, dot_color);
                        x += 24.0;
                    }
                    y += 24.0;
                }
                // Zeros and "nothing here yet" would be wrong while the data is on its way.
                if self.port.is_some() && self.page_loading() {
                    ui.label(display_text(self.view.label(), 28.0).strong().color(pal.text));
                    ui.add_space(12.0);
                    ui.horizontal(|ui| {
                        ui.spinner();
                        ui.label(egui::RichText::new(tr("Loading workspace data…")).color(pal.muted));
                    });
                    return;
                }
                // Results has its own scrolling list and detail.
                if self.view == View::Results && self.port.is_some() {
                    ui.multiply_opacity(0.05 + 0.95 * eased);
                    self.results_view(ui, &pal);
                    return;
                }
                egui::ScrollArea::vertical()
                    .auto_shrink([false, false])
                    .show(ui, |ui| {
                        ui.add_space((1.0 - eased) * 8.0);
                        ui.multiply_opacity(0.05 + 0.95 * eased);
                        if self.port.is_none() {
                            self.engine_view(ui, &pal);
                            return;
                        }
                        match self.view {
                            View::Overview => self.overview(ui, &pal),
                            View::Search => self.search_view(ui, &pal),
                            View::Results => {}
                            View::Models => self.models_view(ui, &pal),
                            View::Ratings => self.ratings_view(ui, &pal),
                            View::Compare => self.compare_view(ui, &pal),
                            View::Ladder => self.ladder_view(ui, &pal),
                            View::Prism => self.prism_view(ui, &pal),
                            View::Cli => self.cli_view(ui, &pal),
                            View::Mtp => self.mtp_view(ui, &pal),
                            View::Schedule => self.schedule_view(ui, &pal),
                            View::System => self.system_view(ui, &pal),
                            View::Settings => self.settings_view(ui, &pal),
                        }
                    });
            });

        // Toast notification with slide/fade animation.
        if let Some((text, started, problem)) = self.toast.clone() {
            let age = started.elapsed().as_secs_f32();
            let shown = if problem { 8.0 } else { 2.6 };
            if age < shown {
                let alpha = if reduced {
                    1.0
                } else if age > shown - 0.4 {
                    ((shown - age) / 0.4).clamp(0.0, 1.0)
                } else {
                    (age / 0.18).clamp(0.0, 1.0)
                };
                let slide = if reduced { 0.0 } else { 1.0 } * (1.0 - (age / 0.2).clamp(0.0, 1.0).powi(2)) * 12.0;
                egui::Area::new(egui::Id::unique("toast"))
                    .anchor(Align2::CENTER_BOTTOM, [0.0, -24.0 + slide])
                    .order(egui::Order::Foreground)
                    .interactable(false)
                    .show(&ctx, |ui| {
                        egui::Frame::NONE
                            .fill(pal.text)
                            .corner_radius(round(10))
                            .inner_margin(egui::Margin::symmetric(16, 9))
                            .show(ui, |ui| {
                                ui.multiply_opacity(alpha);
                                ui.horizontal(|ui| {
                                    let (rect, _) = ui.allocate_exact_size(Vec2::splat(15.0), Sense::hover());
                                    paint_icon(ui.painter(), rect, if problem { Icon::Alert } else { Icon::Check }, pal.bg, 1.9);
                                    ui.label(egui::RichText::new(&text).size(13.0).color(pal.bg));
                                });
                            });
                    });
                ctx.request_repaint_after(Duration::from_millis(16));
            } else {
                self.toast = None;
            }
        }

        self.new_run_window(ui, &pal);
        self.cleanup_window(ui, &pal);
        self.update_question(ui, &pal);
    }
}

// ----------------------------------------------------------------------
// Widgets and painting helpers
// ----------------------------------------------------------------------

fn paint_bolt(painter: &egui::Painter, rect: Rect, color: Color32) {
    // Lucide-style bolt polygon from the Web UI: M13 2L4 14h7l-1 8 9-12h-7l1-8z
    let points = [(13.0, 2.0), (4.0, 14.0), (11.0, 14.0), (10.0, 22.0), (20.0, 10.0), (13.0, 10.0)];
    let center = rect.center();
    let scale = rect.height().min(rect.width()) / 24.0;
    let pt = |x: f32, y: f32| Pos2::new(center.x + (x - 12.0) * scale, center.y + (y - 12.0) * scale);
    let hub = pt(12.0, 12.0);
    for index in 0..points.len() {
        let a = points[index];
        let b = points[(index + 1) % points.len()];
        let tri = vec![hub, pt(a.0, a.1), pt(b.0, b.1)];
        painter.add(egui::Shape::convex_polygon(tri, color, Stroke::NONE));
    }
}

fn mix_color(a: Color32, b: Color32, t: f32) -> Color32 {
    let t = t.clamp(0.0, 1.0);
    let f = |x: u8, y: u8| (x as f32 + (y as f32 - x as f32) * t).round() as u8;
    Color32::from_rgba_unmultiplied(f(a.r(), b.r()), f(a.g(), b.g()), f(a.b(), b.b()), f(a.a(), b.a()))
}

fn paint_icon(painter: &egui::Painter, rect: Rect, icon: Icon, color: Color32, width: f32) {
    if icon == Icon::Bolt {
        paint_bolt(painter, rect, color);
        return;
    }
    let side = rect.width().min(rect.height());
    let origin = rect.center() - Vec2::splat(side / 2.0);
    let s = side / 24.0;
    let pt = |x: f32, y: f32| Pos2::new(origin.x + x * s, origin.y + y * s);
    let stroke = Stroke::new((width * (side / 18.0)).max(1.2), color);
    let line = |pts: &[(f32, f32)]| {
        let points: Vec<Pos2> = pts.iter().map(|(x, y)| pt(*x, *y)).collect();
        painter.add(egui::Shape::line(points, stroke));
    };
    let closed = |pts: &[(f32, f32)]| {
        let points: Vec<Pos2> = pts.iter().map(|(x, y)| pt(*x, *y)).collect();
        painter.add(egui::Shape::closed_line(points, stroke));
    };
    let circle = |cx: f32, cy: f32, r: f32| {
        painter.circle_stroke(pt(cx, cy), r * s, stroke);
    };
    let dot = |cx: f32, cy: f32, r: f32| {
        painter.circle_filled(pt(cx, cy), r * s, color);
    };
    let rrect = |x: f32, y: f32, w: f32, h: f32, r: f32| {
        let min = pt(x, y);
        let max = pt(x + w, y + h);
        painter.rect_stroke(
            Rect::from_min_max(min, max),
            round((r * s).max(1.0) as u8),
            stroke,
            egui::StrokeKind::Inside,
        );
    };
    match icon {
        Icon::Grid => {
            rrect(3.0, 3.0, 7.0, 7.0, 1.5);
            rrect(14.0, 3.0, 7.0, 7.0, 1.5);
            rrect(3.0, 14.0, 7.0, 7.0, 1.5);
            rrect(14.0, 14.0, 7.0, 7.0, 1.5);
        }
        Icon::Layers => {
            closed(&[(12.0, 3.0), (21.0, 8.0), (12.0, 13.0), (3.0, 8.0)]);
            line(&[(3.0, 12.0), (12.0, 17.0), (21.0, 12.0)]);
            line(&[(3.0, 16.0), (12.0, 21.0), (21.0, 16.0)]);
        }
        Icon::Chart => {
            line(&[(4.0, 20.0), (4.0, 10.0)]);
            line(&[(10.0, 20.0), (10.0, 4.0)]);
            line(&[(16.0, 20.0), (16.0, 13.0)]);
            line(&[(22.0, 20.0), (2.0, 20.0)]);
        }
        Icon::Compare => {
            line(&[(4.0, 8.0), (16.0, 8.0)]);
            line(&[(13.0, 5.0), (16.0, 8.0), (13.0, 11.0)]);
            line(&[(20.0, 16.0), (8.0, 16.0)]);
            line(&[(11.0, 13.0), (8.0, 16.0), (11.0, 19.0)]);
        }
        Icon::Ladder => {
            line(&[(4.0, 20.0), (4.0, 14.0), (9.0, 14.0), (9.0, 9.0), (14.0, 9.0), (14.0, 4.0), (20.0, 4.0)]);
            line(&[(2.0, 20.0), (22.0, 20.0)]);
        }
        Icon::Image => {
            rrect(3.0, 4.0, 18.0, 16.0, 2.0);
            circle(9.0, 10.0, 2.0);
            line(&[(3.0, 17.0), (8.0, 12.0), (12.0, 16.0), (15.0, 13.0), (21.0, 19.0)]);
        }
        Icon::Terminal => {
            line(&[(4.0, 5.0), (10.0, 12.0), (4.0, 19.0)]);
            line(&[(12.0, 19.0), (20.0, 19.0)]);
        }
        Icon::Cube => {
            closed(&[(12.0, 2.0), (21.0, 7.0), (21.0, 17.0), (12.0, 22.0), (3.0, 17.0), (3.0, 7.0)]);
            line(&[(3.0, 7.0), (12.0, 12.0), (21.0, 7.0)]);
            line(&[(12.0, 12.0), (12.0, 22.0)]);
        }
        Icon::Calendar => {
            rrect(3.0, 5.0, 18.0, 16.0, 2.0);
            line(&[(8.0, 3.0), (8.0, 7.0)]);
            line(&[(16.0, 3.0), (16.0, 7.0)]);
            line(&[(3.0, 10.0), (21.0, 10.0)]);
        }
        Icon::Cpu => {
            rrect(6.0, 6.0, 12.0, 12.0, 2.0);
            line(&[(9.0, 2.0), (9.0, 6.0)]);
            line(&[(15.0, 2.0), (15.0, 6.0)]);
            line(&[(9.0, 18.0), (9.0, 22.0)]);
            line(&[(15.0, 18.0), (15.0, 22.0)]);
            line(&[(2.0, 9.0), (6.0, 9.0)]);
            line(&[(2.0, 15.0), (6.0, 15.0)]);
            line(&[(18.0, 9.0), (22.0, 9.0)]);
            line(&[(18.0, 15.0), (22.0, 15.0)]);
        }
        Icon::Settings => {
            circle(12.0, 12.0, 3.0);
            line(&[(12.0, 2.0), (12.0, 5.0)]);
            line(&[(12.0, 19.0), (12.0, 22.0)]);
            line(&[(2.0, 12.0), (5.0, 12.0)]);
            line(&[(19.0, 12.0), (22.0, 12.0)]);
            line(&[(4.9, 4.9), (7.0, 7.0)]);
            line(&[(17.0, 17.0), (19.1, 19.1)]);
            line(&[(19.1, 4.9), (17.0, 7.0)]);
            line(&[(7.0, 17.0), (4.9, 19.1)]);
        }
        Icon::Search => {
            circle(11.0, 11.0, 7.0);
            line(&[(16.5, 16.5), (20.0, 20.0)]);
        }
        Icon::Sun => {
            circle(12.0, 12.0, 4.0);
            for (a, b) in [
                ((12.0, 2.0), (12.0, 4.0)),
                ((12.0, 20.0), (12.0, 22.0)),
                ((2.0, 12.0), (4.0, 12.0)),
                ((20.0, 12.0), (22.0, 12.0)),
                ((4.9, 4.9), (6.3, 6.3)),
                ((17.7, 17.7), (19.1, 19.1)),
                ((19.1, 4.9), (17.7, 6.3)),
                ((6.3, 17.7), (4.9, 19.1)),
            ] {
                line(&[a, b]);
            }
        }
        Icon::Moon => {
            line(&[
                (20.0, 14.5), (16.5, 16.2), (13.0, 16.0), (10.2, 14.0), (9.0, 11.0), (9.5, 8.0),
                (11.5, 5.0), (8.5, 4.5), (5.5, 6.5), (4.0, 10.0), (4.5, 14.0), (7.0, 17.5),
                (11.0, 19.2), (16.0, 18.6), (20.0, 14.5),
            ]);
        }
        Icon::Plus => {
            line(&[(12.0, 5.0), (12.0, 19.0)]);
            line(&[(5.0, 12.0), (19.0, 12.0)]);
        }
        Icon::ChevronLeft => line(&[(15.0, 18.0), (9.0, 12.0), (15.0, 6.0)]),
        Icon::Refresh => {
            let mut pts = Vec::new();
            for step in 0..=22 {
                let angle = -0.9 + step as f32 / 22.0 * 5.2;
                pts.push((12.0 + 8.0 * angle.cos(), 12.0 + 8.0 * angle.sin()));
            }
            let refs: Vec<(f32, f32)> = pts;
            line(&refs);
            line(&[(20.0, 5.0), (20.0, 11.0), (14.0, 11.0)]);
        }
        Icon::Check => line(&[(5.0, 12.0), (10.0, 17.0), (20.0, 7.0)]),
        Icon::Info => {
            circle(12.0, 12.0, 9.0);
            line(&[(12.0, 11.0), (12.0, 16.0)]);
            dot(12.0, 8.0, 1.0);
        }
        Icon::Alert => {
            closed(&[(12.0, 3.0), (22.0, 20.0), (2.0, 20.0)]);
            line(&[(12.0, 9.0), (12.0, 14.0)]);
            dot(12.0, 17.0, 1.0);
        }
        Icon::Bolt => {}
        Icon::Play => {
            let pts = vec![pt(7.0, 4.0), pt(20.0, 12.0), pt(7.0, 20.0)];
            painter.add(egui::Shape::convex_polygon(pts, color, Stroke::NONE));
        }
        Icon::Sliders => {
            line(&[(4.0, 6.0), (20.0, 6.0)]);
            line(&[(4.0, 12.0), (20.0, 12.0)]);
            line(&[(4.0, 18.0), (20.0, 18.0)]);
            circle(9.0, 6.0, 2.0);
            circle(15.0, 12.0, 2.0);
            circle(8.0, 18.0, 2.0);
        }
        Icon::Star => closed(&[
            (12.0, 3.0), (14.7, 9.0), (21.0, 9.6), (16.2, 13.9), (17.7, 20.4),
            (12.0, 17.0), (6.3, 20.4), (7.8, 13.9), (3.0, 9.6), (9.3, 9.0),
        ]),
    }
}

fn paint_spinner(painter: &egui::Painter, center: Pos2, radius: f32, color: Color32, time: f32) {
    let start = if motion_reduced(painter.ctx()) { 0.0 } else { time * 4.5 };
    let mut pts = Vec::new();
    for step in 0..=16 {
        let angle = start + step as f32 / 16.0 * std::f32::consts::PI * 1.35;
        pts.push(Pos2::new(center.x + radius * angle.cos(), center.y + radius * angle.sin()));
    }
    painter.add(egui::Shape::line(pts, Stroke::new(2.0, color)));
}

fn icon_button(ui: &mut egui::Ui, pal: &Palette, icon: Icon, tooltip: &str) -> bool {
    let (rect, response) = ui.allocate_exact_size(Vec2::splat(40.0), Sense::click());
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, true, tooltip));
    let id = ui.make_persistent_id((
        "icon-btn",
        tooltip,
        rect.min.x.round() as i32,
        rect.min.y.round() as i32,
    ));
    let hover = animate(ui.ctx(), id, response.hovered(), 0.14);
    if hover > 0.0 && hover < 1.0 {
        ui.ctx().request_repaint();
    }
    let fill = mix_color(pal.card, pal.card_alt, hover);
    let border = mix_color(pal.border, pal.accent, hover);
    let fg = mix_color(pal.muted, pal.accent, hover);
    ui.painter().rect_filled(rect, round(9), fill);
    ui.painter().rect_stroke(
        rect,
        round(9),
        Stroke::new(1.0, border),
        egui::StrokeKind::Inside,
    );
    if tooltip == tr("Refresh all data") && ui.ctx().data(|d| d.get_temp::<bool>(egui::Id::unique("refreshing")).unwrap_or(false)) {
        let t = ui.input(|i| i.time) as f32;
        paint_spinner(ui.painter(), rect.center(), 8.0, fg, t);
    } else {
        paint_icon(ui.painter(), rect.shrink(11.0), icon, fg, 1.75);
    }
    response.on_hover_text(tooltip).clicked()
}

fn primary_button(ui: &mut egui::Ui, pal: &Palette, icon: Option<Icon>, label: &str) -> bool {
    let start = if icon.is_some() { 34.0 } else { 14.0 };
    let text = ui.painter().layout_no_wrap(label.to_owned(), FontId::proportional(13.5), pal.accent_text);
    let width = (start + text.size().x + 14.0).max(104.0);
    let (rect, response) = ui.allocate_exact_size(Vec2::new(width, 40.0), Sense::click());
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, true, label));
    let id = ui.make_persistent_id(("primary-btn", label, rect.min.x.round() as i32, rect.min.y.round() as i32));
    let hover = animate(ui.ctx(), id, response.hovered(), 0.14);
    if hover > 0.0 && hover < 1.0 {
        ui.ctx().request_repaint();
    }
    let fill = mix_color(pal.accent, pal.accent.linear_multiply(0.88), hover);
    ui.painter().rect_filled(rect, round(9), fill);
    let fg = pal.accent_text;
    let content_y = rect.center().y;
    if let Some(icon) = icon {
        let icon_rect = Rect::from_center_size(Pos2::new(rect.left() + 20.0, content_y), Vec2::splat(15.0));
        paint_icon(ui.painter(), icon_rect, icon, fg, 2.0);
    }
    ui.painter().galley(Pos2::new(rect.left() + start, content_y - text.size().y / 2.0), text, fg);
    response.clicked()
}

fn probe_chip(ui: &mut egui::Ui, pal: &Palette, value: &str, label: &str, active: bool, pending: bool) -> bool {
    let (rect, response) = ui.allocate_exact_size(Vec2::new(ui.available_width(), 28.0), Sense::click());
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, true, label));
    let id = ui.make_persistent_id(("probe-chip", value));
    let hover = animate(ui.ctx(), id, response.hovered(), 0.14);
    let activate = animate(ui.ctx(), id.with("active"), active, 0.18);
    if (hover > 0.0 && hover < 1.0) || (activate > 0.0 && activate < 1.0) {
        ui.ctx().request_repaint();
    }
    let base_fill = mix_color(pal.sidebar, Color32::from_rgb(255, 255, 255), 0.04);
    let fill = mix_color(base_fill, pal.lime, activate);
    let border = mix_color(mix_color(pal.sidebar, Color32::from_rgb(255, 255, 255), 0.10), pal.lime, activate.max(hover * 0.45));
    ui.painter().rect_filled(rect, round(8), fill);
    ui.painter().rect_stroke(
        rect,
        round(8),
        Stroke::new(1.0, border),
        egui::StrokeKind::Inside,
    );
    let fg = if activate > 0.5 { pal.lime_ink } else { mix_color(pal.sidebar_text, Color32::from_rgb(0xec, 0xee, 0xe9), hover) };
    if pending {
        let t = ui.input(|i| i.time) as f32;
        paint_spinner(ui.painter(), Pos2::new(rect.left() + 14.0, rect.center().y), 4.5, pal.lime, t);
    } else {
        ui.painter().circle_filled(
            Pos2::new(rect.left() + 13.0, rect.center().y),
            3.0,
            mix_color(pal.sidebar_muted, fg, 0.5),
        );
    }
    ui.painter().text(
        Pos2::new(rect.left() + 22.0, rect.center().y),
        Align2::LEFT_CENTER,
        label,
        FontId::proportional(13.0),
        fg,
    );
    response.on_hover_text(trf!("Probe only {}", label)).clicked() && !active
}

fn toast_line(ui: &mut egui::Ui, pal: &Palette, icon: Icon, text: &str, color: Color32) {
    egui::Frame::NONE
        .fill(pal.card_alt)
        .stroke(Stroke::new(1.0, pal.border_soft))
        .corner_radius(round(8))
        .inner_margin(egui::Margin::symmetric(10, 5))
        .show(ui, |ui| {
            ui.horizontal(|ui| {
                let (rect, _) = ui.allocate_exact_size(Vec2::splat(14.0), Sense::hover());
                paint_icon(ui.painter(), rect, icon, color, 1.75);
                ui.label(egui::RichText::new(text).size(13.0).color(pal.text));
            });
        });
}

/// A heading of the side menu; `since` shows that its values are being checked.
fn sidebar_heading(ui: &mut egui::Ui, pal: &Palette, text: &str, since: Option<f32>) {
    let (rect, response) = ui.allocate_exact_size(Vec2::new(ui.available_width(), 26.0), Sense::hover());
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Label, true, text));
    let drawn = ui.painter().text(Pos2::new(rect.left() + 10.0, rect.center().y), Align2::LEFT_CENTER, text, FontId::proportional(13.0), pal.sidebar_muted);
    if let Some(elapsed) = since {
        paint_spinner(ui.painter(), Pos2::new(drawn.right() + 14.0, rect.center().y), 5.5, pal.lime, elapsed);
        ui.ctx().request_repaint();
    }
}

fn sidebar_item(ui: &mut egui::Ui, pal: &Palette, height: f32, icon: Icon, label: &str, active: bool, badge: Option<&str>) -> bool {
    let width = ui.available_width();
    let (rect, response) = ui.allocate_exact_size(Vec2::new(width, height), Sense::click());
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, true, label));
    let id = ui.make_persistent_id(("nav-item", label));
    let hover = animate(ui.ctx(), id, response.hovered(), 0.15);
    let activate = animate(ui.ctx(), id.with("active"), active, 0.18);
    if (hover > 0.0 && hover < 1.0) || (activate > 0.0 && activate < 1.0) {
        ui.ctx().request_repaint();
    }
    let hover_fill = mix_color(pal.sidebar, Color32::from_rgb(255, 255, 255), 0.055);
    let active_fill = mix_color(pal.sidebar, pal.lime, 0.11);
    let fill = if activate > 0.0 {
        mix_color(
            mix_color(pal.sidebar, hover_fill, hover),
            active_fill,
            activate,
        )
    } else if hover > 0.0 {
        mix_color(pal.sidebar, hover_fill, hover)
    } else {
        Color32::TRANSPARENT
    };
    ui.painter().rect_filled(rect, round(9), fill);
    if active {
        let marker = Rect::from_min_size(
            rect.min + Vec2::new(0.0, 8.0),
            Vec2::new(3.0, rect.height() - 16.0),
        );
        ui.painter().rect_filled(marker, round(2), pal.lime);
    }
    let active_text = Color32::from_rgb(0xf1, 0xf7, 0xdf);
    let hover_text = Color32::from_rgb(0xec, 0xee, 0xe9);
    let text_color = if active {
        active_text
    } else {
        mix_color(pal.sidebar_text, hover_text, hover)
    };
    let icon_color = if active {
        pal.lime
    } else {
        pal.sidebar_text
    };
    let icon_rect = Rect::from_center_size(Pos2::new(rect.left() + 19.0, rect.center().y), Vec2::splat(17.0));
    paint_icon(ui.painter(), icon_rect, icon, icon_color, 1.75);
    ui.painter().text(
        Pos2::new(rect.left() + 38.0, rect.center().y),
        Align2::LEFT_CENTER,
        label,
        FontId::proportional(13.5),
        text_color,
    );
    if let Some(count) = badge {
        let badge_bg = if active {
            mix_color(pal.sidebar, pal.lime, 0.18)
        } else {
            mix_color(pal.sidebar, Color32::from_rgb(255, 255, 255), 0.08)
        };
        let badge_fg = if active { pal.lime } else { pal.sidebar_text };
        let badge_rect = Rect::from_center_size(
            Pos2::new(rect.right() - 26.0, rect.center().y),
            Vec2::new(32.0, 20.0),
        );
        ui.painter().rect_filled(badge_rect, round(10), badge_bg);
        ui.painter().text(
            badge_rect.center(),
            Align2::CENTER_CENTER,
            count,
            FontId::monospace(13.0),
            badge_fg,
        );
    }
    response.clicked()
}

fn sidebar_status(ui: &mut egui::Ui, pal: &Palette, online: bool, text: &str) {
    let (rect, response) = ui.allocate_exact_size(Vec2::new(ui.available_width(), 24.0), Sense::hover());
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Label, true, text));
    let color = if online { pal.success } else { pal.error };
    // The dot stands under the icons of the menu, the text under its texts.
    let dot = Pos2::new(rect.left() + 19.0, rect.center().y);
    if online {
        ui.painter().circle_filled(dot, 6.0, color.linear_multiply(0.12));
    }
    ui.painter().circle_filled(dot, 3.5, color);
    let room = rect.width() - 38.0;
    let galley = egui::WidgetText::from(egui::RichText::new(text).size(13.0).color(pal.sidebar_muted)).into_galley(ui, Some(egui::TextWrapMode::Truncate), room, egui::TextStyle::Body);
    ui.painter().galley(Pos2::new(rect.left() + 38.0, rect.center().y - galley.size().y / 2.0), galley, pal.sidebar_muted);
}

fn badge(ui: &mut egui::Ui, pal: &Palette, text: &str, fg: Color32, bg: Color32) {
    let _ = pal;
    let galley = ui.painter().layout_no_wrap(text.to_owned(), FontId::proportional(13.0), fg);
    let (rect, _) = ui.allocate_exact_size(Vec2::new(galley.size().x + 29.0, 24.0), Sense::hover());
    ui.painter().rect_filled(rect, round(7), bg);
    ui.painter().circle_filled(Pos2::new(rect.left() + 12.0, rect.center().y), 2.6, fg);
    let place = Rect::from_min_size(Pos2::new(rect.left() + 20.0, rect.center().y - galley.size().y / 2.0), galley.size());
    ui.put(place, egui::Label::new(galley));
}

/// Copying of a text that is drawn as a part of something clickable.
fn copy_menu(response: &egui::Response, text: &str) {
    response.context_menu(|ui| {
        if ui.button(tr("Copy")).clicked() {
            ui.ctx().copy_text(text.to_string());
            ui.close();
        }
    });
}

fn gap(ui: &mut egui::Ui) {
    ui.add_space(gap_size() - ui.spacing().item_spacing.y);
}

fn row_key() -> egui::Id {
    egui::Id::unique("even-row")
}

/// Cards next to each other: equal width, one gap, one height. Rows of one page
/// that share an id share the height too, so the blocks of the page are equal.
fn card_row(ui: &mut egui::Ui, id: impl std::hash::Hash + std::fmt::Debug, count: usize, add: impl FnOnce(&mut [egui::Ui])) {
    let id = ui.make_persistent_id(("card-row", id));
    let pass = ui.ctx().cumulative_pass_nr();
    // (height used now, tallest card seen in this pass, the pass)
    let (mut height, mut seen, of) = ui.ctx().data(|d| d.get_temp::<(f32, f32, u64)>(id)).unwrap_or_default();
    if of != pass {
        (height, seen) = (seen, 0.0);
    }
    ui.ctx().data_mut(|d| d.insert_temp(row_key(), Some((height, 0.0_f32))));
    ui.scope(|ui| {
        let inner = ui.spacing().item_spacing;
        ui.spacing_mut().item_spacing.x = gap_size();
        ui.columns(count, |cols| {
            for col in cols.iter_mut() {
                col.spacing_mut().item_spacing = inner;
            }
            add(cols);
        });
    });
    let tallest = ui.ctx().data_mut(|d| d.remove_temp::<Option<(f32, f32)>>(row_key())).flatten().map_or(0.0, |row| row.1);
    seen = seen.max(look::block_height(tallest));
    ui.ctx().data_mut(|d| d.insert_temp(id, (height, seen, pass)));
    if seen > height + 0.5 {
        ui.ctx().request_repaint();
    }
}

/// The frame every card shares, so their edges and contents line up.
fn card<R>(ui: &mut egui::Ui, pal: &Palette, add: impl FnOnce(&mut egui::Ui) -> R) -> R {
    // Only the outer card belongs to the row, not one drawn inside it.
    let row = ui.ctx().data_mut(|d| d.remove_temp::<Option<(f32, f32)>>(row_key())).flatten();
    let result = egui::Frame::NONE
        .fill(pal.card)
        .stroke(Stroke::new(1.0, pal.border))
        .corner_radius(round(14))
        .inner_margin(look::card_margin())
        .show(ui, |ui| {
            ui.set_width(ui.available_width());
            let result = add(ui);
            let natural = ui.min_rect().height();
            if let Some((height, _)) = row {
                ui.expand_to_include_y(ui.min_rect().top() + height);
            }
            (result, natural)
        })
        .inner;
    if let Some((height, tallest)) = row {
        ui.ctx().data_mut(|d| d.insert_temp(row_key(), Some((height, tallest.max(result.1)))));
    }
    result.0
}

fn panel<R>(ui: &mut egui::Ui, pal: &Palette, title: &str, subtitle: &str, add: impl FnOnce(&mut egui::Ui) -> R) -> R {
    card(ui, pal, |ui| {
        ui.vertical(|ui| {
            ui.spacing_mut().item_spacing.y = 3.0;
            ui.add(egui::Label::new(egui::RichText::new(title).strong().size(15.0).color(pal.text)).truncate());
            if !subtitle.is_empty() {
                ui.label(egui::RichText::new(subtitle).size(13.0).color(pal.muted));
            }
        });
        ui.add_space(6.0);
        add(ui)
    })
}

/// The headings of a table. The last column takes the rest of the card, so the
/// striped rows end where the card does.
fn table_header(ui: &mut egui::Ui, pal: &Palette, headers: &[&str]) {
    for (index, header) in headers.iter().enumerate() {
        let text = egui::RichText::new(*header).size(13.0).strong().color(pal.muted);
        if index + 1 == headers.len() {
            fill_cell(ui, |ui| ui.label(text));
        } else {
            ui.label(text);
        }
    }
    ui.end_row();
}

fn fill_cell<R>(ui: &mut egui::Ui, add: impl FnOnce(&mut egui::Ui) -> R) {
    ui.horizontal(|ui| {
        ui.set_min_width(ui.available_width());
        add(ui);
    });
}

fn notice(ui: &mut egui::Ui, pal: &Palette, text: &str) {
    egui::Frame::NONE
        .fill(pal.card)
        .stroke(Stroke::new(1.0, pal.border))
        .corner_radius(round(10))
        .inner_margin(egui::Margin::symmetric(14, 10))
        .show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.horizontal(|ui| {
                let (rect, _) = ui.allocate_exact_size(Vec2::splat(16.0), Sense::hover());
                let color = if pal.dark { pal.lime } else { pal.accent };
                paint_icon(ui.painter(), rect, Icon::Info, color, 1.75);
                ui.add(egui::Label::new(egui::RichText::new(text).size(13.0).color(pal.text)).wrap());
            });
        });
}

fn kpi_card(ui: &mut egui::Ui, pal: &Palette, label: &str, value: &str, unit: &str, sub: &str) {
    card(ui, pal, |ui| {
        ui.spacing_mut().item_spacing.y = 3.0;
        ui.label(egui::RichText::new(label).size(13.0).strong().color(pal.muted));
        ui.horizontal(|ui| {
            ui.label(display_text(value, 30.0).strong().color(pal.text));
            if !unit.is_empty() {
                ui.label(egui::RichText::new(unit).size(13.0).color(pal.muted));
            }
        });
        ui.add(egui::Label::new(egui::RichText::new(if sub.is_empty() { " " } else { sub }).size(13.0).color(pal.muted)).truncate());
    });
}

fn empty_state(ui: &mut egui::Ui, pal: &Palette, text: &str) {
    egui::Frame::NONE
        .fill(pal.card_alt)
        .corner_radius(round(10))
        .inner_margin(egui::Margin::symmetric(14, 16))
        .show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.horizontal(|ui| {
                let (rect, _) = ui.allocate_exact_size(Vec2::splat(22.0), Sense::hover());
                paint_icon(ui.painter(), rect, Icon::Layers, pal.muted, 1.75);
                ui.label(egui::RichText::new(text).size(13.0).color(pal.muted));
            });
        });
}

fn status_pill(ui: &mut egui::Ui, pal: &Palette, status: &str) {
    let (fg, bg) = match status {
        "success" | "measured" => (pal.success, pal.success_bg),
        "failed" => (pal.error, pal.error_bg),
        "running" => (pal.accent, pal.card_alt),
        "not_measured" | "interrupted" => (pal.warn, pal.warn_bg),
        _ => (pal.muted, pal.card_alt),
    };
    badge(ui, pal, &tr_any(status), fg, bg);
}

fn score_pill(ui: &mut egui::Ui, pal: &Palette, score: Option<f64>) {
    match score {
        Some(value) => {
            let (fg, bg) = if value >= 99.9 {
                (pal.success, pal.success_bg)
            } else if value > 0.0 {
                (pal.warn, pal.warn_bg)
            } else {
                (pal.error, pal.error_bg)
            };
            badge(ui, pal, &format!("{value:.1}"), fg, bg);
        }
        None => badge(ui, pal, "—", pal.muted, pal.card_alt),
    }
}

fn fmt_context(context: Option<i64>) -> String {
    match context {
        Some(value) if value > 0 => {
            if value >= 1024 {
                format!("{}K", value / 1024)
            } else {
                value.to_string()
            }
        }
        _ => "—".into(),
    }
}

fn normalize_optimize_status(raw: &str) -> String {
    match raw.to_ascii_lowercase().as_str() {
        "success" => "success".into(),
        "running" | "resumed" | "pending" => "running".into(),
        "failed" | "error" | "cancelled" | "canceled" => "failed".into(),
        _ => "completed".into(),
    }
}

fn normalize_sandbox_status(raw: &str, run: &Value) -> String {
    match raw.to_ascii_lowercase().as_str() {
        "measured" => match run.get("final_success").and_then(Value::as_bool) {
            Some(true) => "success".into(),
            Some(false) => "failed".into(),
            None => "completed".into(),
        },
        "cancelled" | "canceled" => "interrupted".into(),
        "running" | "pending" | "resumed" => "running".into(),
        "" => "unknown".into(),
        other => other.to_string(),
    }
}

fn line_chart(ui: &mut egui::Ui, pal: &Palette, points: &[f64], height: f32) {
    let (response, painter) = ui.allocate_painter(Vec2::new(ui.available_width(), height), Sense::hover());
    let rect = response.rect;
    painter.rect_filled(rect, round(10), pal.card_alt);
    for step in 0..=4 {
        let y = rect.top() + rect.height() * step as f32 / 4.0;
        painter.line_segment([egui::pos2(rect.left(), y), egui::pos2(rect.right(), y)], Stroke::new(1.0, pal.border_soft));
    }
    if points.len() < 2 {
        painter.text(rect.center(), Align2::CENTER_CENTER, tr("No scored runs yet"), FontId::proportional(13.0), pal.muted);
        return;
    }
    let progress = ui.ctx().animate_value_with_time(ui.scope_id().with("line-chart-in"), 1.0, if motion_reduced(ui.ctx()) { 0.0 } else { 0.45 });
    if progress < 1.0 {
        ui.ctx().request_repaint();
    }
    let max = 100.0_f64;
    let pts: Vec<egui::Pos2> = points
        .iter()
        .enumerate()
        .map(|(index, value)| {
            let x = rect.left() + 10.0 + (rect.width() - 20.0) * index as f32 / (points.len() - 1) as f32;
            let target_y = rect.bottom() - 10.0 - ((value.clamp(0.0, max) / max) as f32) * (rect.height() - 20.0);
            let y = rect.bottom() - 10.0 - (rect.bottom() - 10.0 - target_y) * progress;
            egui::pos2(x, y)
        })
        .collect();
    // area fill under the line (per-segment trapezoids stay convex)
    let fill = Color32::from_rgba_unmultiplied(pal.accent.r(), pal.accent.g(), pal.accent.b(), 28);
    let baseline = rect.bottom() - 10.0;
    for window in pts.windows(2) {
        let quad = vec![
            window[0],
            window[1],
            egui::pos2(window[1].x, baseline),
            egui::pos2(window[0].x, baseline),
        ];
        painter.add(egui::Shape::convex_polygon(quad, fill, Stroke::NONE));
    }
    painter.add(egui::Shape::line(pts.clone(), Stroke::new(2.2, pal.accent)));
    for point in pts {
        painter.circle_filled(point, 3.2, pal.card);
        painter.circle_stroke(point, 3.2, Stroke::new(1.8, pal.accent));
    }
}

/// A row of buttons of which one is chosen.
fn choices<T: Copy + PartialEq>(ui: &mut egui::Ui, pal: &Palette, title: &str, value: &mut T, options: &[(T, &str)]) {
    ui.label(egui::RichText::new(title).size(13.0).color(pal.muted));
    ui.horizontal_wrapped(|ui| {
        for (option, label) in options {
            let active = *value == *option;
            let button = egui::Button::new(
                egui::RichText::new(*label).strong().size(13.0).color(if active { pal.accent_text } else { pal.text }),
            )
            .fill(if active { pal.accent } else { pal.card })
            .stroke(Stroke::new(1.0, if active { pal.accent } else { pal.border }));
            let response = ui.add(button);
            response.widget_info(|| egui::WidgetInfo::selected(egui::Role::Button, true, active, *label));
            if response.clicked() {
                *value = *option;
            }
        }
    });
    ui.add_space(6.0);
}

fn about_row(ui: &mut egui::Ui, pal: &Palette, label: &str, value: &str) {
    ui.horizontal(|ui| {
        ui.label(egui::RichText::new(label).size(13.0).color(pal.muted));
        ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
            ui.label(egui::RichText::new(value).size(13.0).strong().color(pal.text));
        });
    });
}

fn form_grid(ui: &mut egui::Ui, _columns: usize, mut add: impl FnMut(&mut egui::Ui)) {
    add(ui);
}

/// Copy and paste with the mouse, as in every other program.
fn clipboard_menu(field: &egui::Response, secret: bool) {
    field.context_menu(|ui| {
        let mut send = |label: &str, command: egui::ViewportCommand| {
            if ui.button(label).clicked() {
                field.request_focus();
                ui.ctx().send_viewport_cmd(command);
                ui.close();
            }
        };
        send(tr("Paste"), egui::ViewportCommand::RequestPaste);
        if !secret {
            send(tr("Copy"), egui::ViewportCommand::RequestCopy);
            send(tr("Cut"), egui::ViewportCommand::RequestCut);
        }
    });
}

fn field(ui: &mut egui::Ui, label: &str, value: &mut String) {
    ui.vertical(|ui| {
        let name = ui.label(egui::RichText::new(label).size(13.0)).id;
        let field = ui.add(egui::TextEdit::singleline(value).desired_width(f32::INFINITY)).labelled_by(name);
        clipboard_menu(&field, false);
    });
}

/// A key is typed hidden and never shown again once it is saved. Before that
/// it can be shown, and its length tells whether all of it was pasted.
fn secret_field(ui: &mut egui::Ui, label: &str, value: &mut String, saved: bool) {
    ui.vertical(|ui| {
        let name = ui.label(egui::RichText::new(label).size(13.0)).id;
        let hint = if saved { tr("A key is saved. Type a new one to replace it.") } else { tr("Not set") };
        let shown_id = ui.make_persistent_id(("show-secret", label));
        let mut shown = ui.data(|data| data.get_temp::<bool>(shown_id).unwrap_or(false));
        ui.horizontal(|ui| {
            let width = (ui.available_width() - 190.0).max(120.0);
            let field = ui.add(egui::TextEdit::singleline(value).password(!shown).hint_text(hint).desired_width(width)).labelled_by(name);
            clipboard_menu(&field, true);
            if ui.button(tr("Paste")).clicked() {
                field.request_focus();
                ui.ctx().send_viewport_cmd(egui::ViewportCommand::RequestPaste);
            }
            if ui.add_enabled(!value.is_empty(), egui::Button::new(if shown { tr("Hide") } else { tr("Show") })).clicked() {
                shown = !shown;
                ui.data_mut(|data| data.insert_temp(shown_id, shown));
            }
        });
        // Keys never have spaces at their ends; copying from a page often adds one.
        if value.trim().len() != value.len() {
            *value = value.trim().to_string();
        }
        if !value.is_empty() {
            ui.label(egui::RichText::new(trf!("{} characters, not saved yet", value.chars().count())).size(13.0));
        }
    });
}

fn profile_combo(ui: &mut egui::Ui, label: &str, value: &mut String, options: &[&str]) {
    ui.vertical(|ui| {
        ui.label(egui::RichText::new(label).size(13.0));
        search::named_combo(ui, "default-profile", label, &profile_label(value), |ui| {
            for option in options {
                ui.selectable_value(value, (*option).to_string(), profile_label(option));
            }
        });
    });
}

fn table_models(ui: &mut egui::Ui, pal: &Palette, rows: &[&Value], builtin: bool) {
    egui::Grid::new(format!("mtp_{builtin}")).num_columns(5).min_col_width(column_width(ui, 5, 480.0, 12.0)).striped(true).spacing([12.0, 5.0]).show(ui, |ui| {
        table_header(ui, pal, &[tr("Model"), "MTP", tr("Tested"), tr("Speedup"), tr("Recommendation")]);
        for row in rows {
            ui.label(egui::RichText::new(truncate(Some(jstr(row, "name")).filter(|name| !name.is_empty()).unwrap_or(jstr(row, "model")), 56)).strong().size(13.0));
            ui.label(tr_any(jstr(row, "mtp")));
            ui.label(tr_any(jstr(row, "tested")));
            ui.label(fmt_num(jf(row, "speedup"), 2));
            ui.label(egui::RichText::new(truncate(&tr_any(jstr(row, "recommendation")), 30)).size(13.0).color(pal.muted));
            ui.end_row();
        }
    });
}

/// Open the native window. Blocks until it is closed.
pub fn run() -> eframe::Result<()> {
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_inner_size([1440.0, 900.0])
            .with_min_inner_size([980.0, 640.0])
            .with_title("LLMOptimiser")
            .with_app_id("llmoptimiser")
            .with_icon(
                eframe::icon_data::from_png_bytes(include_bytes!("../../assets/llmoptimiser.png")).unwrap_or_default(),
            ),
        ..Default::default()
    };
    eframe::run_native(
        "LLMOptimiser",
        options,
        Box::new(move |cc| {
            install_fonts(&cc.egui_ctx);
            let pal = Palette::new(false);
            apply_theme(&cc.egui_ctx, &pal);
            let mut app = NativeApp::new();
            app.start_engine();
            Ok(Box::new(app))
        }),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    fn saved() -> Value {
        json!({
            "lm_studio_url": "http://127.0.0.1:1234", "web_port": 8080, "timeout_seconds": 300,
            "default_profile": "balanced", "gpu_vram_gb": 12.0, "unsloth_api_key_set": true
        })
    }

    fn app() -> NativeApp {
        let mut app = NativeApp::new();
        app.apply_part("settings", Ok(saved()));
        app
    }

    #[test]
    fn a_refresh_keeps_unsaved_edits() {
        let mut app = app();
        assert!(!app.unsaved());
        app.form.timeout_seconds = "600".into();
        app.apply_part("settings", Ok(saved()));
        assert_eq!(app.form.timeout_seconds, "600");
        assert!(app.unsaved());
    }

    #[test]
    fn a_refresh_shows_values_changed_elsewhere() {
        let mut app = app();
        let mut other = saved();
        other["timeout_seconds"] = json!(450);
        app.apply_part("settings", Ok(other));
        assert_eq!(app.form.timeout_seconds, "450");
        assert!(!app.unsaved());
    }

    #[test]
    fn results_are_shown_before_the_slowest_answer() {
        let mut app = NativeApp::new();
        app.refreshing = true;
        app.refresh_waiting = PARTS.len();
        app.view = View::Results;
        assert!(app.page_loading());
        app.apply_part("runs", Ok(json!({ "runs": [] })));
        app.apply_part("sandbox", Ok(json!({ "runs": [{ "run_id": "a", "model": "m", "task": "email_write", "status": "measured" }] })));
        assert!(app.refreshing && !app.page_loading());
        assert_eq!(app.all_runs().len(), 1);
        // A later refresh in which the program does not answer keeps the results.
        app.apply_part("sandbox", Err("no answer".into()));
        assert_eq!(app.all_runs().len(), 1);
    }

    #[test]
    fn only_changed_fields_are_sent_and_numbers_are_checked() {
        let mut app = app();
        app.form.timeout_seconds = "600".into();
        app.form.gpu_vram_gb = String::new();
        assert_eq!(app.changed_settings().unwrap(), json!({ "timeout_seconds": 600, "gpu_vram_gb": null }));
        app.form.web_port = "80a".into();
        assert!(app.changed_settings().unwrap_err().contains("Port"));
    }

    #[test]
    fn a_failed_save_keeps_the_edits_and_a_saved_key_is_forgotten() {
        let mut app = app();
        app.form.unsloth_api_key = "test-key".into();
        app.settings_saved(app.form.clone(), Err("refused".into()));
        assert!(app.unsaved());
        assert_eq!(app.settings_error, "refused");
        app.settings_saved(app.form.clone(), Ok(Value::Null));
        assert!(!app.unsaved());
        assert!(app.form.unsloth_api_key.is_empty());
    }

    #[test]
    fn validation_errors_become_one_sentence() {
        let answer = json!({"detail": [{"loc": ["body", "web_port"], "msg": "Input should be greater"}]});
        assert_eq!(refusal(&answer).unwrap(), "web port: Input should be greater");
        assert_eq!(refusal(&json!({"message": "ok"})), None);
    }

    #[test]
    fn times_are_comparable_with_iso_texts() {
        assert_eq!(iso_time(0), "1970-01-01T00:00:00");
        assert_eq!(iso_time(1_709_210_096), "2024-02-29T12:34:56");
    }

    /// All texts and names a screen reader would find, which includes every label.
    fn shown_texts(root: egui_kittest::Node<'_>) -> Vec<String> {
        use egui_kittest::kittest::NodeT;
        root.children_recursive()
            .flat_map(|node| [node.accesskit_node().label(), node.accesskit_node().value()])
            .flatten()
            .collect()
    }

    /// A text that has a different Slovak must not be on the page in English.
    fn refuse_english(page: &str, texts: &[String]) {
        assert!(texts.len() > 5, "{page}: no texts were found");
        let left: Vec<&String> = texts
            .iter()
            .filter(|text| i18n::dictionary().get(*text).is_some_and(|slovak| slovak != *text))
            .collect();
        assert!(left.is_empty(), "{page} still shows English: {left:?}");
    }

    fn contrast(a: Color32, b: Color32) -> f64 {
        let light = |color: Color32| {
            let part = |value: u8| {
                let v = f64::from(value) / 255.0;
                if v <= 0.040_45 { v / 12.92 } else { ((v + 0.055) / 1.055).powf(2.4) }
            };
            0.2126 * part(color.r()) + 0.7152 * part(color.g()) + 0.0722 * part(color.b())
        };
        let (x, y) = (light(a) + 0.05, light(b) + 0.05);
        x.max(y) / x.min(y)
    }

    /// WCAG 2.2 AA: text needs 4.5 : 1, parts of controls and charts 3 : 1.
    #[test]
    fn colours_have_enough_contrast() {
        let mut problems = Vec::new();
        for (colours, dark) in look::Colours::ALL.into_iter().flat_map(|colours| [(colours, false), (colours, true)]) {
            let p = colours.palette(dark);
            let text = [
                ("text/bg", p.text, p.bg), ("text/card", p.text, p.card), ("text/card_alt", p.text, p.card_alt),
                ("text/input", p.text, p.input_bg), ("muted/bg", p.muted, p.bg), ("muted/card", p.muted, p.card),
                ("muted/card_alt", p.muted, p.card_alt), ("muted/input", p.muted, p.input_bg),
                ("accent/bg", p.accent, p.bg), ("accent/card", p.accent, p.card), ("accent/card_alt", p.accent, p.card_alt),
                ("accent_text/accent", p.accent_text, p.accent), ("lime_ink/lime", p.lime_ink, p.lime),
                ("sidebar_text", p.sidebar_text, p.sidebar), ("sidebar_muted", p.sidebar_muted, p.sidebar),
                ("text/strongest field", p.text, ratings::heat_color(&p, 100.0)), ("success/bg", p.success, p.bg), ("success/card", p.success, p.card), ("success/success_bg", p.success, p.success_bg),
                ("error/bg", p.error, p.bg), ("error/card", p.error, p.card), ("error/error_bg", p.error, p.error_bg),
                ("warn/card", p.warn, p.card), ("warn/warn_bg", p.warn, p.warn_bg), ("toast", p.bg, p.text),
            ];
            let parts = [("icon in the guide", p.card, p.success)];
            for (name, a, b) in text {
                if contrast(a, b) < 4.5 {
                    problems.push(format!("{colours:?} dark={dark} {name}: {:.2}", contrast(a, b)));
                }
            }
            for (name, a, b) in parts {
                if contrast(a, b) < 3.0 {
                    problems.push(format!("{colours:?} dark={dark} {name}: {:.2}", contrast(a, b)));
                }
            }
        }
        assert!(problems.is_empty(), "{}", problems.join("\n"));
    }

    /// A pasted key once ended after three characters.
    #[test]
    fn a_long_key_is_pasted_whole() {
        use egui_kittest::kittest::Queryable;
        let mut harness = egui_kittest::Harness::builder().build_ui_state(
            |ui, value: &mut String| secret_field(ui, "Key", value, false),
            String::new(),
        );
        harness.get_by_label("Key").focus();
        harness.run();
        let key = format!("test-{}", "aB3_".repeat(60));
        harness.event(egui::Event::Paste(key.clone()));
        harness.run();
        assert_eq!(*harness.state(), key);
    }

    #[test]
    fn choices_survive_a_restart() {
        let prefs = Prefs { scale: 1.25, dark: Some(true), lang: Some(Lang::Sk), reduced_motion: Some(true), guide: Some(false), updates: Some(false), look: Look { equal: false, ..Look::default() } };
        assert_eq!(Prefs::parse(&prefs.to_json().to_string()), prefs);
        // A file of an older version, or a broken one, means "like the system".
        assert_eq!(Prefs::parse(r#"{"scale":1.1,"dark":null}"#).lang, None);
        assert_eq!(Prefs::parse("broken").reduced_motion, None);
    }

    /// Draws every page with invented data. Set `SCREENSHOTS` to a folder to
    /// keep the pictures.
    fn draw_every_page(dark: bool, lang: Lang) {
        let folder = std::env::var_os("SCREENSHOTS").map(std::path::PathBuf::from);
        let mut harness = egui_kittest::Harness::builder()
            .with_size([1440.0, 900.0])
            .build_eframe(|cc| {
                install_fonts(&cc.egui_ctx);
                let mut app = NativeApp::new();
                app.theme = Some(dark);
                app.ui_scale = 1.0;
                app.lang = Some(lang);
                app.guide = None;
                app.reduced_motion = Some(dark);
                app.keep_prefs();
                app
            });
        let keep = |harness: &mut egui_kittest::Harness<NativeApp>, name: String| {
            harness.run_steps(30);
            if lang == Lang::Sk {
                refuse_english(&name, &shown_texts(harness.root()));
            }
            if let Some(folder) = &folder {
                let image = harness.render().expect("render");
                image.save(folder.join(format!("{name}-{}{}.png", if dark { "dark" } else { "light" }, if lang == Lang::En { String::new() } else { format!("-{}", lang.code()) }))).expect("save");
            }
        };
        keep(&mut harness, "starting".into());
        harness.state_mut().engine = EngineState::Failed("The engine is missing. Download the complete package again.".into());
        keep(&mut harness, "failed".into());
        let state = harness.state_mut();
        state.apply_part("settings", Ok(saved()));
        state.models = ["demo-model-8b", "example-coder-4b", "sample-vision-12b"]
            .map(|name| json!({"id": format!("example/{name}"), "quantization": "Q4_K_M", "type": "llm"}))
            .to_vec();
        state.status = json!({
            "lm_studio": {"connected": true, "provider": "lm-studio", "url": "http://127.0.0.1:1234"},
            "hardware": {"cpu_name": "Example CPU", "cpu_cores_physical": 8, "cpu_cores_logical": 16,
                "total_ram_gb": 32.0, "mem_free_gb": 18.5, "disk_total_gb": 1000, "disk_free_gb": 420,
                "gpus": [{"name": "Example GPU", "vram_gb": 12.0, "driver_version": "1.0"}]}
        });
        state.sandbox_runs = (0..18)
            .map(|i| json!({
                "run_id": format!("demo-{i}"), "model": format!("example/{}", ["demo-model-8b", "example-coder-4b", "sample-vision-12b"][i % 3]),
                "task": (["company_website", "cad_mounting_plate", "research_summary"][i % 3]),
                "status": "measured", "final_success": i % 5 != 0, "final_score": 0.62 + (i * 7 % 18) as f64 / 50.0,
                "generation_tok_s": 24.0 + (i % 3) as f64 * 17.0 + i as f64 / 3.0, "prefill_tok_s": 410.0 + i as f64 * 9.0,
                "duration_s": 38.0 + i as f64 * 4.0, "settings": {"context_length": 8192},
                "ts": iso_time(1_780_000_000 + i as i64 * 40_000)
            }))
            .collect();
        // Port 9 is never contacted: drawing alone sends no request.
        state.port = Some(9);
        state.results.hold();
        let (rated, compared) = rating_answers();
        state.ratings.compared = ["demo-model-8b", "example-coder-4b"].map(|name| format!("example/{name}")).to_vec();
        state.ratings.show(rated, compared);
        for (index, view) in View::ALL.into_iter().enumerate() {
            harness.state_mut().view = view;
            harness.state_mut().view_started = Instant::now() - Duration::from_secs(1);
            keep(&mut harness, format!("page-{index:02}"));
        }
        // The programs a model can work in, and an update that waits.
        let state = harness.state_mut();
        state.connections.list = ["connected", "not_connected", "restart", "starting", "missing"]
            .iter()
            .map(|state| json!({"id": "blender", "name": "Blender", "state": state, "website": "https://www.blender.org/"}))
            .chain([json!({"id": "fusion", "name": "Autodesk Fusion", "state": "not_connected"}), json!({"id": "shapr3d", "name": "Shapr3D", "state": "planned"})])
            .collect();
        state.view = View::Settings;
        state.settings_tab = 3;
        state.temp_files = json!({"bytes": 83_000_000, "items": 6, "busy": false});
        keep(&mut harness, "temporary-files".into());
        let state = harness.state_mut();
        state.settings_tab = 4;
        state.connections.hold();
        state.components = json!({"components": [
            {"id": "uv", "name": "uv", "purpose": "Runs CAD tasks and installs MCP for Blender", "installed": true, "version": "0.9.0", "can_install": true},
            {"id": "blender-mcp", "name": "MCP for Blender", "purpose": "Runs CAD tasks and installs MCP for Blender", "installed": true, "damaged": true, "version": "2.5.2", "can_install": true},
        ]});
        keep(&mut harness, "connections".into());
        harness.state_mut().update_waits = Some(Release { version: "9.0.0".into(), notes: String::new(), page: String::new(), archive_url: String::new(), checksum_url: String::new() });
        keep(&mut harness, "update-question".into());
        harness.state_mut().update_waits = None;
        // Everything that is kept about one run, and a test that is being written.
        harness.state_mut().view = View::Results;
        let id = harness.state().all_runs()[0].id.clone();
        let detail = json!({
            "files_kept": true,
            "files": [{"name": "email.txt", "path": "email_write/1/email.txt", "size": 1800, "kind": "text", "opens": "app"},
                {"name": "model_output.txt", "path": "email_write/1/model_output.txt", "size": 2100, "kind": "text"}],
            "output": [{"attempt": 0, "text": "Subject: Notes from Tuesday\n\nHello,\n\nthank you for the meeting. Here is what we agreed on:\n\n1. The draft is ready by Friday.\n2. The numbers are checked twice.\n"},
                {"attempt": 1, "text": "Subject: Notes from Tuesday\n\nHello,\n\nthank you for the meeting."}],
            "thinking": [{"attempt": 0, "text": "The reader wants a short message with the three points in the order of the notes."}],
            "attempts": [{"score": 0.7, "generation_tok_s": 40.1, "duration_s": 21.0, "failing_checks": ["has_subject"]},
                {"score": 1.0, "generation_tok_s": 41.3, "duration_s": 17.0, "failing_checks": []}],
            "usage": {"input": 812, "thinking": 1960, "output": 431, "input_s": 1.4, "thinking_s": 48.9, "output_s": 10.7, "estimated": true},
            "checks": [{"name": "has_subject", "passed": false, "critical": true, "points": 30,
                "reasons": [{"text": "The length is {} mm instead of {} mm.", "args": ["168.46", "160"]}]}, {"name": "old_check", "passed": false}, {"name": "mentions_all_points", "passed": true, "critical": false}]
        });
        harness.state_mut().results.details.insert(id.clone(), Arc::new(Ok(detail)));
        harness.state_mut().results.select(id);
        for tab in [results::Tab::Output, results::Tab::Thinking, results::Tab::Checks, results::Tab::Specs, results::Tab::Prompt, results::Tab::Files] {
            harness.state_mut().results.tab = tab;
            keep(&mut harness, format!("results-{}", tab as u8));
        }
        let state = harness.state_mut();
        state.results.tab = results::Tab::Output;
        state.results.live = vec![json!({"job_id": "j1", "task": "email_write", "model": "example/demo-model-8b", "status": "running", "phase": "generating",
            "attempt": 0, "elapsed_s": 14.2, "pieces": 412, "approx_tok_s": 38.5, "output": "Subject: Notes from Tuesday\n\nHello,\n\nthank you", "thinking": "Three points, short."})];
        state.results.select("live:j1".into());
        keep(&mut harness, "results-live".into());
        harness.state_mut().results.live.clear();
        harness.state_mut().results.selected = None;
        let state = harness.state_mut();
        state.view = View::Search;
        state.search_run = Search::default();
        state.search_refreshed();
        state.search_run.run_id = Some("demo-run".into());
        state.search_run.hold();
        state.search_run.progress = json!({"stage": "context_speed", "progress": 42, "configs_tested": 11, "configs_total": 26,
            "configs_passed": 8, "configs_failed": 2, "configs_oom": 1, "current_speed": 46.2, "elapsed_s": 1260});
        keep(&mut harness, "search-running".into());
        let state = harness.state_mut();
        state.search_run.run_id = None;
        state.search_run.result = json!({"id": "demo-run", "status": "success", "stage": "complete", "profile": "balanced",
            "model": {"id": "example/demo-model-8b"}, "has_validated_winner": true, "best_gen_tok_s": 51.3, "best_quality": 0.98,
            "best_context_length": 16384, "duration_seconds": 1900.0});
        keep(&mut harness, "search-result".into());
        harness.state_mut().new_run_open = true;
        keep(&mut harness, "new-run".into());
        harness.state_mut().new_run_open = false;
        harness.state_mut().view = View::Models;
        for count in [0, 4] {
            harness.state_mut().look.models = count;
            keep(&mut harness, format!("models-{count}"));
        }
        harness.state_mut().cleanup_choose("gone", "all");
        harness.state_mut().cleanup_message(cleanup::CleanupMsg::Models(Ok(json!({"models": [
            {"model": "example/demo-model-8b", "installed": false}, {"model": "example/example-coder-4b", "installed": true}], "silent": ["Ollama"]}))));
        keep(&mut harness, "delete".into());
        harness.state_mut().cleanup.open = false;
        harness.state_mut().view = View::Overview;
        harness.state_mut().guide = Some(true);
        keep(&mut harness, "guide".into());
        harness.state_mut().view = View::Settings;
        harness.state_mut().form.timeout_seconds = "600".into();
        for tab in 0..6 {
            harness.state_mut().settings_tab = tab;
            keep(&mut harness, format!("settings-{tab}"));
        }
    }

    /// What the engine answers for three invented models.
    fn rating_answers() -> (Value, Value) {
        let model = |name: &str, score: f64, speed: f64, time: f64| {
            json!({"model": format!("example/{name}"), "score": score, "first_score": score - 9.0, "passed": score - 4.0, "speed": speed,
                "prompt_speed": speed * 14.0, "time_s": time, "input": 900, "thinking": 2100, "output": 1400, "estimated": true, "tests": 9, "runs": 12, "wins": 3,
                "areas": [{"area": "web", "score": score, "tests": 3}, {"area": "writing", "score": 96.0, "tests": 3}, {"area": "cad", "score": score - 40.0, "tests": 3}],
                "strong": [{"area": "writing", "score": 96.0, "tests": 3}], "weak": [{"area": "cad", "score": score - 40.0, "tests": 3}], "untested": ["security", "vision"]})
        };
        let models = [model("demo-model-8b", 93.0, 41.0, 74.0), model("example-coder-4b", 88.0, 96.0, 31.0), model("sample-vision-12b", 71.0, 27.0, 128.0)];
        let tasks = json!([{"task": "company_website", "area": "web"}, {"task": "cad_mounting_plate", "area": "cad"}, {"task": "research_summary", "area": "research"}]);
        let rated = json!({"models": models, "cells": [], "all_models": ["example/demo-model-8b", "example/example-coder-4b", "example/sample-vision-12b"], "all_tasks": tasks});
        let cell = |name: &str, score: f64, time: f64| json!({"model": format!("example/{name}"), "score": score, "time_s": time, "run_id": "demo-1"});
        let test = |task: &str, a: f64, b: f64| {
            let winner = if a > b { "example/demo-model-8b" } else { "example/example-coder-4b" };
            json!({"task": task, "area": "web", "winner": winner, "same_rules": true, "results": [cell("demo-model-8b", a, 74.0), cell("example-coder-4b", b, 31.0)]})
        };
        let compared = json!({
            "models": ["example/demo-model-8b", "example/example-coder-4b"], "available": tasks,
            "missing": {"example/demo-model-8b": [], "example/example-coder-4b": ["email_write"]},
            "tests": [test("company_website", 100.0, 92.0), test("cad_mounting_plate", 60.0, 80.0), test("research_summary", 96.0, 95.0)],
            "totals": models[..2],
            "verdict": {"keep": "example/example-coder-4b", "reason": "time", "facts": [
                {"kind": "close", "points": 1.3}, {"kind": "quicker", "model": "example/example-coder-4b", "than": "example/demo-model-8b", "times": 2.4},
                {"kind": "area", "area": "cad", "model": "example/example-coder-4b", "points": 20.0}, {"kind": "thinks_more", "model": "example/demo-model-8b", "tokens": 5200},
                {"kind": "few_tests", "count": 3}, {"kind": "mixed_rules", "count": 1}, {"kind": "better", "model": "example/demo-model-8b", "than": "example/example-coder-4b", "points": 5.0}]}
        });
        (rated, compared)
    }

    /// Dragging over a text and pressing Ctrl+C gives the text.
    #[test]
    fn a_shown_text_can_be_selected_and_copied() {
        for clickable in [false, true] {
            let mut harness = egui_kittest::Harness::builder().with_size([400.0, 200.0]).build_ui(move |ui| {
                let pal = Palette::new(false);
                apply_theme(ui.ctx(), &pal);
                egui::ScrollArea::vertical().show(ui, |ui| {
                    if clickable {
                        badge(ui, &pal, "Copy me please", pal.text, pal.card);
                    } else {
                        about_row(ui, &pal, "Folder", "Copy me please");
                    }
                });
            });
            use egui_kittest::kittest::Queryable;
            let text = harness.get_by_label("Copy me please").rect();
            let (from, to) = (text.left_center() + Vec2::new(1.0, 0.0), text.right_center() - Vec2::new(1.0, 0.0));
            let button = |pos, pressed| egui::Event::PointerButton { pos, button: egui::PointerButton::Primary, pressed, modifiers: egui::Modifiers::NONE };
            for event in [egui::Event::PointerMoved(from), button(from, true), egui::Event::PointerMoved(from.lerp(to, 0.5)), egui::Event::PointerMoved(to), button(to, false)] {
                harness.event(event);
                harness.step();
            }
            harness.event(egui::Event::Copy);
            harness.step();
            let copied = harness.output().platform_output.commands.iter().any(|command| matches!(command, egui::OutputCommand::CopyText(text) if text == "Copy me please"));
            assert!(copied, "badge={clickable}: {:?}", harness.output().platform_output.commands);
        }
    }

    #[test]
    fn a_model_is_named_without_its_owner() {
        assert_eq!(without_owner("mradermacher/dust-research-v1-9b-GGUF"), "dust-research-v1-9b");
        assert_eq!(without_owner("Qwen3 8B"), "Qwen3 8B");
    }

    #[test]
    fn every_page_draws_light() {
        draw_every_page(false, Lang::En);
    }

    #[test]
    fn every_page_draws_dark() {
        draw_every_page(true, Lang::En);
    }

    #[test]
    fn every_page_draws_light_slovak() {
        draw_every_page(false, Lang::Sk);
    }

    #[test]
    fn every_page_draws_dark_slovak() {
        draw_every_page(true, Lang::Sk);
    }

    #[test]
    fn every_page_draws_light_german() {
        draw_every_page(false, Lang::De);
    }

    #[test]
    fn every_page_draws_dark_ukrainian() {
        draw_every_page(true, Lang::Uk);
    }
}
