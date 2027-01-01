//! The page that finds the best settings of a model: choose, follow, stop.
//!
//! The engine does the work and sets the limits (`POST /api/optimize`); this
//! page offers only values it accepts and shows its refusal as it is.

use super::*;

/// The engine refuses a lower quality: such a winner is not trustworthy.
const LOWEST_QUALITY: f64 = 0.90;
const CONTEXTS: [i64; 8] = [2048, 4096, 8192, 16384, 32768, 65536, 131_072, 262_144];
/// The offered sizes, ending with the largest one the model itself takes.
fn contexts(limit: Option<i64>) -> Vec<i64> {
    let limit = limit.filter(|limit| *limit > 0);
    let mut sizes: Vec<i64> = CONTEXTS.into_iter().filter(|size| *size < limit.unwrap_or(i64::MAX)).collect();
    sizes.extend(limit);
    sizes
}

const PROFILES: [&str; 4] = ["balanced", "speed", "quality", "context"];
const PRESETS: [&str; 3] = ["quick", "standard", "thorough"];

pub(super) enum SearchMsg {
    Started(Result<Value, String>),
    Progress(String, Result<Value, String>),
    Finished(Value),
    Stopped(Result<Value, String>),
}

pub(super) struct Search {
    pub model: String,
    pub profile: String,
    pub preset: String,
    pub quality: f64,
    pub context: i64,
    pub min_speed: f64,
    touched: bool,
    pub run_id: Option<String>,
    starting: bool,
    stopping: bool,
    asking: bool,
    asked: Option<Instant>,
    pub progress: Value,
    pub result: Value,
    pub error: String,
}

impl Default for Search {
    fn default() -> Self {
        Self {
            model: String::new(),
            profile: "balanced".into(),
            preset: "standard".into(),
            quality: 0.97,
            context: 32768,
            min_speed: 2.0,
            touched: false,
            run_id: None,
            starting: false,
            stopping: false,
            asking: false,
            asked: None,
            progress: Value::Null,
            result: Value::Null,
            error: String::new(),
        }
    }
}

impl Search {
    pub fn active(&self) -> bool {
        self.starting || self.run_id.is_some()
    }

    /// Drawing tests must not ask an engine.
    #[cfg(test)]
    pub fn hold(&mut self) {
        self.asking = true;
    }

    /// The request of the page; everything it leaves out is taken from Settings.
    pub fn request(&self) -> Value {
        json!({
            "model_id": self.model,
            "profile": self.profile,
            "run_preset": self.preset,
            "quality_threshold": (self.quality.clamp(LOWEST_QUALITY, 1.0) * 100.0).round() / 100.0,
            "min_generation_tok_s": self.min_speed.max(0.0),
            "advanced_settings": { "min_context": self.context.min(2048), "max_context": self.context },
        })
    }
}

fn is_running(status: &str) -> bool {
    matches!(status, "running" | "resumed" | "pending" | "paused")
}

fn can_search(model: &Value) -> bool {
    !jstr(model, "id").to_ascii_lowercase().contains("embed") && jstr(model, "type") != "embedding"
}

/// Ask the engine; its refusal becomes the error text.
pub(super) fn ask(port: u16, method: &str, path: &str, body: Option<&Value>) -> Result<Value, String> {
    let value = api::send_json(&api::component_agent(), port, method, path, body)?;
    match refusal(&value) {
        Some(reason) => Err(tr_any(&reason)),
        None => Ok(value),
    }
}

impl NativeApp {
    /// After a refresh: take over saved values and a search that already runs.
    pub(super) fn search_refreshed(&mut self) {
        if !self.search_run.touched {
            if let Some(profile) = PROFILES.iter().find(|name| **name == self.saved_form.default_profile) {
                self.search_run.profile = (*profile).to_string();
            }
            if let Ok(quality) = self.saved_form.default_quality_threshold.parse::<f64>() {
                self.search_run.quality = quality.clamp(LOWEST_QUALITY, 1.0);
            }
        }
        if self.search_run.model.is_empty() {
            if let Some(model) = self.models.iter().find(|model| can_search(model)) {
                self.search_run.model = jstr(model, "id").to_string();
            }
        }
        if !self.search_run.active() {
            let running = self.runs.iter().find(|run| is_running(jstr(run, "status")) && !jbool(run, "stale"));
            if let Some(run) = running {
                self.search_run.run_id = Some(jstr(run, "id").to_string());
                self.search_run.model = path_of(run, &["model", "id"]);
            }
        }
    }

    pub(super) fn start_search(&mut self) {
        let Some(port) = self.port else { return };
        if self.search_run.active() || self.search_run.model.is_empty() {
            return;
        }
        self.search_run.starting = true;
        self.search_run.error.clear();
        self.search_run.progress = Value::Null;
        self.search_run.result = Value::Null;
        let (tx, body) = (self.tx.clone(), self.search_run.request());
        thread::spawn(move || {
            let answer = ask(port, "POST", "/api/optimize", Some(&body));
            let _ = tx.send(WorkerMsg::Search(SearchMsg::Started(answer)));
        });
    }

    pub(super) fn stop_search(&mut self) {
        let (Some(port), Some(id)) = (self.port, self.search_run.run_id.clone()) else { return };
        self.search_run.stopping = true;
        let tx = self.tx.clone();
        thread::spawn(move || {
            let answer = ask(port, "POST", &format!("/api/optimize/{}/cancel", api::encode_segment(&id)), None);
            let _ = tx.send(WorkerMsg::Search(SearchMsg::Stopped(answer)));
        });
    }

    /// Ask for the progress every two seconds while a search runs.
    pub(super) fn follow_search(&mut self, ctx: &egui::Context) {
        let (Some(port), Some(id)) = (self.port, self.search_run.run_id.clone()) else { return };
        ctx.request_repaint_after(Duration::from_millis(500));
        if self.search_run.asking || self.search_run.asked.is_some_and(|at| at.elapsed() < Duration::from_secs(2)) {
            return;
        }
        self.search_run.asking = true;
        self.search_run.asked = Some(Instant::now());
        let tx = self.tx.clone();
        thread::spawn(move || {
            let path = format!("/api/optimize/{}/progress", api::encode_segment(&id));
            let answer = ask(port, "GET", &path, None);
            let _ = tx.send(WorkerMsg::Search(SearchMsg::Progress(id, answer)));
        });
    }

    pub(super) fn search_message(&mut self, message: SearchMsg) {
        match message {
            SearchMsg::Started(Ok(run)) => {
                self.search_run.starting = false;
                self.search_run.run_id = Some(jstr(&run, "id").to_string());
                self.search_run.asked = None;
            }
            SearchMsg::Started(Err(reason)) => {
                self.search_run.starting = false;
                self.search_run.error = reason;
            }
            SearchMsg::Stopped(Err(reason)) => {
                self.search_run.stopping = false;
                self.search_run.error = reason;
            }
            SearchMsg::Stopped(Ok(_)) => self.search_run.asked = None,
            SearchMsg::Progress(id, answer) => {
                self.search_run.asking = false;
                if self.search_run.run_id.as_deref() != Some(id.as_str()) {
                    return;
                }
                match answer {
                    Ok(progress) => {
                        // The engine names the final state once the search has ended.
                        let status = jstr(&progress, "status");
                        let ended = !status.is_empty() && !is_running(status);
                        self.search_run.error.clear();
                        self.search_run.progress = progress;
                        if ended {
                            self.search_ended(id);
                        }
                    }
                    Err(reason) => self.search_run.error = reason,
                }
            }
            SearchMsg::Finished(run) => self.search_run.result = run,
        }
    }

    fn search_ended(&mut self, id: String) {
        self.search_run.run_id = None;
        self.search_run.stopping = false;
        self.push_toast(tr("The search has ended"));
        self.refresh();
        let Some(port) = self.port else { return };
        let tx = self.tx.clone();
        thread::spawn(move || {
            let path = format!("/api/runs/{}", api::encode_segment(&id));
            if let Ok(run) = ask(port, "GET", &path, None) {
                let _ = tx.send(WorkerMsg::Search(SearchMsg::Finished(run)));
            }
        });
    }

    pub(super) fn search_view(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        self.page_header(ui, pal, tr("Tries many settings of one model on this computer and keeps the fastest one that still answers well."));
        self.search_form(ui, pal);
        ui.add_space(10.0);
        if !self.search_run.error.is_empty() {
            toast_line(ui, pal, Icon::Alert, &self.search_run.error, pal.error);
            ui.add_space(6.0);
        }
        if self.search_run.active() {
            self.search_progress(ui, pal);
        } else if self.search_run.result.is_object() {
            self.search_result(ui, pal);
        }
    }

    fn search_form(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        let active = self.search_run.active();
        let mut start = false;
        let limit = self
            .models
            .iter()
            .find(|model| jstr(model, "id") == self.search_run.model)
            .and_then(|model| ji(model, "context_limit"));
        let sizes = contexts(limit);
        let before = self.search_run.request();
        panel(ui, pal, tr("What to search"), tr("The model must not be loaded in another program at the same time"), |ui| {
            if self.models.iter().filter(|model| can_search(model)).count() == 0 {
                empty_state(ui, pal, tr("No model found. Start your model program and download a model first."));
                return;
            }
            let search = &mut self.search_run;
            ui.add_enabled_ui(!active, |ui| {
                egui::Grid::new("search-form").num_columns(2).spacing([18.0, 9.0]).show(ui, |ui| {
                    ui.label(tr("Model"));
                    named_combo(ui, "search-model", tr("Model"), &truncate(&search.model, 60), |ui| {
                        for model in self.models.iter().filter(|model| can_search(model)) {
                            let id = jstr(model, "id");
                            let name = match ji(model, "context_limit") {
                                Some(limit) => format!("{id} · {}", trf!("up to {} tokens", limit)),
                                None => id.to_string(),
                            };
                            ui.selectable_value(&mut search.model, id.to_string(), name);
                        }
                    });
                    ui.end_row();
                    ui.label(tr("What matters most"));
                    named_combo(ui, "search-profile", tr("What matters most"), &profile_label(&search.profile), |ui| {
                        for profile in PROFILES {
                            ui.selectable_value(&mut search.profile, profile.into(), profile_label(profile));
                        }
                    });
                    ui.end_row();
                    ui.label(tr("How thorough"));
                    named_combo(ui, "search-preset", tr("How thorough"), preset_label(&search.preset), |ui| {
                        for preset in PRESETS {
                            ui.selectable_value(&mut search.preset, preset.into(), preset_label(preset));
                        }
                    });
                    ui.end_row();
                    ui.label(tr("Largest context to try"));
                    search.context = search.context.min(sizes.last().copied().unwrap_or(search.context));
                    named_combo(ui, "search-context", tr("Largest context to try"), &trf!("{} tokens", search.context), |ui| {
                        for context in sizes {
                            let name = if Some(context) == limit { trf!("{} tokens (the most this model supports)", context) } else { trf!("{} tokens", context) };
                            ui.selectable_value(&mut search.context, context, name);
                        }
                    });
                    ui.end_row();
                    ui.label("");
                    ui.horizontal(|ui| {
                        let text = match limit {
                            Some(limit) => trf!("This model supports up to {} tokens.", limit),
                            None => tr("The model program did not say how much context this model supports.").to_string(),
                        };
                        ui.label(egui::RichText::new(text).size(13.0).color(pal.muted));
                        if let Some(limit) = limit.filter(|limit| *limit != search.context) {
                            if ui.button(tr("Use the maximum")).clicked() {
                                search.context = limit;
                            }
                        }
                    });
                    ui.end_row();
                    let name = ui.label(tr("Lowest accepted quality")).id;
                    ui.visuals_mut().widgets.inactive.bg_fill = pal.border; // the rail
                    ui.add(egui::Slider::new(&mut search.quality, LOWEST_QUALITY..=1.0).trailing_fill(true).step_by(0.01).fixed_decimals(2)).labelled_by(name);
                    ui.end_row();
                    let name = ui.label(tr("Lowest accepted speed")).id;
                    ui.add(egui::DragValue::new(&mut search.min_speed).range(0.0..=200.0).speed(0.5).suffix(" tok/s")).labelled_by(name);
                    ui.end_row();
                });
                ui.add_space(8.0);
                if primary_button(ui, pal, Some(Icon::Play), if search.starting { tr("Starting…") } else { tr("Start") }) && !active {
                    start = true;
                }
            });
            ui.add_space(8.0);
            notice(ui, pal, tr("A search takes from several minutes to a few hours and uses the graphics card fully. Closing this window stops it."));
        });
        if self.search_run.request() != before {
            self.search_run.touched = true;
        }
        if start {
            self.start_search();
        }
    }

    fn search_progress(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        let mut stop = false;
        let progress = &self.search_run.progress;
        let title = trf!("Searching: {}", model_short(&self.search_run.model));
        panel(ui, pal, &title, tr("Numbers come from the engine; the total can change during the search"), |ui| {
            let (done, total) = (ji(progress, "configs_tested").unwrap_or(0), ji(progress, "configs_total").unwrap_or(0));
            let share = jf(progress, "progress").unwrap_or(0.0) as f32 / 100.0;
            let step = match jstr(progress, "stage") {
                "" => tr("Preparing the model…").to_string(),
                stage => trf!("Step: {}", tr_any(stage)),
            };
            ui.label(egui::RichText::new(step).strong().size(14.0).color(pal.text));
            ui.add_space(6.0);
            let name = trf!("{} of {} settings tried", done, total);
            ui.add(egui::ProgressBar::new(share).fill(pal.accent).desired_height(10.0).corner_radius(5.0))
                .widget_info(|| egui::WidgetInfo::labeled(egui::Role::ProgressIndicator, true, name.clone()));
            ui.add_space(4.0);
            ui.label(egui::RichText::new(&name).size(13.0).color(pal.muted));
            ui.add_space(8.0);
            about_row(ui, pal, tr("Accepted"), &ji(progress, "configs_passed").unwrap_or(0).to_string());
            about_row(ui, pal, tr("Rejected or failed"), &["configs_failed", "configs_oom", "configs_timeouts"].iter().filter_map(|key| ji(progress, key)).sum::<i64>().to_string());
            about_row(ui, pal, tr("Best speed so far"), &speed(jf(progress, "current_speed").filter(|value| *value > 0.0)));
            about_row(ui, pal, tr("Running for"), &trf!("{} min", (jf(progress, "elapsed_s").unwrap_or(0.0) / 60.0) as i64));
            ui.add_space(8.0);
            if self.search_run.stopping {
                ui.label(egui::RichText::new(tr("Stopping after the measurement that is running…")).size(13.0).color(pal.muted));
            } else if self.search_run.run_id.is_some() && ui.button(tr("Stop the search")).clicked() {
                stop = true;
            }
        });
        if stop {
            self.stop_search();
        }
    }

    fn search_result(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        let run = self.search_run.result.clone();
        let found = jbool(&run, "has_validated_winner");
        panel(ui, pal, tr("Result"), &model_short(&path_of(&run, &["model", "id"])), |ui| {
            let text = match (found, jstr(&run, "status")) {
                (true, _) => tr("Best settings found and checked again."),
                (_, "cancelled" | "interrupted") => tr("The search was stopped before a winner was checked."),
                (_, "failed" | "error") => tr("The search failed."),
                _ => tr("No settings were good enough. Try a lower quality or a smaller context."),
            };
            ui.label(egui::RichText::new(text).strong().size(14.0).color(if found { pal.success } else { pal.text }));
            ui.add_space(6.0);
            if found {
                about_row(ui, pal, tr("Speed"), &speed(jf(&run, "best_gen_tok_s")));
                about_row(ui, pal, tr("Quality"), &fmt_num(jf(&run, "best_quality"), 2));
                about_row(ui, pal, tr("Context"), &fmt_context(ji(&run, "best_context_length")));
            }
            let error = jstr(&run, "error");
            if !error.is_empty() {
                ui.label(egui::RichText::new(error).size(13.0).color(pal.error));
            }
            ui.add_space(6.0);
            if ui.button(tr("Show details")).clicked() {
                self.clear_filters();
                self.results.select(jstr(&run, "id").to_string());
                self.view = View::Results;
            }
        });
    }

    // ------------------------------------------------------------------
    // First steps
    // ------------------------------------------------------------------

    /// The guide shows itself until the first run exists; Settings can bring it back.
    pub(super) fn guide_visible(&self) -> bool {
        self.guide.unwrap_or(self.runs.is_empty() && self.sandbox_runs.is_empty())
    }

    pub(super) fn guide_panel(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        let (_, online, _) = self.status_probe();
        let has_model = self.models.iter().any(can_search);
        let has_run = !self.runs.is_empty() || !self.sandbox_runs.is_empty();
        let (mut refresh, mut search, mut hide) = (false, false, false);
        panel(ui, pal, tr("First steps"), tr("Three steps from an empty computer to your first result"), |ui| {
            guide_step(ui, pal, 1, online, tr("Start the program that runs your models"), |ui| {
                ui.label(egui::RichText::new(tr("Install LM Studio, open it and turn on its server under Developer.")).size(13.0).color(pal.muted));
                ui.hyperlink_to(tr("Get LM Studio"), "https://lmstudio.ai");
            });
            guide_step(ui, pal, 2, has_model, tr("Download a model"), |ui| {
                ui.label(egui::RichText::new(tr("Choose one that is smaller than the memory of your graphics card, then check again.")).size(13.0).color(pal.muted));
                refresh = ui.button(tr("Check again")).clicked();
            });
            guide_step(ui, pal, 3, has_run, tr("Find the best settings"), |ui| {
                ui.label(egui::RichText::new(tr("The program tries the settings for you. A quick search is enough for the start.")).size(13.0).color(pal.muted));
                search = ui.button(tr("Open the search")).clicked();
            });
            hide = ui.button(tr("Hide the guide")).clicked();
        });
        if refresh {
            self.refresh();
        }
        if search {
            self.search_run.preset = "quick".into();
            self.view = View::Search;
        }
        if hide {
            self.guide = Some(false);
        }
    }
}

fn guide_step(ui: &mut egui::Ui, pal: &Palette, number: u8, done: bool, title: &str, add: impl FnOnce(&mut egui::Ui)) {
    ui.horizontal_top(|ui| {
        let (rect, _) = ui.allocate_exact_size(Vec2::splat(26.0), Sense::hover());
        ui.painter().circle_filled(rect.center(), 13.0, if done { pal.success } else { pal.accent });
        let ink = if done { pal.card } else { pal.accent_text };
        if done {
            paint_icon(ui.painter(), rect.shrink(6.0), Icon::Check, ink, 2.0);
        } else {
            ui.painter().text(rect.center(), Align2::CENTER_CENTER, number, FontId::proportional(14.0), ink);
        }
        ui.vertical(|ui| {
            let title = if done { trf!("{} (done)", title) } else { title.to_string() };
            ui.label(egui::RichText::new(title).strong().size(14.0).color(pal.text));
            if !done {
                add(ui);
            }
        });
    });
    ui.add_space(8.0);
}

pub(super) fn named_combo(ui: &mut egui::Ui, id: &str, name: &str, selected: &str, add: impl FnOnce(&mut egui::Ui)) {
    let picker = egui::ComboBox::from_id_salt(id).width(260.0).selected_text(selected).show_ui(ui, add).response;
    picker.widget_info(|| egui::WidgetInfo::labeled(egui::Role::ComboBox, true, name));
}

fn speed(value: Option<f64>) -> String {
    value.map_or_else(|| "—".into(), |value| format!("{value:.1} tok/s"))
}

pub(super) fn profile_label(profile: &str) -> String {
    match profile {
        "balanced" => tr("Balance of speed and quality").to_string(),
        "speed" => tr("Speed").to_string(),
        "quality" => tr("Quality of the answers").to_string(),
        "context" => tr("Long texts (large context)").to_string(),
        other => tr_any(other),
    }
}

fn preset_label(preset: &str) -> &'static str {
    match preset {
        "quick" => tr("Quick"),
        "thorough" => tr("Thorough"),
        _ => tr("Standard"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn app() -> NativeApp {
        let mut app = NativeApp::new();
        app.models = vec![json!({"id": "text-embed-x", "type": "embedding"}), json!({"id": "demo", "type": "llm"})];
        app.search_refreshed();
        app
    }

    #[test]
    fn the_request_stays_inside_the_limits_of_the_engine() {
        let mut app = app();
        assert_eq!(app.search_run.model, "demo");
        app.search_run.quality = 0.2;
        app.search_run.min_speed = -3.0;
        app.search_run.context = 2048;
        let request = app.search_run.request();
        assert_eq!(request["quality_threshold"], json!(0.9));
        assert_eq!(request["min_generation_tok_s"], json!(0.0));
        assert_eq!(request["advanced_settings"], json!({"min_context": 2048, "max_context": 2048}));
        // Saved repeat counts are used only when the request does not name them.
        assert!(request["advanced_settings"].get("benchmark_repetitions").is_none());
    }

    #[test]
    fn the_largest_context_of_the_model_is_offered() {
        assert_eq!(contexts(Some(40960)), [2048, 4096, 8192, 16384, 32768, 40960]);
        assert_eq!(contexts(Some(1_048_576)).last(), Some(&1_048_576));
        assert_eq!(contexts(Some(1024)), [1024]);
        assert_eq!(contexts(None), CONTEXTS);
    }

    #[test]
    fn a_search_is_followed_until_the_engine_names_its_end() {
        let mut app = app();
        app.search_message(SearchMsg::Started(Ok(json!({"id": "r1"}))));
        assert!(app.search_run.active());
        app.search_message(SearchMsg::Progress("r1".into(), Ok(json!({"stage": "validation", "configs_tested": 3}))));
        assert!(app.search_run.active());
        app.search_message(SearchMsg::Progress("other".into(), Ok(json!({"status": "failed"}))));
        assert!(app.search_run.active());
        app.search_message(SearchMsg::Progress("r1".into(), Ok(json!({"status": "cancelled"}))));
        assert!(!app.search_run.active());
    }

    #[test]
    fn a_refusal_is_shown_and_the_page_can_start_again() {
        let mut app = app();
        app.search_run.starting = true;
        app.search_message(SearchMsg::Started(Err("Optimization already running".into())));
        assert!(!app.search_run.active());
        assert_eq!(app.search_run.error, "Optimization already running");
    }

    #[test]
    fn a_running_search_is_taken_over_but_a_dead_one_is_not() {
        let mut app = app();
        app.runs = vec![json!({"id": "old", "status": "running", "stale": true, "model": {"id": "a"}})];
        app.search_refreshed();
        assert!(!app.search_run.active());
        app.runs.push(json!({"id": "live", "status": "running", "model": {"id": "b"}}));
        app.search_refreshed();
        assert_eq!(app.search_run.run_id.as_deref(), Some("live"));
        assert_eq!(app.search_run.model, "b");
    }

    #[test]
    fn the_guide_leaves_when_there_is_a_run_or_when_hidden() {
        let mut app = app();
        assert!(app.guide_visible());
        app.runs = vec![json!({"id": "x", "status": "success"})];
        assert!(!app.guide_visible());
        app.guide = Some(true);
        assert!(app.guide_visible());
    }
}
