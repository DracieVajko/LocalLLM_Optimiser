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

mod search;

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
    List,
    Flask,
    Layers,
    Chart,
    Compare,
    Ladder,
    Image,
    Folder,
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
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum View {
    Overview,
    Search,
    Runs,
    Sandbox,
    Models,
    Summaries,
    Compare,
    Ladder,
    Prism,
    Artifacts,
    Cli,
    Mtp,
    Schedule,
    System,
    Settings,
}

impl View {
    const ALL: [View; 15] = [
        View::Overview,
        View::Search,
        View::Runs,
        View::Sandbox,
        View::Models,
        View::Summaries,
        View::Compare,
        View::Ladder,
        View::Prism,
        View::Artifacts,
        View::Cli,
        View::Mtp,
        View::Schedule,
        View::System,
        View::Settings,
    ];

    fn label(self) -> &'static str {
        match self {
            View::Overview => tr("Overview"),
            View::Search => tr("Best settings"),
            View::Runs => tr("Runs"),
            View::Sandbox => tr("Sandbox"),
            View::Models => tr("Models"),
            View::Summaries => tr("Summaries"),
            View::Compare => tr("Compare"),
            View::Ladder => tr("Ladder"),
            View::Prism => tr("Image endpoint"),
            View::Artifacts => tr("Artifacts"),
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
            View::Runs => Icon::List,
            View::Sandbox => Icon::Flask,
            View::Models => Icon::Layers,
            View::Summaries => Icon::Chart,
            View::Compare => Icon::Compare,
            View::Ladder => Icon::Ladder,
            View::Prism => Icon::Image,
            View::Artifacts => Icon::Folder,
            View::Cli => Icon::Terminal,
            View::Mtp => Icon::Cube,
            View::Schedule => Icon::Calendar,
            View::System => Icon::Cpu,
            View::Settings => Icon::Settings,
        }
    }

    fn section(self) -> &'static str {
        match self {
            View::Overview | View::Search | View::Runs | View::Sandbox | View::Models | View::Summaries
            | View::Compare | View::Ladder => tr("WORKSPACE"),
            _ => tr("MACHINE"),
        }
    }

    fn eyebrow(self) -> &'static str {
        match self {
            View::Overview => tr("WORKSPACE"),
            View::Search => tr("OPTIMISATION"),
            View::Runs => tr("HISTORY"),
            View::Sandbox => tr("EXPERIMENTS"),
            View::Models => tr("INVENTORY"),
            View::Summaries => tr("INSIGHTS"),
            View::Compare => tr("COMPARISON"),
            View::Ladder => tr("CONTEXT"),
            View::Prism => tr("MACHINE"),
            View::Artifacts => tr("OUTPUTS"),
            View::Cli => tr("TOOLING"),
            View::Mtp => tr("HARDWARE"),
            View::Schedule => tr("AUTOMATION"),
            View::System => tr("MACHINE"),
            View::Settings => tr("CONFIGURATION"),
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

    fn chart(&self, index: usize) -> Color32 {
        const LIGHT: [Color32; 5] = [
            Color32::from_rgb(0x24, 0x52, 0xe0),
            Color32::from_rgb(0x0c, 0x7c, 0x79),
            Color32::from_rgb(0xc2, 0x74, 0x0c),
            Color32::from_rgb(0xbe, 0x18, 0x5d),
            Color32::from_rgb(0x6d, 0x4b, 0xd8),
        ];
        const DARK: [Color32; 5] = [
            Color32::from_rgb(0xa9, 0xc1, 0xff),
            Color32::from_rgb(0x2d, 0xd4, 0xbf),
            Color32::from_rgb(0xfb, 0xbf, 0x24),
            Color32::from_rgb(0xfb, 0x71, 0x85),
            Color32::from_rgb(0xc4, 0xb5, 0xfd),
        ];
        if self.dark {
            DARK[index % DARK.len()]
        } else {
            LIGHT[index % LIGHT.len()]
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
        visuals.window_corner_radius = egui::CornerRadius::same(16);
        for widget in [
            &mut visuals.widgets.inactive,
            &mut visuals.widgets.hovered,
            &mut visuals.widgets.active,
            &mut visuals.widgets.open,
        ] {
            widget.corner_radius = egui::CornerRadius::same(9);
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
        style.spacing.item_spacing = egui::vec2(10.0, 7.0);
        style.spacing.button_padding = egui::vec2(13.0, 7.0);
        style.spacing.interact_size.y = 34.0;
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

fn fmt_ms(value: Option<f64>) -> String {
    match value {
        Some(v) if v.is_finite() => {
            if v >= 1000.0 {
                format!("{:.2} s", v / 1000.0)
            } else {
                format!("{v:.0} ms")
            }
        }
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

fn model_short(id: &str) -> String {
    let id = id.rsplit('/').next().unwrap_or(id);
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
    prefill_tps: Option<f64>,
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
    agent: ureq::Agent,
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
    lang: Option<Lang>,
    reduced_motion: Option<bool>,
    guide: Option<bool>,
    saved_prefs: Prefs,
    search_run: Search,
    version: String,
    refreshing: bool,
    probe_pending: Option<String>,
    probe_started: Option<Instant>,
    probe_refreshing: bool,
    settings_saving: bool,
    prism_running: Option<String>,
    toast: Option<(String, Instant)>,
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
    update: UpdateState,
    components: Value,
    components_busy: bool,
    component_paths: std::collections::HashMap<String, String>,
    search: String,
    model_filter: String,
    status_filter: String,
    range_filter: String,
    sort_filter: String,
    sandbox_model_filter: String,
    sandbox_by_test: bool,
    settings_tab: usize,
    run_detail: Option<Value>,
    sandbox_detail: Option<Value>,
    model_detail: Option<String>,
    model_detail_data: Option<Value>,
    compare_a: Option<String>,
    compare_b: Option<String>,
    new_run_open: bool,
    new_run_model: String,
    new_run_task: String,
    new_run_reasoning: String,
    new_run_message: String,
    expanded_models: HashSet<String>,
}

struct RefreshData {
    version: String,
    models: Vec<Value>,
    runs: Vec<Value>,
    sandbox_runs: Vec<Value>,
    status: Value,
    stats: Value,
    loaded: Value,
    settings: Value,
    prism: Value,
    prism_outputs: Vec<Value>,
    mtp_models: Vec<Value>,
    schedule_jobs: Vec<Value>,
    schedule_quiet: Value,
    ladder: Vec<Value>,
    tasks: Vec<Value>,
    errors: Vec<String>,
}

enum WorkerMsg {
    Search(SearchMsg),
    Engine(Result<u16, String>),
    SettingsSaved {
        sent: Box<SettingsForm>,
        result: Result<Value, String>,
    },
    UpdateChecked(Result<Release, String>),
    UpdateInstalled(Result<(), String>),
    Refresh(Box<RefreshData>),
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

fn fetch_all(port: u16) -> RefreshData {
    let agent = api::agent();
    let mut errors = Vec::new();
    let version = api::get_json(&agent, port, "/api/version")
        .map(|value| jstr(&value, "version").to_string())
        .unwrap_or_default();
    let models = get_or_err(&agent, port, "/api/models", &mut errors);
    let runs = get_or_err(&agent, port, "/api/runs?limit=500", &mut errors);
    let sandbox = get_or_err(&agent, port, "/api/sandbox/runs?limit=500", &mut errors);
    let status = get_or_err(&agent, port, "/api/status", &mut errors);
    let stats = get_or_err(&agent, port, "/api/stats", &mut errors);
    let loaded = get_or_err(&agent, port, "/api/lab/loaded-models", &mut errors);
    let settings = get_or_err(&agent, port, "/api/settings", &mut errors);
    let prism = get_or_err(&agent, port, "/api/prism/tests", &mut errors);
    let outputs = get_or_err(&agent, port, "/api/prism/outputs", &mut errors);
    let mtp = get_or_err(&agent, port, "/api/lab/mtp-models", &mut errors);
    let schedule = get_or_err(&agent, port, "/api/schedule/jobs", &mut errors);
    let quiet = get_or_err(&agent, port, "/api/schedule/quiet", &mut errors);
    let ladder = get_or_err(&agent, port, "/api/lab/ladder", &mut errors);
    let tasks = get_or_err(&agent, port, "/api/lab/sandbox-tasks", &mut errors);
    RefreshData {
        version,
        models: arr(&models, "models").to_vec(),
        runs: arr(&runs, "runs").to_vec(),
        sandbox_runs: arr(&sandbox, "runs").to_vec(),
        status,
        stats,
        loaded,
        settings,
        prism,
        prism_outputs: arr(&outputs, "outputs").to_vec(),
        mtp_models: arr(&mtp, "models").to_vec(),
        schedule_jobs: arr(&schedule, "jobs").to_vec(),
        schedule_quiet: quiet,
        ladder: arr(&ladder, "models").to_vec(),
        tasks: arr(&tasks, "tasks").to_vec(),
        errors,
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
        }
    }

    fn to_json(&self) -> Value {
        json!({
            "scale": self.scale, "dark": self.dark, "language": self.lang.map(Lang::code),
            "reduced_motion": self.reduced_motion, "guide": self.guide,
        })
    }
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
        Self {
            agent: api::agent(),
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
            lang: prefs.lang,
            reduced_motion: prefs.reduced_motion,
            guide: prefs.guide,
            saved_prefs: prefs,
            search_run: Search::default(),
            version: String::new(),
            refreshing: false,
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
            update: UpdateState::Idle,
            components: Value::Null,
            components_busy: false,
            component_paths: std::collections::HashMap::new(),
            search: String::new(),
            model_filter: "all".into(),
            status_filter: "all".into(),
            range_filter: "all".into(),
            sort_filter: "recent".into(),
            sandbox_model_filter: "all".into(),
            sandbox_by_test: false,
            settings_tab: 0,
            run_detail: None,
            sandbox_detail: None,
            model_detail: None,
            model_detail_data: None,
            compare_a: None,
            compare_b: None,
            new_run_open: false,
            new_run_model: String::new(),
            new_run_task: String::new(),
            new_run_reasoning: "off".into(),
            new_run_message: String::new(),
            expanded_models: HashSet::new(),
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
        };
    }

    fn push_toast(&mut self, message: impl Into<String>) {
        self.toast = Some((message.into(), Instant::now()));
    }

    fn unsaved(&self) -> bool {
        self.form != self.saved_form
    }

    fn apply_refresh(&mut self, data: RefreshData) {
        self.refreshing = false;
        self.errors = data.errors;
        if !data.version.is_empty() {
            self.version = data.version;
        }
        self.models = data.models;
        self.runs = data.runs;
        self.sandbox_runs = data.sandbox_runs;
        self.status = data.status;
        self.stats = data.stats;
        self.loaded = data.loaded;
        if data.settings.is_object() {
            self.settings = data.settings;
            let fresh = SettingsForm::from_value(&self.settings);
            // A refresh must never throw away what the user is typing.
            if !self.unsaved() {
                self.form = fresh.clone();
            }
            self.saved_form = fresh;
        }
        self.prism = data.prism;
        self.prism_outputs = data.prism_outputs;
        self.mtp_models = data.mtp_models;
        self.schedule_jobs = data.schedule_jobs;
        self.schedule_quiet = data.schedule_quiet;
        self.ladder = data.ladder;
        self.tasks = data.tasks;
        self.search_refreshed();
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
        self.info.clear();
        let tx = self.tx.clone();
        thread::spawn(move || {
            let data = fetch_all(port);
            let _ = tx.send(WorkerMsg::Refresh(Box::new(data)));
        });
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
        ui.add_space(8.0);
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
                update::git_pull(&root).map(|_| ())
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
                        ui.label(text(tr("Installing stops the engine and any measurement that is running."), pal.muted));
                        if ui.button(tr("Install update")).clicked() {
                            self.install_update(*release);
                        }
                    }
                }
                UpdateState::Idle => {}
            }
            let busy = matches!(self.update, UpdateState::Checking | UpdateState::Installing);
            if ui.add_enabled(!busy, egui::Button::new(tr("Check for updates"))).clicked() {
                self.check_update();
            }
        });
    }

    fn handle_worker(&mut self, message: WorkerMsg) {
        match message {
            WorkerMsg::Refresh(data) => self.apply_refresh(*data),
            WorkerMsg::Engine(Ok(port)) => {
                self.port = Some(port);
                self.engine = EngineState::Ready;
                self.refresh();
            }
            WorkerMsg::Search(message) => self.search_message(message),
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
                    Err(reason) => UpdateState::Failed(reason),
                };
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
                        self.components = value;
                        if let Some(toast) = toast {
                            self.push_toast(toast);
                        }
                    }
                    Err(error) => self.push_toast(error),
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
                return name.to_string();
            }
        }
        model_short(id)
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
            let name = format!("{} · {}", if profile.is_empty() { tr("run").to_string() } else { tr_any(&profile) }, model_id);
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
                prefill_tps: None,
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
                name: task.clone(),
                task: task.clone(),
                model_id: model_id.clone(),
                model_label: self.model_label(&model_id),
                sandbox: true,
                status,
                score,
                decode_tps: jf(run, "generation_tok_s"),
                prefill_tps: jf(run, "prefill_tok_s"),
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
        let mut rows: Vec<RunRow> = self
            .all_runs()
            .into_iter()
            .filter(|row| {
                if oldest.as_ref().is_some_and(|day| row.created_at < *day) {
                    return false;
                }
                if self.model_filter != "all" && row.model_id != self.model_filter {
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
        match self.sort_filter.as_str() {
            "score" => rows.sort_by(|a, b| b.score.partial_cmp(&a.score).unwrap_or(std::cmp::Ordering::Equal)),
            "decode" => rows.sort_by(|a, b| b.decode_tps.partial_cmp(&a.decode_tps).unwrap_or(std::cmp::Ordering::Equal)),
            "latency" => rows.sort_by(|a, b| a.latency_s.partial_cmp(&b.latency_s).unwrap_or(std::cmp::Ordering::Equal)),
            _ => {}
        }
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
            ui.painter().rect_filled(rect, egui::CornerRadius::same(10), pal.lime);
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
        ui.add_space(8.0);
        let runs_count = self.runs.len() + self.sandbox_runs.len();
        let mut section = "";
        let mut clicked: Option<View> = None;
        let nav_height = (ui.available_height() - 246.0).max(140.0);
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
                        if section == tr("MACHINE") {
                            ui.add_space(10.0);
                        }
                        ui.add_space(4.0);
                        ui.label(
                            egui::RichText::new(section)
                                .size(13.0)
                                .strong()
                                .color(pal.sidebar_muted),
                        );
                        ui.add_space(2.0);
                    }
                    let badge = if view == View::Runs && runs_count > 0 {
                        Some(runs_count.to_string())
                    } else {
                        None
                    };
                    if sidebar_item(ui, pal, view.icon(), view.label(), self.view == view, badge.as_deref()) {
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
        ui.separator();
        ui.add_space(2.0);
        ui.horizontal(|ui| {
            ui.label(egui::RichText::new(tr("PROBE ENDPOINT")).size(13.0).strong().color(pal.sidebar_muted));
            let busy = self.probe_pending.is_some() || self.probe_refreshing;
            if busy {
                let elapsed = self
                    .probe_started
                    .map(|t| t.elapsed().as_secs_f32())
                    .unwrap_or(0.0);
                let (rect, _) = ui.allocate_exact_size(Vec2::splat(14.0), Sense::hover());
                let color = if pal.dark { pal.lime } else { pal.accent };
                paint_spinner(ui.painter(), rect.center(), 5.5, color, elapsed);
                ui.ctx().request_repaint();
            }
        });
        ui.add_space(4.0);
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
        if sidebar_settings_button(ui, pal, self.view == View::Settings) {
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
                    .corner_radius(egui::CornerRadius::same(9))
                    .inner_margin(egui::Margin::symmetric(10, 7))
                    .show(ui, |ui| {
                        ui.horizontal_centered(|ui| {
                            let (rect, _) = ui.allocate_exact_size(Vec2::splat(16.0), Sense::hover());
                            paint_icon(ui.painter(), rect, Icon::Search, pal.muted, 1.75);
                            let response = ui.add(
                                egui::TextEdit::singleline(&mut self.search)
                                    .frame(egui::Frame::NONE)
                                    .hint_text(tr("Search runs…"))
                                    .desired_width(170.0),
                            );
                            if response.lost_focus()
                                && ui.input(|i| i.key_pressed(egui::Key::Enter))
                            {
                                self.view = View::Runs;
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
        ui.label(
            egui::RichText::new(self.view.eyebrow())
                .size(13.0)
                .strong()
                .color(pal.accent),
        );
        ui.add_space(1.0);
        ui.horizontal(|ui| {
            ui.label(
                display_text(self.view.label(), 36.0)
                    .strong()
                    .color(pal.text),
            );
        });
        ui.label(egui::RichText::new(subtitle).size(13.0).color(pal.muted));
        ui.add_space(10.0);
    }

    fn overview(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        self.page_header(
            ui,
            pal,
            tr("Decode and prefill are shown separately — they are different measurements on different parts of the request.")
        );
        if self.guide_visible() {
            self.guide_panel(ui, pal);
            ui.add_space(10.0);
        }
        notice(ui, pal, tr("Metric note: prefill = prompt processing tokens/s; decode = generated tokens/s"));
        ui.add_space(10.0);
        self.system_snapshot(ui, pal);
        ui.add_space(10.0);

        let rows = self.filtered_rows();
        ui.horizontal(|ui| {
            let picker = egui::ComboBox::from_id_salt("range")
                .selected_text(match self.range_filter.as_str() {
                    "24h" => tr("Last 24 hours"),
                    "7d" => tr("Last 7 days"),
                    "30d" => tr("Last 30 days"),
                    _ => tr("All time"),
                })
                .show_ui(ui, |ui| {
                    for (value, label) in [
                        ("24h", tr("Last 24 hours")),
                        ("7d", tr("Last 7 days")),
                        ("30d", tr("Last 30 days")),
                        ("all", tr("All time")),
                    ] {
                        ui.selectable_value(&mut self.range_filter, value.to_string(), label);
                    }
                }).response;
                picker.widget_info(|| egui::WidgetInfo::labeled(egui::Role::ComboBox, true, tr("Time range")));
            let picker = egui::ComboBox::from_id_salt("overview-model")
                .selected_text(if self.model_filter == "all" {
                    tr("All models").into()
                } else {
                    self.model_label(&self.model_filter)
                })
                .show_ui(ui, |ui| {
                    ui.selectable_value(&mut self.model_filter, "all".into(), tr("All models"));
                    let models: Vec<(String, String)> = self
                        .models
                        .iter()
                        .map(|m| (jstr(m, "id").to_string(), self.model_label(jstr(m, "id"))))
                        .collect();
                    for (id, label) in models {
                        ui.selectable_value(&mut self.model_filter, id, label);
                    }
                }).response;
                picker.widget_info(|| egui::WidgetInfo::labeled(egui::Role::ComboBox, true, tr("Model")));
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                ui.label(egui::RichText::new(trf!("{} runs in selection", rows.len())).size(13.0).color(pal.muted));
            });
        });
        ui.add_space(8.0);

        let scored: Vec<f64> = rows
            .iter()
            .filter_map(|r| r.score)
            .filter(|score| *score > 0.0)
            .collect();
        let avg_score = if scored.is_empty() { None } else { Some(scored.iter().sum::<f64>() / scored.len() as f64) };
        let lat: Vec<f64> = rows.iter().filter_map(|r| r.latency_s).collect();
        let avg_lat = if lat.is_empty() { None } else { Some(lat.iter().sum::<f64>() / lat.len() as f64) };
        let dec: Vec<f64> = rows.iter().filter_map(|r| r.decode_tps).collect();
        let avg_dec = if dec.is_empty() { None } else { Some(dec.iter().sum::<f64>() / dec.len() as f64) };
        let pre: Vec<f64> = rows.iter().filter_map(|r| r.prefill_tps).collect();
        let avg_pre = if pre.is_empty() { None } else { Some(pre.iter().sum::<f64>() / pre.len() as f64) };

        ui.columns(5, |cols| {
            kpi_card(&mut cols[0], pal, tr("TOTAL RUNS"), &format!("{}", rows.len()), "", tr("in this selection"));
            kpi_card(&mut cols[1], pal, tr("AVG QUALITY SCORE"), &fmt_num(avg_score, 1), "/100", tr("in this selection"));
            kpi_card(&mut cols[2], pal, tr("AVG LATENCY"), &fmt_num(avg_lat, 2), "s", tr("in this selection"));
            kpi_card(&mut cols[3], pal, tr("DECODE SPEED"), &fmt_num(avg_dec, 1), "tok/s", tr("generated tokens"));
            kpi_card(&mut cols[4], pal, tr("PREFILL SPEED"), &fmt_num(avg_pre, 1), "tok/s", tr("prompt processing"));
        });
        ui.add_space(10.0);

        ui.columns(2, |cols| {
            panel(&mut cols[0], pal, tr("Quality score over time"), tr("Latest scored runs in the selection"), |ui| {
                let mut scored: Vec<(String, f64)> = rows
                    .iter()
                    .filter_map(|r| {
                        r.score
                            .filter(|score| *score > 0.0)
                            .map(|score| (r.created_at.clone(), score))
                    })
                    .collect();
                scored.sort_by(|a, b| a.0.cmp(&b.0));
                let points: Vec<f64> = scored.iter().map(|(_, score)| *score).collect();
                line_chart(ui, pal, &points, 140.0);
            });
            panel(&mut cols[1], pal, tr("Model usage"), tr("Share of runs in the selection"), |ui| {
                let mut counts: Vec<(String, usize)> = Vec::new();
                for row in &rows {
                    if let Some(entry) = counts.iter_mut().find(|(label, _)| label == &row.model_label) {
                        entry.1 += 1;
                    } else {
                        counts.push((row.model_label.clone(), 1));
                    }
                }
                counts.sort_by_key(|entry| std::cmp::Reverse(entry.1));
                donut_chart(ui, pal, &counts, 150.0);
            });
        });
        ui.add_space(10.0);
        panel(ui, pal, tr("Decode speed by model"), tr("Generated tokens per second — not prompt processing"), |ui| {
            let mut sums: Vec<(String, f64, f64)> = Vec::new();
            for row in &rows {
                if let Some(tps) = row.decode_tps {
                    if let Some(entry) = sums.iter_mut().find(|entry| entry.0 == row.model_label) {
                        entry.1 += tps;
                        entry.2 += 1.0;
                    } else {
                        sums.push((row.model_label.clone(), tps, 1.0));
                    }
                }
            }
            let mut values: Vec<(String, f64)> =
                sums.into_iter().map(|(label, sum, count)| (label, sum / count)).collect();
            values.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap_or(std::cmp::Ordering::Equal));
            if values.is_empty() {
                empty_state(ui, pal, tr("No measured decode speeds yet."));
            }
            let fastest = values.first().map_or(1.0, |entry| entry.1.max(0.1));
            for (label, value) in values.iter().take(8) {
                ui.horizontal(|ui| {
                    ui.add_sized([170.0, 20.0], egui::Label::new(egui::RichText::new(truncate(label, 26)).size(13.0)));
                    let (rect, _) = ui.allocate_exact_size(Vec2::new(ui.available_width() - 70.0, 18.0), Sense::hover());
                    let width = ((*value / fastest).clamp(0.02, 1.0) as f32) * rect.width();
                    ui.painter().rect_filled(rect, egui::CornerRadius::same(4), pal.card_alt);
                    let fill = Rect::from_min_size(rect.min, Vec2::new(width.max(4.0), rect.height()));
                    ui.painter().rect_filled(fill, egui::CornerRadius::same(4), pal.accent);
                    ui.label(egui::RichText::new(format!("{value:.1} t/s")).size(13.0).color(pal.text));
                });
            }
        });
        ui.add_space(10.0);
        panel(ui, pal, tr("Runs by model"), tr("Expand a model to see its runs"), |ui| {
            let mut grouped: Vec<(String, Vec<RunRow>)> = Vec::new();
            for row in &rows {
                if let Some(entry) = grouped.iter_mut().find(|(label, _)| label == &row.model_label) {
                    entry.1.push(row.clone());
                } else {
                    grouped.push((row.model_label.clone(), vec![row.clone()]));
                }
            }
            if grouped.is_empty() {
                empty_state(ui, pal, tr("No runs in this selection."));
            }
            for (label, runs) in grouped {
                let expanded = self.expanded_models.contains(&label);
                let head = ui.horizontal(|ui| {
                    let chevron = if expanded { "–" } else { "+" };
                    if ui.add(egui::Button::new(egui::RichText::new(format!("{chevron} {label}")).strong()).frame(false)).clicked() {
                        if expanded {
                            self.expanded_models.remove(&label);
                        } else {
                            self.expanded_models.insert(label.clone());
                        }
                    }
                    ui.label(egui::RichText::new(trf!("{} runs", runs.len())).size(13.0).color(pal.muted));
                });
                let _ = head;
                if self.expanded_models.contains(&label) {
                    ui.add_space(2.0);
                    for run in runs.iter().take(8) {
                        ui.horizontal(|ui| {
                            ui.label(egui::RichText::new(truncate(&run.name, 36)).size(13.0));
                            status_pill(ui, pal, &run.status);
                            score_pill(ui, pal, run.score);
                            ui.label(egui::RichText::new(format!("{} t/s", fmt_num(run.decode_tps, 1))).size(13.0).color(pal.muted));
                        });
                    }
                }
                ui.separator();
            }
        });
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
        egui::Frame::NONE
            .fill(pal.card)
            .stroke(Stroke::new(1.0, pal.border))
            .corner_radius(egui::CornerRadius::same(10))
            .inner_margin(egui::Margin::same(10))
            .show(ui, |ui| {
                ui.set_width(ui.available_width());
                ui.columns(6, |cols| {
                    for (index, (label, value, sub)) in items.iter().enumerate() {
                        let ui = &mut cols[index];
                        ui.label(egui::RichText::new(*label).size(13.0).strong().color(pal.muted));
                        ui.label(egui::RichText::new(truncate(value, 22)).strong().size(13.0).color(pal.text));
                        ui.label(egui::RichText::new(truncate(sub, 26)).size(13.0).color(pal.muted));
                    }
                });
            });
    }

    fn runs_view(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        self.page_header(
            ui,
            pal,
            tr("Search, filter and tidy runs. Decode is generation speed; prefill is prompt processing — never mixed.")
        );
        let rows = self.filtered_rows();
        panel(ui, pal, tr("Run history"), &trf!("Showing {} of {} runs", rows.len(), (self.runs.len() + self.sandbox_runs.len())), |ui| {
            ui.horizontal_wrapped(|ui| {
                ui.add(egui::TextEdit::singleline(&mut self.search).hint_text(tr("Search runs...")).desired_width(180.0));
                let picker = egui::ComboBox::from_id_salt("runs-model")
                    .selected_text(if self.model_filter == "all" { tr("All models").into() } else { self.model_label(&self.model_filter) })
                    .show_ui(ui, |ui| {
                        ui.selectable_value(&mut self.model_filter, "all".into(), tr("All models"));
                        let models: Vec<(String, String)> = self.models.iter().map(|m| (jstr(m, "id").to_string(), self.model_label(jstr(m, "id")))).collect();
                        for (id, label) in models {
                            ui.selectable_value(&mut self.model_filter, id, label);
                        }
                    }).response;
                picker.widget_info(|| egui::WidgetInfo::labeled(egui::Role::ComboBox, true, tr("Model")));
                let picker = egui::ComboBox::from_id_salt("runs-status")
                    .selected_text(match self.status_filter.as_str() {
                        "success" => tr("Success"),
                        "completed" => tr("Completed"),
                        "failed" => tr("Failed"),
                        "running" => tr("Running"),
                        "not_measured" => tr("Not measured"),
                        _ => tr("All statuses"),
                    })
                    .show_ui(ui, |ui| {
                        for (value, label) in [
                            ("all", tr("All statuses")),
                            ("success", tr("Success")),
                            ("completed", tr("Completed")),
                            ("failed", tr("Failed")),
                            ("running", tr("Running")),
                            ("not_measured", tr("Not measured")),
                        ] {
                            ui.selectable_value(&mut self.status_filter, value.into(), label);
                        }
                    }).response;
                picker.widget_info(|| egui::WidgetInfo::labeled(egui::Role::ComboBox, true, tr("Status")));
                let picker = egui::ComboBox::from_id_salt("runs-sort")
                    .selected_text(match self.sort_filter.as_str() {
                        "score" => tr("Highest score"),
                        "decode" => tr("Fastest decode"),
                        "latency" => tr("Lowest latency"),
                        _ => tr("Newest first"),
                    })
                    .show_ui(ui, |ui| {
                        for (value, label) in [
                            ("recent", tr("Newest first")),
                            ("score", tr("Highest score")),
                            ("decode", tr("Fastest decode")),
                            ("latency", tr("Lowest latency")),
                        ] {
                            ui.selectable_value(&mut self.sort_filter, value.into(), label);
                        }
                    }).response;
                picker.widget_info(|| egui::WidgetInfo::labeled(egui::Role::ComboBox, true, tr("Order")));
                if ui.button(tr("Clear filters")).clicked() {
                    self.search.clear();
                    self.model_filter = "all".into();
                    self.status_filter = "all".into();
                }
            });
            ui.add_space(6.0);
            if rows.is_empty() {
                empty_state(ui, pal, tr("No runs match. Try a different search or clear the filters."));
                return;
            }
            egui::ScrollArea::vertical().max_height(500.0).id_salt("runs_scroll").show(ui, |ui| {
                egui::Grid::new("runs_table").num_columns(7).striped(true).spacing([14.0, 6.0]).show(ui, |ui| {
                    for header in [tr("Run"), tr("Model"), tr("Status"), tr("Score"), tr("Decode"), tr("Prefill"), tr("Latency")] {
                        ui.label(egui::RichText::new(header).size(13.0).strong().color(pal.muted));
                    }
                    ui.end_row();
                    let mut selected_id: Option<String> = None;
                    for row in &rows {
                        let clicked = ui
                            .add(egui::Button::new(egui::RichText::new(truncate(&row.name, 34)).size(13.0)).frame(false))
                            .on_hover_text(&row.created_at)
                            .clicked();
                        ui.label(egui::RichText::new(truncate(&row.model_label, 24)).size(13.0));
                        status_pill(ui, pal, &row.status);
                        score_pill(ui, pal, row.score);
                        ui.label(egui::RichText::new(format!("{} t/s", fmt_num(row.decode_tps, 1))).size(13.0));
                        ui.label(egui::RichText::new(format!("{} t/s", fmt_num(row.prefill_tps, 1))).size(13.0));
                        ui.label(egui::RichText::new(fmt_ms(row.latency_s.map(|v| v * 1000.0))).size(13.0));
                        ui.end_row();
                        if clicked {
                            selected_id = Some(row.id.clone());
                        }
                    }
                    if let Some(id) = selected_id {
                        let run = rows.iter().find(|r| r.id == id).cloned();
                        if let Some(run) = run {
                            self.run_detail = Some(run.raw.clone());
                        }
                    }
                });
            });
        });
    }

    fn sandbox_view(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        self.page_header(
            ui,
            pal,
            tr("Runs grouped by task and model. Failed and not-measured runs stay visible.")
        );
        let total = self.sandbox_runs.len();
        let passed = self.sandbox_runs.iter().filter(|r| jbool(r, "final_success")).count();
        let failed = total.saturating_sub(passed);
        ui.horizontal(|ui| {
            kpi_card(ui, pal, tr("SANDBOX RUNS"), &total.to_string(), "", "");
            kpi_card(ui, pal, tr("PASSED"), &passed.to_string(), "", "");
            kpi_card(ui, pal, tr("FAILED"), &failed.to_string(), "", "");
        });
        ui.add_space(8.0);
        panel(ui, pal, tr("Sandbox runs"), tr("Newest first"), |ui| {
            ui.horizontal_wrapped(|ui| {
                ui.add(egui::TextEdit::singleline(&mut self.search).hint_text(tr("Search task or model...")).desired_width(180.0));
                let picker = egui::ComboBox::from_id_salt("sb-model")
                    .selected_text(if self.sandbox_model_filter == "all" { tr("All models").into() } else { self.model_label(&self.sandbox_model_filter) })
                    .show_ui(ui, |ui| {
                        ui.selectable_value(&mut self.sandbox_model_filter, "all".into(), tr("All models"));
                        let models: Vec<(String, String)> = self.models.iter().map(|m| (jstr(m, "id").to_string(), self.model_label(jstr(m, "id")))).collect();
                        for (id, label) in models {
                            ui.selectable_value(&mut self.sandbox_model_filter, id, label);
                        }
                    }).response;
                picker.widget_info(|| egui::WidgetInfo::labeled(egui::Role::ComboBox, true, tr("Model")));
                if ui.selectable_label(!self.sandbox_by_test, tr("By model")).clicked() {
                    self.sandbox_by_test = false;
                }
                if ui.selectable_label(self.sandbox_by_test, tr("By test")).clicked() {
                    self.sandbox_by_test = true;
                }
                if ui.button(tr("Run sandbox task")).clicked() {
                    self.new_run_open = true;
                }
            });
            ui.add_space(4.0);
            let query = self.search.trim().to_ascii_lowercase();
            let mut rows: Vec<Value> = self
                .sandbox_runs
                .iter()
                .filter(|r| {
                    if self.sandbox_model_filter != "all" && jstr(r, "model") != self.sandbox_model_filter {
                        return false;
                    }
                    if !query.is_empty() {
                        let hay = format!("{} {}", jstr(r, "task"), jstr(r, "model")).to_ascii_lowercase();
                        if !hay.contains(&query) {
                            return false;
                        }
                    }
                    true
                })
                .cloned()
                .collect();
            rows.sort_by(|a, b| jstr(b, "ts").cmp(jstr(a, "ts")));
            if rows.is_empty() {
                empty_state(ui, pal, tr("No sandbox runs yet. Start one with New run."));
                return;
            }
            egui::ScrollArea::vertical().max_height(430.0).id_salt("sandbox_scroll").show(ui, |ui| {
                egui::Grid::new("sandbox_table").num_columns(7).striped(true).spacing([12.0, 5.0]).show(ui, |ui| {
                    for header in [tr("Task"), tr("Model"), tr("Status"), tr("Score"), tr("Decode"), tr("Context"), tr("Generate")] {
                        ui.label(egui::RichText::new(header).size(13.0).strong().color(pal.muted));
                    }
                    ui.end_row();
                    let mut selected: Option<Value> = None;
                    for run in &rows {
                        let status = normalize_sandbox_status(jstr(run, "status"), run);
                        let task = jstr(run, "task");
                        if ui.add(egui::Button::new(egui::RichText::new(task).size(13.0)).frame(false)).clicked() {
                            selected = Some(run.clone());
                        }
                        ui.label(egui::RichText::new(model_short(jstr(run, "model"))).size(13.0));
                        status_pill(ui, pal, &status);
                        score_pill(ui, pal, jf(run, "final_score").map(|v| v * 100.0));
                        ui.label(egui::RichText::new(format!("{} t/s", fmt_num(jf(run, "generation_tok_s"), 1))).size(13.0));
                        ui.label(egui::RichText::new(fmt_context(run.get("settings").and_then(|s| ji(s, "context_length")))).size(13.0));
                        ui.label(egui::RichText::new(fmt_ms(jf(run, "generate_s").map(|v| v * 1000.0))).size(13.0));
                        ui.end_row();
                    }
                    if let Some(run) = selected {
                        self.sandbox_detail = Some(run);
                    }
                });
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
        if self.models.is_empty() {
            empty_state(ui, pal, tr("No models reported by the active backend."));
            return;
        }
        let model_list = self.models.clone();
        let mut open_model: Option<String> = None;
        egui::ScrollArea::vertical().id_salt("models_scroll").show(ui, |ui| {
            let mut index = 0;
            while index < model_list.len() {
                ui.columns(2, |cols| {
                    for (col, column) in cols.iter_mut().enumerate() {
                        let Some(model) = model_list.get(index + col) else { continue };
                        let id = jstr(model, "id");
                        let label = {
                            let name = jstr(model, "name");
                            if name.is_empty() { id.to_string() } else { name.to_string() }
                        };
                        let model_runs: Vec<&RunRow> = runs.iter().filter(|r| r.model_id == id).collect();
                        let scores: Vec<f64> = model_runs.iter().filter_map(|r| r.score).collect();
                        let best = scores.iter().cloned().fold(None, |acc: Option<f64>, v| Some(acc.map_or(v, |a| a.max(v))));
                        let is_loaded = loaded.contains(id);
                        let clicked = panel(column, pal, &truncate(&label, 32), id, |ui| {
                            ui.horizontal(|ui| {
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
                            ui.label(egui::RichText::new(trf!(
                                "{} params · {} · ctx {}",
                                ji(model, "parameter_count").map_or("?".into(), |n| n.to_string()),
                                {
                                    let q = jstr(model, "quantization");
                                    if q.is_empty() { tr("unknown quant").to_string() } else { q.to_string() }
                                },
                                fmt_context(ji(model, "context_limit"))
                            )).size(13.0).color(pal.muted));
                            ui.label(egui::RichText::new(trf!(
                                "{} runs · best score {} · {}",
                                model_runs.len(),
                                fmt_num(best, 1),
                                fmt_bytes(jf(model, "size_bytes"))
                            )).size(13.0).color(pal.muted));
                            ui.add(egui::Button::new(egui::RichText::new(tr("Open model")).size(13.0)).frame(false)).clicked()
                        });
                        if clicked {
                            open_model = Some(id.to_string());
                        }
                    }
                });
                ui.add_space(8.0);
                index += 2;
            }
        });
        if let Some(id) = open_model {
            self.model_detail = Some(id.clone());
            self.model_detail_data = self
                .port
                .and_then(|port| api::get_json(&self.agent, port, &format!("/api/models/{}", api::encode_segment(&id))).ok());
        }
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
        });
        ui.add_space(8.0);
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
        ui.add_space(10.0);
        let runs: Vec<RunRow> = self.all_runs().into_iter().filter(|r| r.model_id == model_id).collect();
        let optimize_runs: Vec<&RunRow> = runs.iter().filter(|r| !r.sandbox).collect();
        let sandbox_runs: Vec<&RunRow> = runs.iter().filter(|r| r.sandbox).collect();
        let scores: Vec<f64> = runs.iter().filter_map(|r| r.score).collect();
        let avg_score = if scores.is_empty() { None } else { Some(scores.iter().sum::<f64>() / scores.len() as f64) };
        let best_decode = runs.iter().filter_map(|r| r.decode_tps).fold(None, |acc: Option<f64>, v| Some(acc.map_or(v, |a| a.max(v))));
        ui.columns(4, |cols| {
            kpi_card(&mut cols[0], pal, tr("RUNS"), &runs.len().to_string(), "", "");
            kpi_card(&mut cols[1], pal, tr("AVG SCORE"), &fmt_num(avg_score, 1), "/100", "");
            kpi_card(&mut cols[2], pal, tr("BEST DECODE"), &fmt_num(best_decode, 1), "tok/s", "");
            kpi_card(&mut cols[3], pal, tr("QUANT"), jstr(&model, "quantization"), "", "");
        });
        ui.add_space(10.0);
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
        ui.add_space(10.0);
        panel(ui, pal, tr("Run tables"), &trf!("{} optimisation · {} sandbox runs", optimize_runs.len(), sandbox_runs.len()), |ui| {
            if runs.is_empty() {
                empty_state(ui, pal, tr("No runs recorded for this model yet."));
                return;
            }
            egui::Grid::new("model_runs").num_columns(5).striped(true).spacing([12.0, 5.0]).show(ui, |ui| {
                for header in [tr("Run"), tr("Kind"), tr("Status"), tr("Score"), tr("Decode")] {
                    ui.label(egui::RichText::new(header).size(13.0).strong().color(pal.muted));
                }
                ui.end_row();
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

    fn summaries_view(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        self.page_header(ui, pal, tr("Best-category and model ratings computed from the locally recorded runs."));
        let runs = self.all_runs();
        /// Id, name, number of runs, scores and decode speeds.
        type Row = (String, String, usize, Vec<f64>, Vec<f64>);
        let mut models: Vec<Row> = Vec::new();
        for row in &runs {
            let entry = if let Some(found) = models.iter_mut().find(|(id, ..)| id == &row.model_id) {
                found
            } else {
                models.push((row.model_id.clone(), row.model_label.clone(), 0, Vec::new(), Vec::new()));
                models.last_mut().unwrap()
            };
            entry.2 += 1;
            if let Some(score) = row.score {
                entry.3.push(score);
            }
            if let Some(decode) = row.decode_tps {
                entry.4.push(decode);
            }
        }
        panel(ui, pal, tr("Model ratings"), tr("Average by model"), |ui| {
            if models.is_empty() {
                empty_state(ui, pal, tr("No runs yet."));
                return;
            }
            egui::Grid::new("summary_models").num_columns(4).striped(true).spacing([16.0, 6.0]).show(ui, |ui| {
                for header in [tr("Model"), tr("Runs"), tr("Avg score"), tr("Avg decode")] {
                    ui.label(egui::RichText::new(header).size(13.0).strong().color(pal.muted));
                }
                ui.end_row();
                models.sort_by_key(|model| std::cmp::Reverse(model.2));
                for (_, label, count, scores, decodes) in &models {
                    ui.label(egui::RichText::new(truncate(label, 32)).strong());
                    ui.label(count.to_string());
                    ui.label(fmt_num(if scores.is_empty() { None } else { Some(scores.iter().sum::<f64>() / scores.len() as f64) }, 1));
                    ui.label(fmt_num(if decodes.is_empty() { None } else { Some(decodes.iter().sum::<f64>() / decodes.len() as f64) }, 1));
                    ui.end_row();
                }
            });
        });
    }

    fn compare_view(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        self.page_header(ui, pal, tr("Compare two recorded runs on score, decode speed, prefill, latency and context."));
        let rows = self.all_runs();
        if rows.len() < 2 {
            empty_state(ui, pal, tr("At least two runs are needed for a comparison."));
            return;
        }
        let options: Vec<(String, String)> = rows
            .iter()
            .map(|r| (r.id.clone(), format!("{} · {}", truncate(&r.model_label, 20), truncate(&r.task, 20))))
            .collect();
        let id_a = self.compare_a.clone().unwrap_or_else(|| rows[0].id.clone());
        let id_b = self.compare_b.clone().unwrap_or_else(|| rows.get(1).map(|r| r.id.clone()).unwrap_or_default());
        self.compare_a = Some(id_a.clone());
        self.compare_b = Some(id_b.clone());
        panel(ui, pal, tr("Run-vs-run comparison"), tr("Pick two runs"), |ui| {
            ui.horizontal(|ui| {
                ui.label(egui::RichText::new("A").strong());
                let picker = egui::ComboBox::from_id_salt("compare-a").selected_text(options.iter().find(|(id, _)| id == &self.compare_a.clone().unwrap_or_default()).map(|(_, l)| l.clone()).unwrap_or_else(|| tr("Run A").into())).show_ui(ui, |ui| {
                    for (id, label) in &options {
                        ui.selectable_value(&mut self.compare_a, Some(id.clone()), label);
                    }
                }).response;
                picker.widget_info(|| egui::WidgetInfo::labeled(egui::Role::ComboBox, true, tr("Run A")));
                ui.label(egui::RichText::new("B").strong());
                let picker = egui::ComboBox::from_id_salt("compare-b").selected_text(options.iter().find(|(id, _)| id == &self.compare_b.clone().unwrap_or_default()).map(|(_, l)| l.clone()).unwrap_or_else(|| tr("Run B").into())).show_ui(ui, |ui| {
                    for (id, label) in &options {
                        ui.selectable_value(&mut self.compare_b, Some(id.clone()), label);
                    }
                }).response;
                picker.widget_info(|| egui::WidgetInfo::labeled(egui::Role::ComboBox, true, tr("Run B")));
            });
            let a = rows.iter().find(|r| r.id == self.compare_a.clone().unwrap_or_default());
            let b = rows.iter().find(|r| r.id == self.compare_b.clone().unwrap_or_default());
            if let (Some(a), Some(b)) = (a, b) {
                ui.add_space(8.0);
                egui::Grid::new("compare_table").num_columns(4).striped(true).spacing([18.0, 6.0]).show(ui, |ui| {
                    for header in [tr("Metric"), "A", "B", tr("Delta")] {
                        ui.label(egui::RichText::new(header).size(13.0).strong().color(pal.muted));
                    }
                    ui.end_row();
                    let metric = |ui: &mut egui::Ui, label: &str, va: Option<f64>, vb: Option<f64>, suffix: &str| {
                        ui.label(label);
                        ui.label(format!("{} {suffix}", fmt_num(va, 2)));
                        ui.label(format!("{} {suffix}", fmt_num(vb, 2)));
                        ui.label(match (va, vb) {
                            (Some(a), Some(b)) if b != 0.0 => format!("{:+.1}%", (a - b) / b * 100.0),
                            _ => "—".into(),
                        });
                        ui.end_row();
                    };
                    metric(ui, tr("Score"), a.score, b.score, "");
                    metric(ui, tr("Decode tok/s"), a.decode_tps, b.decode_tps, "t/s");
                    metric(ui, tr("Latency"), a.latency_s, b.latency_s, "s");
                    ui.label(tr("Context"));
                    ui.label(fmt_context(a.context));
                    ui.label(fmt_context(b.context));
                    ui.label("—");
                    ui.end_row();
                });
                ui.add_space(6.0);
                ui.label(egui::RichText::new(format!("A: {} · {}", a.name, a.status)).size(13.0).color(pal.muted));
                ui.label(egui::RichText::new(format!("B: {} · {}", b.name, b.status)).size(13.0).color(pal.muted));
            }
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
                        for header in [tr("Context"), "tok/s", tr("Recall")] {
                            ui.label(egui::RichText::new(header).size(13.0).strong().color(pal.muted));
                        }
                        ui.end_row();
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
        ui.add_space(8.0);
        let tests = arr(&self.prism, "tests").to_vec();
        panel(ui, pal, tr("Built-in tests"), tr("Real tool operations"), |ui| {
            if tests.is_empty() {
                empty_state(ui, pal, tr("No tests available."));
                return;
            }
            egui::Grid::new("prism_tests").num_columns(5).striped(true).spacing([12.0, 6.0]).show(ui, |ui| {
                for header in [tr("Test"), tr("Input"), tr("Output"), tr("Note"), tr("Result")] {
                    ui.label(egui::RichText::new(header).size(13.0).strong().color(pal.muted));
                }
                ui.end_row();
                let mut run_test: Option<String> = None;
                for test in &tests {
                    let id = jstr(test, "id");
                    ui.label(egui::RichText::new(jstr(test, "name")).strong());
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
        ui.add_space(8.0);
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

    fn artifacts_view(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        self.page_header(ui, pal, tr("Every generated file attached to sandbox and image-endpoint runs."));
        panel(ui, pal, tr("Sandbox outputs"), tr("Runs with artifacts"), |ui| {
            let runs: Vec<&Value> = self
                .sandbox_runs
                .iter()
                .filter(|r| !arr(r, "artifacts").is_empty())
                .collect();
            if runs.is_empty() {
                empty_state(ui, pal, tr("No sandbox artifacts yet."));
            }
            for run in runs.into_iter().take(40) {
                ui.horizontal(|ui| {
                    ui.label(egui::RichText::new(jstr(run, "task")).strong());
                    ui.label(egui::RichText::new(model_short(jstr(run, "model"))).size(13.0).color(pal.muted));
                    let names: Vec<String> = arr(run, "artifacts")
                        .iter()
                        .filter_map(Value::as_str)
                        .map(str::to_string)
                        .collect();
                    ui.label(egui::RichText::new(names.join(", ")).size(13.0).color(pal.muted));
                });
            }
        });
        ui.add_space(8.0);
        panel(ui, pal, tr("Image & voice endpoint outputs"), tr("Files made by the image and voice tests"), |ui| {
            if self.prism_outputs.is_empty() {
                empty_state(ui, pal, tr("No image outputs yet."));
            }
            for output in &self.prism_outputs {
                ui.horizontal(|ui| {
                    badge(ui, pal, jstr(output, "type"), pal.accent, pal.card_alt);
                    ui.label(jstr(output, "name"));
                    ui.label(egui::RichText::new(fmt_bytes(jf(output, "size"))).size(13.0).color(pal.muted));
                });
            }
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
                    ui.label(egui::RichText::new(command).monospace().size(13.0).color(pal.accent));
                    ui.end_row();
                }
            });
        });
        ui.add_space(8.0);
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
        ui.add_space(8.0);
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
            egui::Grid::new("schedule_jobs").num_columns(6).striped(true).spacing([12.0, 5.0]).show(ui, |ui| {
                for header in ["ID", tr("Kind"), tr("Models"), tr("Trigger"), tr("Status"), tr("Next run")] {
                    ui.label(egui::RichText::new(header).size(13.0).strong().color(pal.muted));
                }
                ui.end_row();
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
        ui.add_space(8.0);
        panel(ui, pal, tr("Quiet hours"), tr("The scheduler skips these hours"), |ui| {
            ui.label(trf!(
                "enabled: {} · {} – {}",
                jbool(&self.schedule_quiet, "enabled"),
                jstr(&self.schedule_quiet, "start"),
                jstr(&self.schedule_quiet, "end")
            ));
        });
    }

    fn system_view(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        self.page_header(ui, pal, tr("Hardware snapshot, selected backend endpoint health, installed models and update check."));
        self.system_snapshot(ui, pal);
        ui.add_space(8.0);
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
        ui.add_space(8.0);
        panel(ui, pal, tr("Installed models"), &trf!("{} models reported by the active backend", self.models.len()), |ui| {
            if self.models.is_empty() {
                empty_state(ui, pal, tr("No models reported."));
                return;
            }
            egui::Grid::new("system_models").num_columns(5).striped(true).spacing([12.0, 5.0]).show(ui, |ui| {
                for header in [tr("Model"), tr("Params"), tr("Quantisation"), tr("Runs"), tr("State")] {
                    ui.label(egui::RichText::new(header).size(13.0).strong().color(pal.muted));
                }
                ui.end_row();
                let loaded = self.loaded_ids();
                let all = self.all_runs();
                for model in self.models.iter().take(40) {
                    let id = jstr(model, "id");
                    ui.label(egui::RichText::new(truncate(id, 44)).monospace().size(13.0));
                    ui.label(ji(model, "parameter_count").map_or("—".into(), |n| n.to_string()));
                    let q = jstr(model, "quantization");
                    ui.label(if q.is_empty() { "—" } else { q });
                    ui.label(all.iter().filter(|r| r.model_id == id).count().to_string());
                    ui.label(if loaded.contains(id) { tr("loaded") } else { tr("available") });
                    ui.end_row();
                }
            });
        });
        ui.add_space(8.0);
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
                .corner_radius(egui::CornerRadius::same(7));
                if ui.add(button).clicked() {
                    self.settings_tab = index;
                }
            }
        });
        ui.add_space(8.0);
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
        ui.columns(2, |cols| {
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
                if !self.guide_visible() && ui.button(tr("Show the first steps on Overview")).clicked() {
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
            panel(&mut cols[1], pal, tr("Workspace"), tr("What this workspace is looking at right now"), |ui| {
                let loaded = self.loaded_ids();
                about_row(ui, pal, tr("Models installed"), &self.models.len().to_string());
                about_row(ui, pal, tr("Runs loaded"), &(self.runs.len() + self.sandbox_runs.len()).to_string());
                about_row(ui, pal, tr("Loaded in memory"), &if loaded.is_empty() { tr("None").into() } else { loaded.iter().map(|id| model_short(id)).collect::<Vec<_>>().join(", ") });
                about_row(ui, pal, tr("Probe endpoint"), provider_label(self.probe_provider()));
                ui.add_space(6.0);
                if ui.button(tr("Refresh selected connection")).clicked() {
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
                    .corner_radius(egui::CornerRadius::same(7));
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
                        Some((tr("Update"), "update"))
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
        ui.columns(2, |cols| {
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

    fn detail_windows(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        let mut close_run = false;
        if let Some(detail) = self.run_detail.clone() {
            egui::Window::new(tr("Run detail"))
                .collapsible(false)
                .resizable(true)
                .default_width(720.0)
                .show(ui.ctx(), |ui| {
                    let model = path_of(&detail, &["model", "id"]);
                    ui.label(egui::RichText::new(format!("{} · {}", path_of(&detail, &["profile"]), model)).strong().size(16.0));
                    ui.add_space(4.0);
                    for (key, value) in [
                        ("ID", jstr(&detail, "id").to_string()),
                        (tr("Status"), tr_any(jstr(&detail, "status"))),
                        (tr("Stage"), tr_any(jstr(&detail, "stage"))),
                        (tr("Created"), jstr(&detail, "created_at").to_string()),
                        (tr("Duration"), fmt_num(jf(&detail, "duration_seconds"), 2) + " s"),
                        (tr("Best generation tok/s"), fmt_num(jf(&detail, "best_gen_tok_s"), 2)),
                        (tr("Best quality"), fmt_num(jf(&detail, "best_quality"), 4)),
                        (tr("Best context"), fmt_context(ji(&detail, "best_context_length"))),
                        (tr("Validated winner"), if jbool(&detail, "has_validated_winner") { tr("Yes") } else { tr("No") }.to_string()),
                    ] {
                        if !value.is_empty() {
                            about_row(ui, pal, key, &value);
                        }
                    }
                    let error = jstr(&detail, "error");
                    if !error.is_empty() {
                        ui.label(egui::RichText::new(error).color(pal.error));
                    }
                    ui.add_space(6.0);
                    ui.collapsing(tr("Full JSON"), |ui| {
                        let pretty = serde_json::to_string_pretty(&detail).unwrap_or_default();
                        egui::ScrollArea::vertical().max_height(300.0).show(ui, |ui| {
                            ui.add(egui::Label::new(egui::RichText::new(pretty).monospace().size(13.0)));
                        });
                    });
                    ui.add_space(6.0);
                    if ui.button(tr("Close")).clicked() {
                        close_run = true;
                    }
                });
        }
        if close_run {
            self.run_detail = None;
        }

        let mut close_sandbox = false;
        if let Some(detail) = self.sandbox_detail.clone() {
            egui::Window::new(tr("Sandbox run detail"))
                .collapsible(false)
                .resizable(true)
                .default_width(720.0)
                .show(ui.ctx(), |ui| {
                    let task = jstr(&detail, "task");
                    let model = jstr(&detail, "model");
                    ui.label(egui::RichText::new(format!("{task} · {model}")).strong().size(16.0));
                    ui.add_space(4.0);
                    for (key, value) in [
                        (tr("Time"), jstr(&detail, "ts").to_string()),
                        (tr("Status"), normalize_sandbox_status(jstr(&detail, "status"), &detail)),
                        (tr("Final score"), fmt_num(jf(&detail, "final_score").map(|v| v * 100.0), 1)),
                        (tr("Generation tok/s"), fmt_num(jf(&detail, "generation_tok_s"), 2)),
                        (tr("Context"), fmt_context(detail.get("settings").and_then(|s| ji(s, "context_length")))),
                        (tr("Generate"), fmt_ms(jf(&detail, "generate_s").map(|v| v * 1000.0))),
                        (tr("Workdir"), jstr(&detail, "workdir").to_string()),
                    ] {
                        if !value.is_empty() {
                            about_row(ui, pal, key, &value);
                        }
                    }
                    let critical = arr(&detail, "critical_failures").iter().filter_map(Value::as_str).collect::<Vec<_>>().join(", ");
                    if !critical.is_empty() {
                        about_row(ui, pal, tr("Critical failures"), &critical);
                    }
                    let artifacts = arr(&detail, "artifacts").iter().filter_map(Value::as_str).collect::<Vec<_>>().join(", ");
                    if !artifacts.is_empty() {
                        about_row(ui, pal, tr("Artifacts"), &artifacts);
                    }
                    let error = jstr(&detail, "error");
                    if !error.is_empty() {
                        ui.label(egui::RichText::new(error).color(pal.error));
                    }
                    ui.add_space(6.0);
                    if ui.button(tr("Close")).clicked() {
                        close_sandbox = true;
                    }
                });
        }
        if close_sandbox {
            self.sandbox_detail = None;
        }

        if self.new_run_open {
            let mut open = self.new_run_open;
            egui::Window::new(tr("Start a sandbox run"))
                .collapsible(false)
                .resizable(false)
                .default_width(520.0)
                .open(&mut open)
                .show(ui.ctx(), |ui| {
                    ui.label(egui::RichText::new(tr("This starts a real task. Progress and the final score come from the backend; nothing is simulated.")).size(13.0).color(pal.muted));
                    ui.add_space(6.0);
                    let model_ids: Vec<String> = self.models.iter().map(|m| jstr(m, "id").to_string()).collect();
                    ui.horizontal(|ui| {
                        ui.label(tr("Model"));
                        let picker = egui::ComboBox::from_id_salt("new-run-model").selected_text(truncate(&self.new_run_model, 42)).show_ui(ui, |ui| {
                            for id in &model_ids {
                                ui.selectable_value(&mut self.new_run_model, id.clone(), id);
                            }
                        }).response;
                picker.widget_info(|| egui::WidgetInfo::labeled(egui::Role::ComboBox, true, tr("Model")));
                    });
                    let task_ids: Vec<String> = self.tasks.iter().map(|t| jstr(t, "id").to_string()).collect();
                    ui.horizontal(|ui| {
                        ui.label(tr("Task"));
                        let picker = egui::ComboBox::from_id_salt("new-run-task").selected_text(truncate(&self.new_run_task, 42)).show_ui(ui, |ui| {
                            for id in &task_ids {
                                ui.selectable_value(&mut self.new_run_task, id.clone(), id);
                            }
                        }).response;
                picker.widget_info(|| egui::WidgetInfo::labeled(egui::Role::ComboBox, true, tr("Task")));
                    });
                    ui.horizontal(|ui| {
                        ui.label(tr("Reasoning"));
                        ui.add(egui::TextEdit::singleline(&mut self.new_run_reasoning).desired_width(160.0));
                    });
                    ui.add_space(6.0);
                    if ui.button(tr("Start run")).clicked() {
                        if let Some(port) = self.port {
                            let payload = json!({
                                "task": self.new_run_task,
                                "model": self.new_run_model,
                                "reasoning": self.new_run_reasoning,
                                "min_speed": self.form.min_speed_tok_s.parse::<f64>().unwrap_or(1.0),
                            });
                            match api::send_json(&self.agent, port, "POST", "/api/lab/sandbox-run", Some(&payload)) {
                                Ok(value) => {
                                    self.new_run_message = trf!("Started: {}", serde_json::to_string(&value).unwrap_or_default());
                                    self.refresh();
                                }
                                Err(error) => self.new_run_message = trf!("Failed: {}", error),
                            }
                        }
                    }
                    if !self.new_run_message.is_empty() {
                        ui.label(egui::RichText::new(&self.new_run_message).size(13.0).color(pal.muted));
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

/// Fallback clipboard paste/copy for setups where the platform clipboard
/// integration fails to deliver Ctrl+V/C to egui TextEdit.
/// Paste: only injects when no Paste event is already queued (avoids double paste).
/// Copy: mirrors egui's CopyText output command to the system clipboard.
fn handle_clipboard_shortcuts(ctx: &egui::Context) {
    // Copy fallback: if egui produced a CopyText command, mirror it to system clipboard.
    let copied: Vec<String> = ctx.output_mut(|o| {
        o.commands
            .iter()
            .filter_map(|cmd| {
                if let egui::OutputCommand::CopyText(text) = cmd {
                    Some(text.clone())
                } else {
                    None
                }
            })
            .collect()
    });
    if let Some(text) = copied.last() {
        if !text.is_empty() {
            if let Ok(mut cb) = arboard::Clipboard::new() {
                let _ = cb.set_text(text.clone());
            }
        }
    }

    let wants_keyboard = ctx.egui_wants_keyboard_input();
    let (command, v_pressed) = ctx.input(|i| (i.modifiers.command, i.key_pressed(egui::Key::V)));
    if !command || !wants_keyboard || !v_pressed {
        return;
    }
    let already_has_paste = ctx.input(|i| i.events.iter().any(|e| matches!(e, egui::Event::Paste(_))));
    if already_has_paste {
        return;
    }
    if let Ok(mut cb) = arboard::Clipboard::new() {
        if let Ok(text) = cb.get_text() {
            if !text.is_empty() {
                ctx.input_mut(|i| i.events.push(egui::Event::Paste(text)));
            }
        }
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
        handle_clipboard_shortcuts(&ctx);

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

        let pal = Palette::new(self.dark);
        apply_theme(&ctx, &pal);
        ctx.data_mut(|d| d.insert_temp(egui::Id::unique("refreshing"), self.refreshing));

        egui::Panel::left("nav")
            .resizable(false)
            .exact_size(258.0)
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
                    .inner_margin(egui::Margin::symmetric(24, 12)),
            )
            .show(ui, |ui| {
                self.topbar(ui, &pal);
                let rect = ui.max_rect();
                ui.painter().hline(
                    rect.x_range(),
                    rect.bottom(),
                    Stroke::new(1.0, pal.border),
                );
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
                            View::Runs => self.runs_view(ui, &pal),
                            View::Sandbox => self.sandbox_view(ui, &pal),
                            View::Models => self.models_view(ui, &pal),
                            View::Summaries => self.summaries_view(ui, &pal),
                            View::Compare => self.compare_view(ui, &pal),
                            View::Ladder => self.ladder_view(ui, &pal),
                            View::Prism => self.prism_view(ui, &pal),
                            View::Artifacts => self.artifacts_view(ui, &pal),
                            View::Cli => self.cli_view(ui, &pal),
                            View::Mtp => self.mtp_view(ui, &pal),
                            View::Schedule => self.schedule_view(ui, &pal),
                            View::System => self.system_view(ui, &pal),
                            View::Settings => self.settings_view(ui, &pal),
                        }
                    });
            });

        // Toast notification with slide/fade animation.
        if let Some((text, started)) = self.toast.clone() {
            let age = started.elapsed().as_secs_f32();
            if age < 2.6 {
                let alpha = if reduced {
                    1.0
                } else if age > 2.2 {
                    ((2.6 - age) / 0.4).clamp(0.0, 1.0)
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
                            .corner_radius(egui::CornerRadius::same(10))
                            .inner_margin(egui::Margin::symmetric(16, 9))
                            .show(ui, |ui| {
                                ui.multiply_opacity(alpha);
                                ui.horizontal(|ui| {
                                    let (rect, _) = ui.allocate_exact_size(Vec2::splat(15.0), Sense::hover());
                                    paint_icon(ui.painter(), rect, Icon::Check, pal.bg, 1.9);
                                    ui.label(egui::RichText::new(&text).size(13.0).color(pal.bg));
                                });
                            });
                    });
                ctx.request_repaint_after(Duration::from_millis(16));
            } else {
                self.toast = None;
            }
        }

        self.detail_windows(ui, &pal);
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
            egui::CornerRadius::same((r * s).max(1.0) as u8),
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
        Icon::List => {
            line(&[(8.0, 6.0), (21.0, 6.0)]);
            line(&[(8.0, 12.0), (21.0, 12.0)]);
            line(&[(8.0, 18.0), (21.0, 18.0)]);
            dot(3.4, 6.0, 1.0);
            dot(3.4, 12.0, 1.0);
            dot(3.4, 18.0, 1.0);
        }
        Icon::Flask => {
            line(&[(9.0, 3.0), (15.0, 3.0)]);
            line(&[(10.0, 3.0), (10.0, 9.0)]);
            line(&[(10.0, 9.0), (5.0, 18.0)]);
            line(&[(5.0, 18.0), (6.2, 20.2), (8.6, 21.0), (15.4, 21.0), (17.8, 20.2), (19.0, 18.0)]);
            line(&[(19.0, 18.0), (14.0, 9.0)]);
            line(&[(14.0, 9.0), (14.0, 3.0)]);
            line(&[(7.0, 15.0), (17.0, 15.0)]);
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
        Icon::Folder => {
            line(&[(3.0, 6.0), (3.0, 19.0), (21.0, 19.0), (21.0, 8.0), (12.0, 8.0), (10.0, 6.0), (5.0, 6.0), (3.0, 6.0)]);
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
    ui.painter().rect_filled(rect, egui::CornerRadius::same(9), fill);
    ui.painter().rect_stroke(
        rect,
        egui::CornerRadius::same(9),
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
    let width = 104.0;
    let (rect, response) = ui.allocate_exact_size(Vec2::new(width, 40.0), Sense::click());
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, true, label));
    let id = ui.make_persistent_id(("primary-btn", label, rect.min.x.round() as i32, rect.min.y.round() as i32));
    let hover = animate(ui.ctx(), id, response.hovered(), 0.14);
    if hover > 0.0 && hover < 1.0 {
        ui.ctx().request_repaint();
    }
    let fill = mix_color(pal.accent, pal.accent.linear_multiply(0.88), hover);
    ui.painter().rect_filled(rect, egui::CornerRadius::same(9), fill);
    let fg = pal.accent_text;
    let content_y = rect.center().y;
    if let Some(icon) = icon {
        let icon_rect = Rect::from_center_size(Pos2::new(rect.left() + 20.0, content_y), Vec2::splat(15.0));
        paint_icon(ui.painter(), icon_rect, icon, fg, 2.0);
    }
    ui.painter().text(
        Pos2::new(rect.left() + if icon.is_some() { 34.0 } else { 14.0 }, content_y),
        Align2::LEFT_CENTER,
        label,
        FontId::proportional(13.5),
        fg,
    );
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
    ui.painter().rect_filled(rect, egui::CornerRadius::same(8), fill);
    ui.painter().rect_stroke(
        rect,
        egui::CornerRadius::same(8),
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
        .corner_radius(egui::CornerRadius::same(8))
        .inner_margin(egui::Margin::symmetric(10, 5))
        .show(ui, |ui| {
            ui.horizontal(|ui| {
                let (rect, _) = ui.allocate_exact_size(Vec2::splat(14.0), Sense::hover());
                paint_icon(ui.painter(), rect, icon, color, 1.75);
                ui.label(egui::RichText::new(text).size(13.0).color(pal.text));
            });
        });
}

fn sidebar_settings_button(ui: &mut egui::Ui, pal: &Palette, active: bool) -> bool {
    let (rect, response) = ui.allocate_exact_size(Vec2::new(ui.available_width(), 34.0), Sense::click());
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, true, tr("Settings")));
    let id = ui.make_persistent_id("sidebar-settings");
    let hover = animate(ui.ctx(), id, response.hovered(), 0.15);
    let activate = animate(ui.ctx(), id.with("active"), active, 0.18);
    if (hover > 0.0 && hover < 1.0) || (activate > 0.0 && activate < 1.0) {
        ui.ctx().request_repaint();
    }
    let base = mix_color(pal.sidebar, Color32::from_rgb(255, 255, 255), 0.06);
    let fill = mix_color(base, Color32::from_rgb(255, 255, 255), hover * 0.05);
    let border = mix_color(
        mix_color(pal.sidebar, Color32::from_rgb(255, 255, 255), 0.12),
        pal.lime,
        activate,
    );
    let fg = if active {
        pal.lime
    } else {
        mix_color(Color32::from_rgb(0xe7, 0xe9, 0xe4), pal.lime, hover * 0.5)
    };
    ui.painter().rect_filled(rect, egui::CornerRadius::same(9), fill);
    ui.painter().rect_stroke(
        rect,
        egui::CornerRadius::same(9),
        Stroke::new(1.0, border),
        egui::StrokeKind::Inside,
    );
    let icon_rect = Rect::from_center_size(Pos2::new(rect.center().x - 34.0, rect.center().y), Vec2::splat(16.0));
    paint_icon(ui.painter(), icon_rect, Icon::Settings, fg, 1.75);
    ui.painter().text(
        Pos2::new(rect.center().x - 20.0, rect.center().y),
        Align2::LEFT_CENTER,
        tr("Settings"),
        FontId::proportional(13.0),
        fg,
    );
    response.clicked()
}

fn sidebar_item(ui: &mut egui::Ui, pal: &Palette, icon: Icon, label: &str, active: bool, badge: Option<&str>) -> bool {
    let width = ui.available_width();
    let (rect, response) = ui.allocate_exact_size(Vec2::new(width, 34.0), Sense::click());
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
    ui.painter().rect_filled(rect, egui::CornerRadius::same(9), fill);
    if active {
        let marker = Rect::from_min_size(
            rect.min + Vec2::new(0.0, 8.0),
            Vec2::new(3.0, rect.height() - 16.0),
        );
        ui.painter().rect_filled(marker, egui::CornerRadius::same(2), pal.lime);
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
            Pos2::new(rect.right() - 22.0, rect.center().y),
            Vec2::new(32.0, 20.0),
        );
        ui.painter().rect_filled(badge_rect, egui::CornerRadius::same(10), badge_bg);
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
    ui.horizontal(|ui| {
        let (rect, _) = ui.allocate_exact_size(Vec2::new(12.0, 16.0), Sense::hover());
        let color = if online { pal.success } else { pal.error };
        if online {
            ui.painter().circle_filled(rect.center(), 6.0, color.linear_multiply(0.12));
        }
        ui.painter().circle_filled(rect.center(), 3.5, color);
        ui.label(egui::RichText::new(text).size(13.0).color(pal.sidebar_muted));
    });
}

fn badge(ui: &mut egui::Ui, pal: &Palette, text: &str, fg: Color32, bg: Color32) {
    let _ = pal;
    egui::Frame::NONE
        .fill(bg)
        .corner_radius(egui::CornerRadius::same(6))
        .inner_margin(egui::Margin::symmetric(8, 3))
        .show(ui, |ui| {
            ui.horizontal(|ui| {
                ui.spacing_mut().item_spacing.x = 5.0;
                let (rect, _) = ui.allocate_exact_size(Vec2::splat(6.0), Sense::hover());
                ui.painter().circle_filled(rect.center(), 2.6, fg);
                ui.label(egui::RichText::new(text).size(13.0).strong().color(fg));
            });
        });
}

fn panel<R>(ui: &mut egui::Ui, pal: &Palette, title: &str, subtitle: &str, add: impl FnOnce(&mut egui::Ui) -> R) -> R {
    egui::Frame::NONE
        .fill(pal.card)
        .stroke(Stroke::new(1.0, pal.border))
        .corner_radius(egui::CornerRadius::same(16))
        .inner_margin(egui::Margin::same(16))
        .show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.horizontal(|ui| {
                ui.vertical(|ui| {
                    ui.label(egui::RichText::new(title).strong().size(15.0).color(pal.text));
                    if !subtitle.is_empty() {
                        ui.label(egui::RichText::new(subtitle).size(13.0).color(pal.muted));
                    }
                });
            });
            if !subtitle.is_empty() {
                ui.add_space(6.0);
            }
            ui.add_space(6.0);
            add(ui)
        })
        .inner
}

fn notice(ui: &mut egui::Ui, pal: &Palette, text: &str) {
    egui::Frame::NONE
        .fill(pal.card)
        .stroke(Stroke::new(1.0, pal.border))
        .corner_radius(egui::CornerRadius::same(12))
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
    egui::Frame::NONE
        .fill(pal.card)
        .stroke(Stroke::new(1.0, pal.border))
        .corner_radius(egui::CornerRadius::same(12))
        .inner_margin(egui::Margin::same(12))
        .show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.label(egui::RichText::new(label).size(13.0).strong().color(pal.muted));
            ui.horizontal(|ui| {
                ui.label(display_text(value, 30.0).strong().color(pal.text));
                if !unit.is_empty() {
                    ui.label(egui::RichText::new(unit).size(13.0).color(pal.muted));
                }
            });
            if !sub.is_empty() {
                ui.label(egui::RichText::new(sub).size(13.0).color(pal.muted));
            }
        });
}

fn empty_state(ui: &mut egui::Ui, pal: &Palette, text: &str) {
    egui::Frame::NONE
        .fill(pal.card_alt)
        .corner_radius(egui::CornerRadius::same(12))
        .inner_margin(egui::Margin::same(20))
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
    painter.rect_filled(rect, egui::CornerRadius::same(10), pal.card_alt);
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

fn donut_chart(ui: &mut egui::Ui, pal: &Palette, counts: &[(String, usize)], height: f32) {
    if counts.is_empty() {
        empty_state(ui, pal, tr("No runs yet."));
        return;
    }
    ui.horizontal(|ui| {
        let (response, painter) = ui.allocate_painter(Vec2::new(150.0, height), Sense::hover());
        let center = response.rect.center();
        let radius = 46.0_f32;
        let total: usize = counts.iter().map(|(_, n)| *n).sum();
        let mut start = -std::f32::consts::FRAC_PI_2;
        for (index, (_, count)) in counts.iter().enumerate() {
            let sweep = std::f32::consts::TAU * *count as f32 / total.max(1) as f32;
            let steps = ((sweep / 0.08).ceil() as usize).max(2);
            let arc: Vec<egui::Pos2> = (0..=steps)
                .map(|step| {
                    let angle = start + sweep * step as f32 / steps as f32;
                    egui::pos2(center.x + radius * angle.cos(), center.y + radius * angle.sin())
                })
                .collect();
            painter.add(egui::Shape::line(arc, Stroke::new(17.0, pal.chart(index))));
            start += sweep;
        }
        painter.circle_filled(center, 27.0, pal.card_alt);
        painter.text(center, Align2::CENTER_CENTER, total.to_string(), FontId::proportional(18.0), pal.text);
        ui.add_space(4.0);
        ui.vertical(|ui| {
            for (index, (label, count)) in counts.iter().take(7).enumerate() {
                ui.horizontal(|ui| {
                    let (rect, _) = ui.allocate_exact_size(Vec2::new(9.0, 9.0), Sense::hover());
                    ui.painter().circle_filled(rect.center(), 3.5, pal.chart(index));
                    ui.label(egui::RichText::new(truncate(label, 24)).size(13.0));
                    ui.label(egui::RichText::new(format!("{count} · {:.0}%", *count as f32 / total as f32 * 100.0)).size(13.0).color(pal.muted));
                });
            }
        });
    });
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

fn field(ui: &mut egui::Ui, label: &str, value: &mut String) {
    ui.vertical(|ui| {
        let name = ui.label(egui::RichText::new(label).size(13.0)).id;
        ui.add(egui::TextEdit::singleline(value).desired_width(f32::INFINITY)).labelled_by(name);
    });
}

/// A key is typed hidden and never shown again once it is saved.
fn secret_field(ui: &mut egui::Ui, label: &str, value: &mut String, saved: bool) {
    ui.vertical(|ui| {
        let name = ui.label(egui::RichText::new(label).size(13.0)).id;
        let hint = if saved { tr("A key is saved. Type a new one to replace it.") } else { tr("Not set") };
        ui.add(egui::TextEdit::singleline(value).password(true).hint_text(hint).desired_width(f32::INFINITY)).labelled_by(name);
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
    egui::Grid::new(format!("mtp_{builtin}")).num_columns(5).striped(true).spacing([12.0, 5.0]).show(ui, |ui| {
        for header in [tr("Model"), "MTP", tr("Tested"), tr("Speedup"), tr("Recommendation")] {
            ui.label(egui::RichText::new(header).size(13.0).strong().color(pal.muted));
        }
        ui.end_row();
        for row in rows {
            ui.label(egui::RichText::new(truncate(jstr(row, "model"), 38)).strong().size(13.0));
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

    fn refreshed(settings: Value) -> RefreshData {
        RefreshData {
            version: "1.0.0".into(),
            models: Vec::new(),
            runs: Vec::new(),
            sandbox_runs: Vec::new(),
            status: Value::Null,
            stats: Value::Null,
            loaded: Value::Null,
            settings,
            prism: Value::Null,
            prism_outputs: Vec::new(),
            mtp_models: Vec::new(),
            schedule_jobs: Vec::new(),
            schedule_quiet: Value::Null,
            ladder: Vec::new(),
            tasks: Vec::new(),
            errors: Vec::new(),
        }
    }

    fn app() -> NativeApp {
        let mut app = NativeApp::new();
        app.apply_refresh(refreshed(saved()));
        app
    }

    #[test]
    fn a_refresh_keeps_unsaved_edits() {
        let mut app = app();
        assert!(!app.unsaved());
        app.form.timeout_seconds = "600".into();
        app.apply_refresh(refreshed(saved()));
        assert_eq!(app.form.timeout_seconds, "600");
        assert!(app.unsaved());
    }

    #[test]
    fn a_refresh_shows_values_changed_elsewhere() {
        let mut app = app();
        let mut other = saved();
        other["timeout_seconds"] = json!(450);
        app.apply_refresh(refreshed(other));
        assert_eq!(app.form.timeout_seconds, "450");
        assert!(!app.unsaved());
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
        for dark in [false, true] {
            let p = Palette::new(dark);
            let text = [
                ("text/bg", p.text, p.bg), ("text/card", p.text, p.card), ("text/card_alt", p.text, p.card_alt),
                ("text/input", p.text, p.input_bg), ("muted/bg", p.muted, p.bg), ("muted/card", p.muted, p.card),
                ("muted/card_alt", p.muted, p.card_alt), ("muted/input", p.muted, p.input_bg),
                ("accent/bg", p.accent, p.bg), ("accent/card", p.accent, p.card), ("accent/card_alt", p.accent, p.card_alt),
                ("accent_text/accent", p.accent_text, p.accent), ("lime_ink/lime", p.lime_ink, p.lime),
                ("sidebar_text", p.sidebar_text, p.sidebar), ("sidebar_muted", p.sidebar_muted, p.sidebar),
                ("success/bg", p.success, p.bg), ("success/card", p.success, p.card), ("success/success_bg", p.success, p.success_bg),
                ("error/bg", p.error, p.bg), ("error/card", p.error, p.card), ("error/error_bg", p.error, p.error_bg),
                ("warn/card", p.warn, p.card), ("warn/warn_bg", p.warn, p.warn_bg), ("toast", p.bg, p.text),
            ];
            let mut parts: Vec<(String, Color32, Color32)> = (0..5).map(|i| (format!("chart {i}"), p.chart(i), p.card)).collect();
            parts.push(("icon in the guide".into(), p.card, p.success));
            for (name, a, b) in text {
                println!("{} {name} {:.2}", if dark { "dark" } else { "light" }, contrast(a, b));
                if contrast(a, b) < 4.5 {
                    problems.push(format!("dark={dark} {name}: {:.2}", contrast(a, b)));
                }
            }
            for (name, a, b) in parts {
                if contrast(a, b) < 3.0 {
                    problems.push(format!("dark={dark} {name}: {:.2}", contrast(a, b)));
                }
            }
        }
        assert!(problems.is_empty(), "{}", problems.join("\n"));
    }

    #[test]
    fn choices_survive_a_restart() {
        let prefs = Prefs { scale: 1.25, dark: Some(true), lang: Some(Lang::Sk), reduced_motion: Some(true), guide: Some(false) };
        assert_eq!(Prefs::parse(&prefs.to_json().to_string()), prefs);
        // A file of an older version, or a broken one, means "like the system".
        assert_eq!(Prefs::parse(r#"{"scale":1.1,"dark":null}"#).lang, None);
        assert_eq!(Prefs::parse("broken").reduced_motion, None);
    }

    /// Draws every page with invented data. Set `SCREENSHOTS` to a folder to
    /// keep the pictures.
    #[test]
    fn every_page_draws_without_an_engine_problem() {
        let folder = std::env::var_os("SCREENSHOTS").map(std::path::PathBuf::from);
        for (dark, lang) in [(false, Lang::En), (true, Lang::En), (false, Lang::Sk), (true, Lang::Sk)] {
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
                    image.save(folder.join(format!("{name}-{}{}.png", if dark { "dark" } else { "light" }, if lang == Lang::Sk { "-sk" } else { "" }))).expect("save");
                }
            };
            keep(&mut harness, "starting".into());
            harness.state_mut().engine = EngineState::Failed("The engine is missing. Download the complete package again.".into());
            keep(&mut harness, "failed".into());
            let state = harness.state_mut();
            state.apply_refresh(refreshed(saved()));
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
                    "status": "completed", "passed": i % 5 != 0, "final_score": 0.62 + (i * 7 % 18) as f64 / 50.0,
                    "generation_tok_s": 24.0 + (i % 3) as f64 * 17.0 + i as f64 / 3.0, "prefill_tok_s": 410.0 + i as f64 * 9.0,
                    "duration_s": 38.0 + i as f64 * 4.0, "settings": {"context_length": 8192},
                    "ts": iso_time(1_780_000_000 + i as i64 * 40_000)
                }))
                .collect();
            // Port 9 is never contacted: drawing alone sends no request.
            state.port = Some(9);
            for (index, view) in View::ALL.into_iter().enumerate() {
                harness.state_mut().view = view;
                harness.state_mut().view_started = Instant::now() - Duration::from_secs(1);
                keep(&mut harness, format!("page-{index:02}"));
            }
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
            harness.state_mut().run_detail = Some(harness.state().search_run.result.clone());
            keep(&mut harness, "run-detail".into());
            harness.state_mut().run_detail = None;
            harness.state_mut().new_run_open = true;
            keep(&mut harness, "new-run".into());
            harness.state_mut().new_run_open = false;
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
    }
}
