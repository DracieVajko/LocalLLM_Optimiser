//! The page with every recorded run: charts, a table and all that was kept
//! about the chosen one. A test that runs now is shown while it is written.

use super::*;
use std::sync::Arc as Shared;

/// More than this is slow to lay out; Copy still takes everything.
const SHOWN_CHARS: usize = 60_000;
fn row_height() -> f32 {
    scaled(46.0)
}
const LIVE: &str = "live:";

pub(super) enum ResultsMsg {
    Detail(String, Result<Value, String>),
    Picture(String, Result<egui::ColorImage, String>),
    Live(Result<Value, String>),
    Started(Result<Value, String>),
    Opened(Result<Value, String>),
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Tab {
    Output,
    Thinking,
    Checks,
    Specs,
    Prompt,
    Files,
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Column {
    Model,
    Result,
    Score,
    Speed,
    When,
}

enum Picture {
    Loading,
    Decoded(egui::ColorImage),
    Ready(egui::TextureHandle),
    Failed(String),
}

pub(super) struct Results {
    pub selected: Option<String>,
    pub tab: Tab,
    attempt: usize,
    wide: bool,
    charts: bool,
    sort: (Column, bool),
    pub details: HashMap<String, Shared<Result<Value, String>>>,
    loading: HashSet<String>,
    pictures: HashMap<String, Picture>,
    pub live: Vec<Value>,
    asking: bool,
    asked: Option<Instant>,
    pub starting: bool,
    /// The runs known when a test ended; the new one is opened after the refresh.
    ended: Option<(String, String, HashSet<String>)>,
}

impl Default for Results {
    fn default() -> Self {
        Self {
            selected: None,
            tab: Tab::Output,
            attempt: usize::MAX,
            wide: false,
            charts: true,
            sort: (Column::When, true),
            details: HashMap::new(),
            loading: HashSet::new(),
            pictures: HashMap::new(),
            live: Vec::new(),
            asking: false,
            asked: None,
            starting: false,
            ended: None,
        }
    }
}

fn job_active(job: &Value) -> bool {
    matches!(jstr(job, "status"), "pending" | "running")
}

impl Results {
    pub fn running(&self) -> usize {
        self.live.iter().filter(|job| job_active(job)).count()
    }

    /// Drawing tests must not ask an engine.
    #[cfg(test)]
    pub fn hold(&mut self) {
        self.asking = true;
    }

    pub fn select(&mut self, id: String) {
        if self.selected.as_ref() != Some(&id) {
            self.attempt = usize::MAX;
            self.selected = Some(id);
        }
    }
}

/// One bar: what it is, how much, and the text shown under the pointer.
pub(super) struct Bar {
    pub id: String,
    pub label: String,
    pub value: f64,
    /// The number as it is written next to the bar; None writes value and unit.
    pub text: Option<String>,
    pub hover: String,
}

/// Mean of one number for each model, highest first.
pub(super) fn by_model(rows: &[RunRow], number: impl Fn(&RunRow) -> Option<f64>, unit: &str) -> Vec<Bar> {
    let mut groups: Vec<(String, String, Vec<f64>)> = Vec::new();
    for row in rows {
        let Some(value) = number(row).filter(|value| value.is_finite()) else { continue };
        match groups.iter_mut().find(|group| group.0 == row.model_id) {
            Some(group) => group.2.push(value),
            None => groups.push((row.model_id.clone(), row.model_label.clone(), vec![value])),
        }
    }
    let mut bars: Vec<Bar> = groups
        .into_iter()
        .map(|(id, label, values)| {
            let mean = values.iter().sum::<f64>() / values.len() as f64;
            let hover = trf!("{}: average {} {} from {} runs", label, format!("{mean:.1}"), unit, values.len());
            Bar { id, label, value: mean, text: None, hover }
        })
        .collect();
    bars.sort_by(|a, b| b.value.total_cmp(&a.value));
    bars
}

/// A test counts as scored only when it was really measured.
pub(super) fn test_score(row: &RunRow) -> Option<f64> {
    row.score.filter(|_| row.sandbox && matches!(row.status.as_str(), "success" | "failed" | "completed"))
}

/// One line of text cut to the width with an ellipsis.
pub(super) fn fitted(ui: &egui::Ui, text: &str, size: f32, color: Color32, width: f32) -> Arc<egui::Galley> {
    let mut job = egui::text::LayoutJob::simple_singleline(text.to_string(), FontId::proportional(size), color);
    job.wrap = egui::text::TextWrapping::truncate_at_width(width.max(8.0));
    ui.painter().layout_job(job)
}

pub(super) fn put(ui: &egui::Ui, pos: Pos2, galley: Arc<egui::Galley>, color: Color32) {
    ui.painter().galley(pos - Vec2::new(0.0, galley.size().y / 2.0), galley, color);
}

/// Horizontal bars. Returns the one that was clicked.
pub(super) fn bar_chart(ui: &mut egui::Ui, pal: &Palette, bars: &[Bar], max: f64, unit: &str, shown: usize) -> Option<String> {
    if bars.is_empty() {
        empty_state(ui, pal, tr("Nothing measured in this selection yet."));
        return None;
    }
    let mut clicked = None;
    let width = ui.available_width();
    let name_width = (width * 0.42).clamp(90.0, 240.0);
    let value_width = 74.0;
    ui.spacing_mut().item_spacing.y = 0.0;
    for bar in bars.iter().take(shown) {
        let (rect, response) = ui.allocate_exact_size(Vec2::new(width, 26.0), Sense::click());
        response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, true, &bar.hover));
        if response.hovered() {
            ui.painter().rect_filled(rect, round(6), pal.card_alt);
        }
        let y = rect.center().y;
        put(ui, Pos2::new(rect.left() + 4.0, y), fitted(ui, &bar.label, 13.0, pal.text, name_width - 12.0), pal.text);
        let full = width - name_width - value_width;
        let length = ((bar.value / max.max(0.001)).clamp(0.0, 1.0) as f32 * full).max(2.0);
        let line = Rect::from_min_size(Pos2::new(rect.left() + name_width, y - 6.0), Vec2::new(length, 12.0));
        ui.painter().rect_filled(line, egui::CornerRadius { nw: 0, sw: 0, ne: 4, se: 4 }, pal.accent);
        let value = match &bar.text {
            Some(text) => text.clone(),
            None if unit.is_empty() => format!("{:.0}", bar.value),
            None => format!("{:.1} {unit}", bar.value),
        };
        put(ui, Pos2::new(line.right() + 7.0, y), fitted(ui, &value, 13.0, pal.text, value_width), pal.text);
        copy_menu(&response, &bar.hover);
        if response.on_hover_text(&bar.hover).clicked() {
            clicked = Some(bar.id.clone());
        }
    }
    if bars.len() > shown {
        ui.add_space(3.0);
        ui.label(egui::RichText::new(trf!("and {} more in the table", bars.len() - shown)).size(13.0).color(pal.muted));
    }
    clicked
}

/// A round number not smaller than the value: 1, 2 or 5 times a power of ten.
pub(super) fn round_up(value: f64) -> f64 {
    let power = 10f64.powf(value.max(1.0).log10().floor());
    [1.0, 2.0, 5.0, 10.0].into_iter().map(|step| step * power).find(|limit| *limit >= value).unwrap_or(value)
}

fn cross(painter: &egui::Painter, at: Pos2, size: f32, stroke: Stroke) {
    painter.line_segment([at + Vec2::splat(-size), at + Vec2::splat(size)], stroke);
    painter.line_segment([at + Vec2::new(-size, size), at + Vec2::new(size, -size)], stroke);
}

/// Speed against score, one mark for each test. Returns the clicked run.
fn scatter(ui: &mut egui::Ui, pal: &Palette, rows: &[RunRow], selected: Option<&str>, height: f32) -> Option<String> {
    let points: Vec<(&RunRow, f64, f64)> =
        rows.iter().filter_map(|row| Some((row, row.decode_tps.filter(|v| *v > 0.0)?, test_score(row)?))).collect();
    if points.is_empty() {
        empty_state(ui, pal, tr("Nothing measured in this selection yet."));
        return None;
    }
    ui.horizontal(|ui| {
        for (passed, label) in [(true, tr("Passed")), (false, tr("Failed"))] {
            let (rect, _) = ui.allocate_exact_size(Vec2::splat(12.0), Sense::hover());
            if passed {
                ui.painter().circle_filled(rect.center(), 4.5, pal.success);
            } else {
                cross(ui.painter(), rect.center(), 4.0, Stroke::new(2.0, pal.error));
            }
            ui.label(egui::RichText::new(label).size(13.0).color(pal.muted));
        }
    });
    let (area, response) = ui.allocate_exact_size(Vec2::new(ui.available_width(), height), Sense::click());
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Image, true, trf!("Speed and score of {} tests. The table has the same numbers.", points.len())));
    let plot = Rect::from_min_max(area.min + Vec2::new(32.0, 8.0), area.max - Vec2::new(14.0, 22.0));
    let limit = round_up(points.iter().map(|point| point.1).fold(1.0, f64::max));
    let painter = ui.painter();
    let font = FontId::proportional(12.0);
    for score in [0.0, 50.0, 100.0] {
        let y = plot.bottom() - plot.height() * score as f32 / 100.0;
        painter.hline(plot.x_range(), y, Stroke::new(1.0, pal.border));
        painter.text(Pos2::new(plot.left() - 7.0, y), Align2::RIGHT_CENTER, format!("{score:.0}"), font.clone(), pal.muted);
    }
    for part in 0..=2 {
        let x = plot.left() + plot.width() * part as f32 / 2.0;
        let text = format!("{}", limit * f64::from(part) / 2.0);
        let (text, side) = match part {
            0 => (text, Align2::LEFT_TOP),
            1 => (text, Align2::CENTER_TOP),
            _ => (format!("{text} tok/s"), Align2::RIGHT_TOP),
        };
        painter.text(Pos2::new(x, plot.bottom() + 5.0), side, text, font.clone(), pal.muted);
    }
    let place = |speed: f64, score: f64| {
        Pos2::new(plot.left() + plot.width() * (speed / limit) as f32, plot.bottom() - plot.height() * (score / 100.0).clamp(0.0, 1.0) as f32)
    };
    for (row, speed, score) in &points {
        let at = place(*speed, *score);
        if row.status == "success" {
            painter.circle_filled(at, 6.5, pal.card);
            painter.circle_filled(at, 4.5, pal.success);
        } else {
            cross(painter, at, 4.0, Stroke::new(5.0, pal.card));
            cross(painter, at, 4.0, Stroke::new(2.0, pal.error));
        }
        if selected == Some(row.id.as_str()) {
            painter.circle_stroke(at, 9.0, Stroke::new(2.0, pal.accent));
        }
    }
    let near = response.hover_pos().and_then(|pointer| {
        points
            .iter()
            .map(|point| (point, place(point.1, point.2).distance(pointer)))
            .filter(|(_, distance)| *distance < 16.0)
            .min_by(|a, b| a.1.total_cmp(&b.1))
            .map(|(point, _)| point)
    });
    let (row, speed, score) = near?;
    painter.circle_stroke(place(*speed, *score), 9.0, Stroke::new(1.5, pal.text));
    let text = [row.model_label.clone(), row.name.clone(), trf!("Score {} · {} tok/s", format!("{score:.0}"), format!("{speed:.1}"))].join("\n");
    let id = row.id.clone();
    response.on_hover_text_at_pointer(text).clicked().then_some(id)
}

/// `2026-12-24T22:54:32` as `24.12. 22:54`.
fn when(iso: &str) -> String {
    let part = |from: usize, to: usize| iso.get(from..to).unwrap_or("");
    if iso.len() < 16 {
        return "—".into();
    }
    format!("{}.{}. {}", part(8, 10).trim_start_matches('0'), part(5, 7).trim_start_matches('0'), part(11, 16))
}

pub(super) fn seconds(value: Option<f64>) -> String {
    match value {
        Some(value) if value >= 90.0 => trf!("{} min {} s", (value / 60.0) as i64, (value % 60.0) as i64),
        Some(value) if value > 0.0 => format!("{value:.1} s"),
        _ => "—".into(),
    }
}

fn tile(ui: &mut egui::Ui, pal: &Palette, label: &str, value: &str) {
    ui.vertical(|ui| {
        ui.spacing_mut().item_spacing.y = 1.0;
        ui.label(egui::RichText::new(label).size(13.0).color(pal.muted));
        ui.label(egui::RichText::new(value).size(17.0).strong().color(pal.text));
    });
}

pub(super) fn message(ui: &mut egui::Ui, pal: &Palette, text: &str) {
    ui.add(egui::Label::new(egui::RichText::new(text).size(14.0).color(pal.muted)).wrap());
}

/// Long text that can be selected and copied.
fn text_block(ui: &mut egui::Ui, pal: &Palette, id: &str, text: &str) {
    let cut = text.char_indices().nth(SHOWN_CHARS).map_or(text, |(end, _)| &text[..end]);
    if cut.len() < text.len() {
        message(ui, pal, tr("Only the beginning is shown. Copy takes the whole text."));
    }
    let mut shown = cut;
    ui.add(
        egui::TextEdit::multiline(&mut shown)
            .id_salt(id)
            .font(egui::TextStyle::Monospace)
            .desired_width(f32::INFINITY)
            .desired_rows(3)
            .margin(egui::Margin::same(12)),
    );
}

fn setting_label(key: &str) -> String {
    match key {
        "backend" => tr("Program").into(),
        "context_length" => tr("Context").into(),
        "temperature" => tr("Temperature").into(),
        "max_output_tokens" => tr("Longest answer (tokens)").into(),
        "thinking" => tr("Thinking").into(),
        "reasoning_effort" => tr("Thinking effort").into(),
        "kv_ram" => tr("Context kept in RAM").into(),
        "kv_quant" => tr("Context compression").into(),
        "threads" => tr("Processor threads").into(),
        "retakes" => tr("Retakes").into(),
        "flash_attention" => tr("Flash attention").into(),
        "offload_kv_cache_to_gpu" => tr("Context on the graphics card").into(),
        "eval_batch_size" => tr("Batch size").into(),
        "physical_batch_size" => tr("Physical batch size").into(),
        "parallel" => tr("Parallel requests").into(),
        other => other.replace('_', " "),
    }
}

fn setting_value(value: &Value) -> Option<String> {
    match value {
        Value::Bool(true) => Some(tr("Yes").into()),
        Value::Bool(false) => Some(tr("No").into()),
        Value::Number(number) => Some(number.to_string()),
        Value::String(text) if !text.is_empty() => Some(text.clone()),
        _ => None,
    }
}

impl NativeApp {
    pub(super) fn test_label(&self, id: &str) -> String {
        match self.tasks.iter().find(|task| jstr(task, "id") == id).map(|task| jstr(task, "title")) {
            Some(title) if !title.is_empty() => tr_any(title),
            _ => id.replace('_', " "),
        }
    }

    // ---------------------------------------------------------------- data

    pub(super) fn results_message(&mut self, answer: ResultsMsg) {
        match answer {
            ResultsMsg::Detail(id, detail) => {
                self.results.loading.remove(&id);
                self.results.details.insert(id, Shared::new(detail));
            }
            ResultsMsg::Picture(path, picture) => {
                let picture = picture.map_or_else(Picture::Failed, Picture::Decoded);
                self.results.pictures.insert(path, picture);
            }
            ResultsMsg::Live(answer) => {
                self.results.asking = false;
                let Ok(answer) = answer else { return };
                let jobs = arr(&answer, "jobs").to_vec();
                let ended = self.results.live.iter().filter(|job| job_active(job)).find_map(|old| {
                    jobs.iter().find(|job| jstr(job, "job_id") == jstr(old, "job_id") && !job_active(job)).cloned()
                });
                self.results.live = jobs;
                if let Some(job) = ended {
                    self.push_toast(trf!("Test finished: {}", self.test_label(jstr(&job, "task"))));
                    let known = self.all_runs().into_iter().map(|row| row.id).collect();
                    self.results.ended = Some((jstr(&job, "task").into(), jstr(&job, "model").into(), known));
                    self.refresh();
                }
            }
            ResultsMsg::Opened(Ok(_)) => {}
            ResultsMsg::Opened(Err(reason)) => self.push_error(reason),
            ResultsMsg::Started(Ok(job)) => {
                self.results.starting = false;
                self.new_run_open = false;
                self.new_run_message.clear();
                self.model_detail = None;
                self.view = View::Results;
                self.results.asked = None;
                self.results.select(format!("{LIVE}{}", jstr(&job, "job_id")));
                self.results.tab = Tab::Output;
            }
            ResultsMsg::Started(Err(reason)) => {
                self.results.starting = false;
                self.new_run_message = reason;
            }
        }
    }

    /// Open the run that a watched test has just written.
    pub(super) fn results_refreshed(&mut self) {
        self.ratings.outdated();
        let Some((task, model, known)) = self.results.ended.take() else { return };
        let watched = self.results.selected.as_ref().is_none_or(|id| id.starts_with(LIVE));
        let new = self.all_runs().into_iter().find(|row| row.task == task && row.model_id == model && !known.contains(&row.id));
        if let (true, Some(row)) = (watched, new) {
            self.results.select(row.id);
        }
    }

    pub(super) fn start_test(&mut self) {
        let Some(port) = self.port else { return };
        if self.results.starting {
            return;
        }
        self.results.starting = true;
        self.new_run_message.clear();
        let body = json!({
            "task": self.new_run_task,
            "model": self.new_run_model,
            "reasoning": self.new_run_reasoning,
            "cad_engine": self.new_run_cad,
            "retakes": self.new_run_retakes,
            "min_speed": self.form.min_speed_tok_s.parse::<f64>().unwrap_or(1.0),
        });
        let tx = self.tx.clone();
        thread::spawn(move || {
            let answer = search::ask(port, "POST", "/api/lab/sandbox-run", Some(&body));
            let _ = tx.send(WorkerMsg::Results(ResultsMsg::Started(answer)));
        });
    }

    /// Ask what the running tests have written; often only while one runs.
    pub(super) fn follow_live(&mut self, ctx: &egui::Context) {
        let Some(port) = self.port else { return };
        let pause = Duration::from_millis(if self.results.running() > 0 { 600 } else { 4000 });
        ctx.request_repaint_after(pause);
        if self.results.asking || self.results.asked.is_some_and(|at| at.elapsed() < pause) {
            return;
        }
        self.results.asking = true;
        self.results.asked = Some(Instant::now());
        let tx = self.tx.clone();
        thread::spawn(move || {
            let answer = api::get_json(&api::agent(), port, "/api/lab/sandbox-live");
            let _ = tx.send(WorkerMsg::Results(ResultsMsg::Live(answer)));
        });
    }

    fn load_detail(&mut self, row: &RunRow) {
        let Some(port) = self.port else { return };
        if self.results.details.contains_key(&row.id) || !self.results.loading.insert(row.id.clone()) {
            return;
        }
        let path = if row.sandbox {
            format!("/api/sandbox/run-detail/{}", api::encode_segment(jstr(&row.raw, "run_id")))
        } else {
            format!("/api/runs/{}/configurations", api::encode_segment(&row.id))
        };
        let (tx, id) = (self.tx.clone(), row.id.clone());
        thread::spawn(move || {
            let answer = search::ask(port, "GET", &path, None);
            let _ = tx.send(WorkerMsg::Results(ResultsMsg::Detail(id, answer)));
        });
    }

    fn load_picture(&mut self, path: &str, kind: &str) {
        let Some(port) = self.port else { return };
        if self.results.pictures.contains_key(path) {
            return;
        }
        self.results.pictures.insert(path.into(), Picture::Loading);
        let route = if kind == "image" { "image" } else { "preview" };
        let url = format!("/api/sandbox/{route}?file_path={}", api::encode_segment(path));
        let (tx, path) = (self.tx.clone(), path.to_string());
        thread::spawn(move || {
            let answer = api::get_bytes(port, &url).and_then(|bytes| {
                let picture = image::load_from_memory(&bytes).map_err(|error| error.to_string())?;
                // Graphics cards refuse very large pictures.
                let picture = if picture.width().max(picture.height()) > 2048 { picture.thumbnail(2048, 2048) } else { picture };
                let picture = picture.to_rgba8();
                let size = [picture.width() as usize, picture.height() as usize];
                Ok(egui::ColorImage::from_rgba_unmultiplied(size, &picture))
            });
            let _ = tx.send(WorkerMsg::Results(ResultsMsg::Picture(path, answer)));
        });
    }

    // ---------------------------------------------------------------- page

    fn sorted_rows(&self) -> Vec<RunRow> {
        let mut rows = self.filtered_rows();
        let (column, down) = self.results.sort;
        let number = |value: Option<f64>| value.unwrap_or(f64::NEG_INFINITY);
        rows.sort_by(|a, b| {
            let order = match column {
                Column::Model => (&a.model_label, &a.name).cmp(&(&b.model_label, &b.name)),
                Column::Result => a.status.cmp(&b.status),
                Column::Score => number(a.score).total_cmp(&number(b.score)),
                Column::Speed => number(a.decode_tps).total_cmp(&number(b.decode_tps)),
                Column::When => a.created_at.cmp(&b.created_at),
            };
            if down { order.reverse() } else { order }
        });
        rows
    }

    pub(super) fn range_picker(&mut self, ui: &mut egui::Ui) {
        let ranges = [("all", tr("All time")), ("24h", tr("Last 24 hours")), ("7d", tr("Last 7 days")), ("30d", tr("Last 30 days"))];
        picker(ui, "range", tr("Time range"), &mut self.range_filter, &ranges.map(|(id, name)| (id.to_string(), name.to_string())));
    }

    fn filters(&mut self, ui: &mut egui::Ui, pal: &Palette, all: &[RunRow]) {
        ui.horizontal_wrapped(|ui| {
            let search = ui.add(egui::TextEdit::singleline(&mut self.search).hint_text(tr("Search model or test…")).desired_width(190.0));
            search.widget_info(|| egui::WidgetInfo::labeled(egui::Role::TextInput, true, tr("Search model or test…")));
            let unique = |first: &str, items: &mut dyn Iterator<Item = (String, String)>| {
                let mut list: Vec<(String, String)> = Vec::new();
                for item in items {
                    if !list.iter().any(|known| known.0 == item.0) {
                        list.push(item);
                    }
                }
                list.sort_by_key(|item| item.1.to_lowercase());
                list.insert(0, ("all".into(), first.into()));
                list
            };
            let models = unique(tr("All models"), &mut all.iter().map(|row| (row.model_id.clone(), row.model_label.clone())));
            let tests = unique(tr("All tests"), &mut all.iter().map(|row| (row.task.clone(), if row.sandbox { row.name.clone() } else { tr("Best settings").into() })));
            picker(ui, "results-model", tr("Model"), &mut self.model_filter, &models);
            picker(ui, "results-test", tr("Test"), &mut self.task_filter, &tests);
            let states = [
                ("all", tr("All results")), ("success", tr("Passed")), ("failed", tr("Failed")),
                ("not_measured", tr("Not measured")), ("running", tr("Running")),
            ];
            picker(ui, "results-status", tr("Status"), &mut self.status_filter, &states.map(|(id, name)| (id.to_string(), name.to_string())));
            self.range_picker(ui);
            let used = !self.search.is_empty() || [&self.model_filter, &self.task_filter, &self.status_filter, &self.range_filter].iter().any(|value| *value != "all");
            if used && ui.button(tr("Clear filters")).clicked() {
                self.clear_filters();
            }
            if ui.button(tr("Delete results…")).clicked() {
                let (model, status) = (self.model_filter.clone(), self.status_filter.clone());
                let known = ["success", "failed", "not_measured"].contains(&status.as_str());
                self.cleanup_choose(&model, if known { &status } else { "all" });
            }
            if !self.cleanup.ticked.is_empty() {
                if ui.button(egui::RichText::new(trf!("Delete ticked: {}", self.cleanup.ticked.len())).color(pal.error)).clicked() {
                    self.cleanup_ticked();
                }
                if ui.button(tr("Untick all")).clicked() {
                    self.cleanup.ticked.clear();
                }
            }
            let label = if self.results.charts { tr("Hide charts") } else { tr("Show charts") };
            if ui.add(egui::Button::new(egui::RichText::new(label).color(pal.accent)).frame(false)).clicked() {
                self.results.charts = !self.results.charts;
            }
        });
    }

    pub(super) fn clear_filters(&mut self) {
        self.search.clear();
        for filter in [&mut self.model_filter, &mut self.task_filter, &mut self.status_filter, &mut self.range_filter] {
            *filter = "all".into();
        }
    }

    pub(super) fn results_view(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        let all = self.all_runs();
        let rows = self.sorted_rows();
        ui.horizontal(|ui| {
            ui.label(display_text(View::Results.label(), 28.0).strong().color(pal.text));
            let passed = rows.iter().filter(|row| row.status == "success").count();
            ui.label(egui::RichText::new(trf!("{} runs · {} passed", rows.len(), passed)).size(14.0).color(pal.muted));
        });
        ui.add_space(4.0);
        self.filters(ui, pal, &all);
        ui.add_space(8.0);
        let narrow = ui.available_width() < 820.0;
        if self.results.charts && !self.results.wide && !narrow && ui.available_height() > 520.0 {
            self.charts(ui, pal, &rows);
            ui.add_space(10.0);
        }
        if self.results.selected.is_none() {
            let running = self.results.live.iter().find(|job| job_active(job)).map(|job| format!("{LIVE}{}", jstr(job, "job_id")));
            if let Some(id) = running.or_else(|| rows.first().filter(|_| !narrow).map(|row| row.id.clone())) {
                self.results.select(id);
            }
        }
        self.arrow_keys(ui.ctx(), &rows);
        let size = ui.available_size();
        let one = narrow || self.results.wide;
        let left = if one { size.x } else { (size.x * 0.52).floor() };
        ui.horizontal_top(|ui| {
            ui.spacing_mut().item_spacing.x = 12.0;
            if !one || self.results.selected.is_none() {
                card(ui, pal, Vec2::new(left, size.y), |ui| self.table(ui, pal, &rows));
            }
            if !one {
                card(ui, pal, Vec2::new(size.x - left - 12.0, size.y), |ui| self.detail(ui, pal, &all, false));
            } else if self.results.selected.is_some() {
                card(ui, pal, size, |ui| self.detail(ui, pal, &all, narrow));
            }
        });
    }

    fn charts(&mut self, ui: &mut egui::Ui, pal: &Palette, rows: &[RunRow]) {
        let (mut model, mut run) = (None, None);
        let selected = self.results.selected.clone();
        card_row(ui, "result-charts", 2, |cols| {
            chart_card(&mut cols[0], pal, tr("Average test score"), tr("Out of 100. Click a model to see only its runs."), |ui| {
                model = bar_chart(ui, pal, &by_model(rows, test_score, ""), 100.0, "", 5);
            });
            chart_card(&mut cols[1], pal, tr("Speed and score"), tr("Up is better, right is faster. Click a mark to open it."), |ui| {
                run = scatter(ui, pal, rows, selected.as_deref(), 112.0);
            });
        });
        if let Some(id) = model {
            self.model_filter = if self.model_filter == id { "all".into() } else { id };
        }
        if let Some(id) = run {
            self.results.select(id);
        }
    }

    fn arrow_keys(&mut self, ctx: &egui::Context, rows: &[RunRow]) {
        if ctx.egui_wants_keyboard_input() || rows.is_empty() || self.new_run_open {
            return;
        }
        let step = ctx.input(|input| i32::from(input.key_pressed(egui::Key::ArrowDown)) - i32::from(input.key_pressed(egui::Key::ArrowUp)));
        if step != 0 {
            let now = rows.iter().position(|row| Some(&row.id) == self.results.selected.as_ref());
            let next = now.map_or(0, |index| (index as i32 + step).clamp(0, rows.len() as i32 - 1) as usize);
            self.results.select(rows[next].id.clone());
        }
    }

    fn table(&mut self, ui: &mut egui::Ui, pal: &Palette, rows: &[RunRow]) {
        let width = ui.available_width() - 10.0;
        // Where each column starts; the first takes what the others leave.
        let widths = [width - 380.0, 112.0, 96.0, 84.0, 88.0];
        let columns = [
            (Column::Model, tr("Model and test")), (Column::Result, tr("Result")), (Column::Score, tr("Score")),
            (Column::Speed, tr("Speed")), (Column::When, tr("When")),
        ];
        ui.horizontal(|ui| {
            ui.spacing_mut().item_spacing.x = 0.0;
            for ((column, name), width) in columns.into_iter().zip(widths) {
                let (sorted, down) = self.results.sort;
                let (rect, response) = ui.allocate_exact_size(Vec2::new(width, 28.0), Sense::click());
                let active = sorted == column;
                let color = if active || response.hovered() { pal.text } else { pal.muted };
                let text = if active { format!("{name} {}", if down { "▼" } else { "▲" }) } else { name.to_string() };
                let indent = if column == Column::Model { 36.0 } else { 10.0 };
                put(ui, rect.left_center() + Vec2::new(indent, 0.0), fitted(ui, &text, 13.0, color, width - indent - 2.0), color);
                response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, true, trf!("Sort by: {}", name)));
                if response.clicked() {
                    self.results.sort = (column, if active { !down } else { column != Column::Model });
                }
            }
        });
        let head = Rect::from_min_size(Pos2::new(ui.min_rect().left() + 8.0, ui.min_rect().top() + 4.0), Vec2::splat(20.0));
        let mut all = !rows.is_empty() && rows.iter().all(|row| self.cleanup.ticked.contains(&row.id));
        let tick = ui.put(head, egui::Checkbox::without_text(&mut all));
        tick.widget_info(|| egui::WidgetInfo::labeled(egui::Role::CheckBox, true, tr("Tick all shown results")));
        if tick.on_hover_text(tr("Tick all shown results")).changed() {
            for row in rows {
                if all { self.cleanup.ticked.insert(row.id.clone()) } else { self.cleanup.ticked.remove(&row.id) };
            }
        }
        ui.painter().hline(ui.min_rect().x_range(), ui.min_rect().bottom(), Stroke::new(1.0, pal.border));
        for job in self.results.live.clone().iter().filter(|job| job_active(job)) {
            self.live_row(ui, pal, job, width);
        }
        if rows.is_empty() {
            ui.add_space(10.0);
            empty_state(ui, pal, tr("No runs here yet. Start a test with New run, or clear the filters."));
            return;
        }
        let mut chosen = None;
        egui::ScrollArea::vertical().id_salt("results-table").auto_shrink([false, false]).show_rows(ui, row_height(), rows.len(), |ui, range| {
            ui.spacing_mut().item_spacing.y = 0.0;
            for row in &rows[range] {
                let (rect, response) = ui.allocate_exact_size(Vec2::new(width, row_height()), Sense::click());
                let selected = self.results.selected.as_ref() == Some(&row.id);
                row_background(ui, pal, rect, selected, response.hovered());
                let mut x = rect.left() + 10.0;
                let y = rect.center().y;
                put(ui, Pos2::new(x + 26.0, y - 9.0), fitted(ui, &row.model_label, 14.0, pal.text, widths[0] - 42.0), pal.text);
                put(ui, Pos2::new(x + 26.0, y + 9.0), fitted(ui, &row.name, 13.0, pal.muted, widths[0] - 42.0), pal.muted);
                x += widths[0];
                let (icon, color, state) = state_of(pal, &row.status);
                paint_icon(ui.painter(), Rect::from_center_size(Pos2::new(x + 7.0, y), Vec2::splat(14.0)), icon, color, 2.0);
                put(ui, Pos2::new(x + 20.0, y), fitted(ui, &state, 13.0, pal.text, widths[1] - 28.0), pal.text);
                x += widths[1];
                let score = row.score.filter(|_| row.status != "not_measured");
                if let Some(score) = score {
                    let track = Rect::from_min_size(Pos2::new(x, y + 8.0), Vec2::new(widths[2] - 30.0, 4.0));
                    ui.painter().rect_filled(track, 2.0, pal.border);
                    let fill = Rect::from_min_size(track.min, Vec2::new(track.width() * (score / 100.0).clamp(0.0, 1.0) as f32, 4.0));
                    ui.painter().rect_filled(fill, 2.0, pal.accent);
                }
                let lift = if score.is_some() { 5.0 } else { 0.0 };
                put(ui, Pos2::new(x, y - lift), fitted(ui, &fmt_num(score, 0), 14.0, pal.text, widths[2]), pal.text);
                x += widths[2];
                let speed = row.decode_tps.filter(|value| *value > 0.0);
                put(ui, Pos2::new(x, y), fitted(ui, &speed.map_or("—".into(), |value| format!("{value:.1} t/s")), 13.0, pal.text, widths[3]), pal.text);
                x += widths[3];
                put(ui, Pos2::new(x, y), fitted(ui, &when(&row.created_at), 13.0, pal.muted, widths[4]), pal.muted);
                let spoken = format!("{}, {}, {state}, {}", row.model_label, row.name, fmt_num(score, 0));
                response.widget_info(|| egui::WidgetInfo::selected(egui::Role::Button, true, selected, &spoken));
                copy_menu(&response, &spoken);
                let mut on = self.cleanup.ticked.contains(&row.id);
                let place = Rect::from_center_size(Pos2::new(rect.left() + 18.0, y), Vec2::splat(20.0));
                let tick = ui.put(place, egui::Checkbox::without_text(&mut on));
                tick.widget_info(|| egui::WidgetInfo::labeled(egui::Role::CheckBox, true, trf!("Tick: {}", spoken)));
                if tick.changed() {
                    if on { self.cleanup.ticked.insert(row.id.clone()) } else { self.cleanup.ticked.remove(&row.id) };
                }
                if response.clicked() {
                    chosen = Some(row.id.clone());
                }
            }
        });
        if let Some(id) = chosen {
            self.results.select(id);
        }
    }

    fn live_row(&mut self, ui: &mut egui::Ui, pal: &Palette, job: &Value, width: f32) {
        let id = format!("{LIVE}{}", jstr(job, "job_id"));
        let (rect, response) = ui.allocate_exact_size(Vec2::new(width, row_height()), Sense::click());
        let selected = self.results.selected.as_ref() == Some(&id);
        row_background(ui, pal, rect, selected, response.hovered());
        let time = ui.input(|input| input.time) as f32;
        paint_spinner(ui.painter(), Pos2::new(rect.left() + 18.0, rect.center().y), 6.0, pal.accent, time);
        let (x, y) = (rect.left() + 34.0, rect.center().y);
        put(ui, Pos2::new(x, y - 9.0), fitted(ui, &self.model_label(jstr(job, "model")), 14.0, pal.text, width * 0.6), pal.text);
        put(ui, Pos2::new(x, y + 9.0), fitted(ui, &self.test_label(jstr(job, "task")), 13.0, pal.muted, width * 0.6), pal.muted);
        let state = phase_label(jstr(job, "phase"));
        put(ui, Pos2::new(rect.left() + width * 0.68, y), fitted(ui, state, 13.0, pal.accent, width * 0.3), pal.accent);
        response.widget_info(|| egui::WidgetInfo::selected(egui::Role::Button, true, selected, state));
        if response.clicked() {
            self.results.select(id);
        }
    }

    // -------------------------------------------------------------- detail

    fn detail(&mut self, ui: &mut egui::Ui, pal: &Palette, all: &[RunRow], narrow: bool) {
        let Some(id) = self.results.selected.clone() else {
            message(ui, pal, tr("Choose a run on the left."));
            return;
        };
        if let Some(job_id) = id.strip_prefix(LIVE) {
            let job = self.results.live.iter().find(|job| jstr(job, "job_id") == job_id).cloned();
            self.live_detail(ui, pal, job.unwrap_or(Value::Null), narrow);
            return;
        }
        let Some(row) = all.iter().find(|row| row.id == id) else {
            self.results.selected = None;
            return;
        };
        self.load_detail(row);
        let (_, _, state) = state_of(pal, &row.status);
        self.detail_title(ui, pal, &row.model_label, &row.name, narrow);
        ui.horizontal_wrapped(|ui| {
            ui.spacing_mut().item_spacing.x = 24.0;
            tile(ui, pal, tr("Result"), &state);
            let score = row.score.filter(|_| row.status != "not_measured");
            tile(ui, pal, if row.sandbox { tr("Score") } else { tr("Quality") }, &score.map_or("—".into(), |value| format!("{value:.0} / 100")));
            tile(ui, pal, tr("Speed"), &row.decode_tps.map_or("—".into(), |value| format!("{value:.1} tok/s")));
            tile(ui, pal, tr("Took"), &seconds(row.latency_s));
            tile(ui, pal, tr("Context"), &fmt_context(row.context));
        });
        let error = jstr(&row.raw, "error");
        if !error.is_empty() {
            ui.add_space(4.0);
            ui.add(egui::Label::new(egui::RichText::new(tr_any(error)).size(13.0).color(pal.error)).wrap());
        }
        ui.add_space(8.0);
        let detail = self.results.details.get(&row.id).cloned();
        let tabs: &[(Tab, &str)] = if row.sandbox {
            &[(Tab::Output, tr("Output")), (Tab::Thinking, tr("Thinking")), (Tab::Checks, tr("Checks")), (Tab::Specs, tr("Specs")), (Tab::Prompt, tr("Task")), (Tab::Files, tr("Files"))]
        } else {
            &[(Tab::Output, tr("Output")), (Tab::Thinking, tr("Thinking")), (Tab::Checks, tr("Settings tried")), (Tab::Specs, tr("Specs"))]
        };
        self.tabs(ui, pal, tabs);
        let tab = if tabs.iter().any(|(tab, _)| *tab == self.results.tab) { self.results.tab } else { Tab::Output };
        egui::ScrollArea::vertical().id_salt(("results-detail", &row.id, tab as u8)).auto_shrink([false, false]).show(ui, |ui| {
            let detail = match detail.as_deref() {
                Some(Ok(detail)) => detail,
                Some(Err(reason)) => {
                    message(ui, pal, &trf!("The details could not be read: {}", reason));
                    return;
                }
                None => {
                    ui.spinner();
                    return;
                }
            };
            if row.sandbox {
                self.test_tab(ui, pal, tab, row, detail);
            } else {
                self.search_tab(ui, pal, tab, row, detail);
            }
        });
    }

    fn detail_title(&mut self, ui: &mut egui::Ui, pal: &Palette, model: &str, test: &str, narrow: bool) {
        ui.horizontal(|ui| {
            let width = ui.available_width() - 104.0;
            ui.allocate_ui_with_layout(Vec2::new(width, 44.0), Layout::top_down(Align::Min), |ui| {
                ui.set_min_width(width);
                ui.spacing_mut().item_spacing.y = 1.0;
                ui.add(egui::Label::new(egui::RichText::new(test).size(17.0).color(pal.text)).truncate());
                ui.add(egui::Label::new(egui::RichText::new(model).size(13.0).color(pal.muted)).truncate());
            });
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                let label = if narrow || self.results.wide { tr("Show the list") } else { tr("Enlarge") };
                if ui.button(label).clicked() {
                    if narrow {
                        self.results.selected = None;
                    } else {
                        self.results.wide = !self.results.wide;
                    }
                }
            });
        });
        ui.add_space(4.0);
    }

    fn tabs(&mut self, ui: &mut egui::Ui, pal: &Palette, tabs: &[(Tab, &str)]) {
        ui.horizontal_wrapped(|ui| {
            ui.spacing_mut().item_spacing.x = 4.0;
            for (tab, name) in tabs {
                let active = self.results.tab == *tab;
                let text = egui::RichText::new(*name).size(13.5).strong().color(if active { pal.accent_text } else { pal.text });
                let button = egui::Button::new(text).fill(if active { pal.accent } else { pal.card_alt }).stroke(Stroke::NONE);
                let response = ui.add(button);
                response.widget_info(|| egui::WidgetInfo::selected(egui::Role::Button, true, active, *name));
                if response.clicked() {
                    self.results.tab = *tab;
                }
            }
        });
        ui.add_space(8.0);
    }

    fn copy_button(&mut self, ui: &mut egui::Ui, text: &str) {
        if ui.button(tr("Copy")).clicked() {
            ui.ctx().copy_text(text.to_string());
            self.push_toast(tr("Copied"));
        }
    }

    /// The text of one attempt, with a choice when the model needed more.
    fn attempts_text(&mut self, ui: &mut egui::Ui, pal: &Palette, id: &str, attempts: &[Value]) {
        let last = attempts.len() - 1;
        // Show what the model handed in, not its "everything is right" after it.
        let handed_in = attempts.iter().rposition(|item| !jbool(item, "done")).unwrap_or(last);
        let shown = if self.results.attempt > last { handed_in } else { self.results.attempt };
        let text = jstr(&attempts[shown], "text");
        ui.horizontal_wrapped(|ui| {
            if last > 0 {
                for (index, item) in attempts.iter().enumerate() {
                    let mut name = trf!("Attempt {}", ji(item, "attempt").unwrap_or(index as i64) + 1);
                    if let Some(check) = ji(item, "check").filter(|check| *check > 0) {
                        name = format!("{name} · {}", trf!("self-check {}", check));
                    }
                    if ui.selectable_label(index == shown, name).clicked() {
                        self.results.attempt = index;
                    }
                }
            }
            self.copy_button(ui, text);
        });
        text_block(ui, pal, id, text);
    }

    fn test_tab(&mut self, ui: &mut egui::Ui, pal: &Palette, tab: Tab, row: &RunRow, detail: &Value) {
        let gone = !jbool(detail, "files_kept");
        match tab {
            Tab::Output => {
                let files = arr(detail, "files");
                if let Some(file) = files.iter().find(|file| matches!(jstr(file, "kind"), "page" | "model" | "image")) {
                    self.picture(ui, pal, file);
                }
                let output = arr(detail, "output");
                if !output.is_empty() {
                    self.attempts_text(ui, pal, "output-text", output);
                } else if gone {
                    message(ui, pal, tr("The files of this run were deleted; only its numbers are left."));
                } else {
                    message(ui, pal, tr("The model returned nothing in this run."));
                }
            }
            Tab::Thinking => {
                let thinking = arr(detail, "thinking");
                if !thinking.is_empty() {
                    self.attempts_text(ui, pal, "thinking-text", thinking);
                } else if ji(&row.raw, "thinking_chars").unwrap_or(0) > 0 {
                    message(ui, pal, &trf!("The model was thinking ({} characters), but the text was not kept.", ji(&row.raw, "thinking_chars").unwrap_or(0)));
                } else {
                    message(ui, pal, tr("The model was not thinking in this run. Choose another thinking level when you start a run."));
                }
            }
            Tab::Checks => self.checks_tab(ui, pal, detail),
            Tab::Specs => {
                let raw = &row.raw;
                let tokens = |key| ji(raw, key).map_or("—".to_string(), |value| value.to_string());
                if let Some(usage) = detail.get("usage").filter(|usage| usage.is_object()) {
                    section(ui, pal, tr("Tokens and time"));
                    usage_table(ui, pal, usage, jf(raw, "prefill_tok_s"), row.latency_s);
                }
                section(ui, pal, tr("Measured"));
                about_row(ui, pal, tr("Generation speed"), &format!("{} tok/s", fmt_num(jf(raw, "generation_tok_s"), 1)));
                about_row(ui, pal, tr("Prompt reading speed"), &format!("{} tok/s", fmt_num(jf(raw, "prefill_tok_s"), 1)));
                about_row(ui, pal, tr("First token after"), &seconds(jf(raw, "ttft_s")));
                about_row(ui, pal, tr("Load time"), &seconds(jf(raw, "load_s")));
                about_row(ui, pal, tr("Writing time"), &seconds(jf(raw, "generate_s")));
                about_row(ui, pal, tr("Tokens in the task"), &tokens("prompt_tokens"));
                about_row(ui, pal, tr("Tokens in the answer"), &tokens("completion_tokens"));
                about_row(ui, pal, tr("Retakes"), &tokens("repair_count"));
                about_row(ui, pal, tr("Own corrections"), &tokens("self_corrections"));
                section(ui, pal, tr("Settings"));
                about_row(ui, pal, tr("Model"), &truncate(&row.model_id, 60));
                settings_rows(ui, pal, raw.get("settings"));
                section(ui, pal, tr("Record"));
                about_row(ui, pal, tr("Time"), &row.created_at.replace('T', " "));
                about_row(ui, pal, tr("Folder"), jstr(raw, "workdir"));
            }
            Tab::Prompt => {
                let prompt = jstr(&row.raw, "prompt_text");
                if prompt.is_empty() {
                    message(ui, pal, tr("The text of the task was not kept for this run."));
                } else {
                    self.copy_button(ui, prompt);
                    text_block(ui, pal, "prompt-text", prompt);
                }
            }
            Tab::Files => {
                let files = arr(detail, "files");
                if files.is_empty() {
                    message(ui, pal, tr("The files of this run were deleted; only its numbers are left."));
                }
                for file in files {
                    ui.horizontal(|ui| {
                        self.file_buttons(ui, file);
                        ui.label(egui::RichText::new(jstr(file, "name")).size(13.5).strong());
                        ui.label(egui::RichText::new(fmt_bytes(jf(file, "size"))).size(13.0).color(pal.muted));
                    });
                }
                if !files.is_empty() {
                    ui.add_space(6.0);
                    about_row(ui, pal, tr("Folder"), jstr(&row.raw, "workdir"));
                }
            }
        }
    }

    /// The program the user has for this type, or the folder with the file selected.
    fn open_outside(&self, file: &Value, what: &str) {
        let Some(port) = self.port else { return };
        let (tx, body) = (self.tx.clone(), json!({"file_path": jstr(file, "path"), "what": what}));
        thread::spawn(move || {
            let answer = search::ask(port, "POST", "/api/sandbox/open", Some(&body));
            let _ = tx.send(WorkerMsg::Results(ResultsMsg::Opened(answer)));
        });
    }

    /// Open and Open folder for one file of a result.
    fn file_buttons(&self, ui: &mut egui::Ui, file: &Value) {
        if jstr(file, "opens") == "app" {
            if ui.button(tr("Open")).on_hover_text(tr("Opens in the program you use for this type of file")).clicked() {
                self.open_outside(file, "file");
            }
        } else if jstr(file, "kind") != "binary" && ui.button(tr("Open in the browser")).clicked() {
            self.open_file(ui.ctx(), file);
        }
        if ui.button(tr("Open folder")).on_hover_text(tr("Shows the file in its folder, ready to be copied or sent")).clicked() {
            self.open_outside(file, "folder");
        }
    }

    /// A small look at a result for the comparison of models.
    pub(super) fn result_preview(&mut self, ui: &mut egui::Ui, pal: &Palette, row: &RunRow) {
        self.load_detail(row);
        let Some(detail) = self.results.details.get(&row.id).cloned() else {
            ui.spinner();
            return;
        };
        let detail = match detail.as_ref() {
            Ok(detail) => detail,
            Err(reason) => return message(ui, pal, &trf!("The details could not be read: {}", reason)),
        };
        let shown = arr(detail, "files").iter().find(|file| matches!(jstr(file, "kind"), "page" | "model" | "image"));
        if let Some(file) = shown {
            self.picture(ui, pal, file);
        } else if let Some(answer) = arr(detail, "output").iter().rfind(|item| !jbool(item, "done")) {
            text_block(ui, pal, &format!("beside-{}", row.id), &truncate(jstr(answer, "text"), 1500));
        }
    }

    fn open_file(&self, ctx: &egui::Context, file: &Value) {
        let Some(port) = self.port else { return };
        let route = if jstr(file, "kind") == "image" { "image" } else { "files" };
        let url = format!("http://{HOST}:{port}/api/sandbox/{route}?file_path={}", api::encode_segment(jstr(file, "path")));
        ctx.open_url(egui::OpenUrl::new_tab(url));
    }

    fn picture(&mut self, ui: &mut egui::Ui, pal: &Palette, file: &Value) {
        let path = jstr(file, "path");
        self.load_picture(path, jstr(file, "kind"));
        if let Some(Picture::Decoded(image)) = self.results.pictures.get(path) {
            let texture = ui.ctx().load_texture(path, image.clone(), egui::TextureOptions::LINEAR);
            self.results.pictures.insert(path.into(), Picture::Ready(texture));
        }
        let mut open = false;
        let outside = jstr(file, "opens") == "app";
        let name = if outside { tr("Open in its program") } else { tr("Open in the browser") };
        match self.results.pictures.get(path) {
            Some(Picture::Ready(texture)) => {
                let limit = Vec2::new(ui.available_width(), if self.results.wide { 560.0 } else { 320.0 });
                let picture = egui::Image::new(texture).max_size(limit).corner_radius(8).sense(Sense::click());
                let response = ui.add(picture).on_hover_cursor(egui::CursorIcon::PointingHand);
                response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, true, name));
                open = response.on_hover_text(name).clicked();
            }
            Some(Picture::Failed(reason)) => message(ui, pal, &trf!("No picture: {}", reason)),
            _ => {
                ui.horizontal(|ui| {
                    ui.spinner();
                    message(ui, pal, tr("Making a picture of the result…"));
                });
            }
        }
        ui.add_space(4.0);
        ui.horizontal(|ui| self.file_buttons(ui, file));
        if open && outside {
            self.open_outside(file, "file");
        } else if open {
            self.open_file(ui.ctx(), file);
        }
        ui.add_space(8.0);
    }

    fn checks_tab(&mut self, ui: &mut egui::Ui, pal: &Palette, detail: &Value) {
        let checks = arr(detail, "checks");
        let attempts = arr(detail, "attempts");
        if checks.is_empty() && attempts.is_empty() {
            message(ui, pal, tr("Nothing was checked in this run."));
            return;
        }
        for check in checks {
            let passed = jbool(check, "passed");
            ui.horizontal(|ui| {
                let (rect, _) = ui.allocate_exact_size(Vec2::splat(16.0), Sense::hover());
                let (icon, color) = if passed { (Icon::Check, pal.success) } else { (Icon::Alert, pal.error) };
                paint_icon(ui.painter(), rect, icon, color, 2.0);
                ui.label(egui::RichText::new(jstr(check, "name").replace('_', " ")).size(13.5).color(pal.text));
                if !passed {
                    ui.label(egui::RichText::new(if jbool(check, "critical") { tr("failed, required") } else { tr("failed") }).size(13.0).color(pal.error));
                    if let Some(points) = jf(check, "points").filter(|points| *points > 0.0) {
                        ui.label(egui::RichText::new(trf!("−{} points", format!("{points:.0}"))).size(13.0).strong().color(pal.error));
                    }
                }
            });
            if passed {
                continue;
            }
            let reasons = arr(check, "reasons");
            for reason in reasons {
                let args: Vec<String> = arr(reason, "args").iter().filter_map(Value::as_str).map(str::to_string).collect();
                reason_line(ui, pal, &i18n::fill(&tr_any(jstr(reason, "text")), &args));
            }
            if reasons.is_empty() {
                reason_line(ui, pal, tr("This older run did not keep the reason. Run the test again to see it."));
            }
        }
        if attempts.is_empty() {
            return;
        }
        section(ui, pal, tr("Attempts"));
        egui::Grid::new("attempts").num_columns(5).striped(true).spacing([18.0, 6.0]).show(ui, |ui| {
            for name in [tr("Attempt"), tr("Score"), tr("Speed"), tr("Took"), tr("Failed checks")] {
                ui.label(egui::RichText::new(name).size(13.0).color(pal.muted));
            }
            ui.end_row();
            for (index, attempt) in attempts.iter().enumerate() {
                ui.label((index + 1).to_string());
                ui.label(fmt_num(jf(attempt, "score").map(|value| value * 100.0), 0));
                ui.label(format!("{} t/s", fmt_num(jf(attempt, "generation_tok_s"), 1)));
                ui.label(seconds(jf(attempt, "duration_s")));
                ui.label(arr(attempt, "failing_checks").len().to_string());
                ui.end_row();
            }
        });
    }

    /// A search for the best settings: every configuration it measured.
    fn search_tab(&mut self, ui: &mut egui::Ui, pal: &Palette, tab: Tab, row: &RunRow, detail: &Value) {
        let tried = arr(detail, "configurations");
        if tried.is_empty() && tab != Tab::Specs {
            message(ui, pal, tr("No settings were measured in this run."));
            return;
        }
        let speed = |item: &Value| {
            let speeds: Vec<f64> = arr(item, "metrics").iter().filter_map(|metric| jf(metric, "generation_tok_s")).filter(|value| *value > 0.0).collect();
            (!speeds.is_empty()).then(|| speeds.iter().sum::<f64>() / speeds.len() as f64)
        };
        let best = (0..tried.len()).max_by(|a, b| speed(&tried[*a]).unwrap_or(0.0).total_cmp(&speed(&tried[*b]).unwrap_or(0.0))).unwrap_or(0);
        let shown = if self.results.attempt < tried.len() { self.results.attempt } else { best };
        let name = |index: usize| {
            let config = tried[index].get("config").unwrap_or(&Value::Null);
            format!("{}. {} · {} {}", index + 1, fmt_context(ji(config, "context_length")), tr("batch"), ji(config, "eval_batch_size").unwrap_or(0))
        };
        match tab {
            Tab::Checks => {
                let bars: Vec<Bar> = (0..tried.len())
                    .filter_map(|index| {
                        let value = speed(&tried[index])?;
                        Some(Bar { id: index.to_string(), label: name(index), value, text: None, hover: format!("{}: {value:.1} tok/s", name(index)) })
                    })
                    .collect();
                let max = bars.iter().map(|bar| bar.value).fold(1.0, f64::max);
                message(ui, pal, tr("Speed of every measured setting. Click one to see it below."));
                ui.add_space(4.0);
                if let Some(id) = bar_chart(ui, pal, &bars, max, "t/s", 30) {
                    self.results.attempt = id.parse().unwrap_or(best);
                }
                section(ui, pal, &name(shown));
                let item = &tried[shown];
                about_row(ui, pal, tr("Status"), &tr_any(jstr(item, "status")));
                about_row(ui, pal, tr("Video memory used"), &jf(item, "peak_vram_gb").map_or("—".into(), |value| format!("{value:.1} GB")));
                about_row(ui, pal, tr("Memory used"), &jf(item, "peak_ram_gb").map_or("—".into(), |value| format!("{value:.1} GB")));
                settings_rows(ui, pal, item.get("config"));
                let error = jstr(item, "error");
                if !error.is_empty() {
                    ui.label(egui::RichText::new(error).size(13.0).color(pal.error));
                }
            }
            Tab::Specs => {
                section(ui, pal, tr("Winner"));
                about_row(ui, pal, tr("Checked again"), if jbool(&row.raw, "has_validated_winner") { tr("Yes") } else { tr("No") });
                about_row(ui, pal, tr("Speed"), &format!("{} tok/s", fmt_num(row.decode_tps, 1)));
                about_row(ui, pal, tr("Context"), &fmt_context(row.context));
                section(ui, pal, tr("Record"));
                about_row(ui, pal, tr("Model"), &truncate(&row.model_id, 60));
                about_row(ui, pal, tr("What matters most"), &profile_label(jstr(&row.raw, "profile")));
                about_row(ui, pal, tr("Settings tried"), &tried.len().to_string());
                about_row(ui, pal, tr("Time"), &row.created_at.replace('T', " "));
                ui.collapsing(tr("Everything that was saved"), |ui| {
                    text_block(ui, pal, "run-json", &serde_json::to_string_pretty(&row.raw).unwrap_or_default());
                });
            }
            _ => {
                let key = if tab == Tab::Thinking { "thinking_text" } else { "output_text" };
                let items: Vec<(usize, String)> = (0..tried.len()).map(|index| (index, name(index))).collect();
                let mut chosen = shown;
                search::named_combo(ui, "tried", tr("Settings tried"), &name(shown), |ui| {
                    for (index, label) in &items {
                        ui.selectable_value(&mut chosen, *index, label);
                    }
                });
                if chosen != shown {
                    self.results.attempt = chosen;
                }
                ui.add_space(6.0);
                let answers: Vec<&Value> = arr(&tried[shown], "metrics").iter().filter(|metric| !jstr(metric, key).is_empty()).collect();
                if answers.is_empty() {
                    message(ui, pal, if tab == Tab::Thinking { tr("The model was not thinking with these settings.") } else { tr("No answer was kept for these settings.") });
                }
                for (index, metric) in answers.into_iter().enumerate() {
                    ui.label(egui::RichText::new(jstr(metric, "test_name").replace('_', " ")).size(14.0).strong());
                    message(ui, pal, &truncate(jstr(metric, "prompt"), 400));
                    text_block(ui, pal, &format!("answer-{index}"), jstr(metric, key));
                    ui.add_space(8.0);
                }
            }
        }
    }

    fn live_detail(&mut self, ui: &mut egui::Ui, pal: &Palette, job: Value, narrow: bool) {
        if job.is_null() {
            ui.horizontal(|ui| {
                ui.spinner();
                message(ui, pal, tr("Starting the test…"));
            });
            return;
        }
        let (model, test) = (self.model_label(jstr(&job, "model")), self.test_label(jstr(&job, "task")));
        self.detail_title(ui, pal, &model, &test, narrow);
        if !job_active(&job) {
            let error = jstr(&job, "error");
            if error.is_empty() {
                message(ui, pal, tr("The test has ended. Its result is in the list."));
            } else {
                ui.add(egui::Label::new(egui::RichText::new(trf!("The test stopped: {}", error)).size(14.0).color(pal.error)).wrap());
            }
            return;
        }
        steps(ui, pal, jstr(&job, "phase"));
        ui.add_space(8.0);
        ui.horizontal_wrapped(|ui| {
            ui.spacing_mut().item_spacing.x = 24.0;
            tile(ui, pal, tr("Running for"), &seconds(jf(&job, "elapsed_s")));
            tile(ui, pal, tr("Attempt"), &(ji(&job, "attempt").unwrap_or(0) + 1).to_string());
            if let Some(check) = ji(&job, "check").filter(|check| *check > 0) {
                tile(ui, pal, tr("Self-check"), &check.to_string());
            }
            tile(ui, pal, tr("Tokens so far"), &trf!("about {}", ji(&job, "pieces").unwrap_or(0)));
            tile(ui, pal, tr("Speed"), &jf(&job, "approx_tok_s").map_or("—".into(), |value| trf!("about {}", format!("{value:.1} tok/s"))));
        });
        ui.add_space(8.0);
        self.tabs(ui, pal, &[(Tab::Output, tr("Output")), (Tab::Thinking, tr("Thinking"))]);
        let thinking = self.results.tab == Tab::Thinking;
        let text = jstr(&job, if thinking { "thinking" } else { "output" });
        if text.is_empty() {
            let waiting = if thinking { tr("The model has not been thinking so far.") } else { tr("Waiting for the first words of the model…") };
            message(ui, pal, waiting);
            return;
        }
        self.copy_button(ui, text);
        egui::ScrollArea::vertical().id_salt(("live-text", thinking)).auto_shrink([false, false]).stick_to_bottom(true).show(ui, |ui| {
            // While it grows only the end matters.
            let start = text.char_indices().rev().nth(8_000).map_or(0, |(start, _)| start);
            text_block(ui, pal, "live", &text[start..]);
        });
    }
}

fn reason_line(ui: &mut egui::Ui, pal: &Palette, text: &str) {
    ui.horizontal(|ui| {
        ui.add_space(26.0);
        ui.add(egui::Label::new(egui::RichText::new(text).size(13.0).color(pal.muted)).wrap());
    });
}

/// How many tokens were read, thought and written, and how long each took.
fn usage_table(ui: &mut egui::Ui, pal: &Palette, usage: &Value, reading_speed: Option<f64>, total_s: Option<f64>) {
    let about = |text: String| if jbool(usage, "estimated") { trf!("about {}", text) } else { text };
    egui::Grid::new("usage").num_columns(4).min_col_width(column_width(ui, 4, 170.0, 16.0)).striped(true).spacing([16.0, 6.0]).show(ui, |ui| {
        table_header(ui, pal, &[tr("Part"), tr("Tokens"), tr("Time"), tr("Speed")]);
        let (mut all, mut time) = (0.0, 0.0);
        for (key, clock, name) in [("input", "input_s", tr("Reading the prompt (input)")), ("thinking", "thinking_s", tr("Thinking")), ("output", "output_s", tr("Writing the answer (output)"))] {
            // A program that did not count leaves a dash, not a zero.
            let (counted, took) = (jf(usage, key), jf(usage, clock).filter(|took| *took > 0.0));
            let tokens = counted.unwrap_or(0.0);
            all += tokens;
            time += took.unwrap_or(0.0);
            // The program measures reading itself; the time also holds the wait before it.
            let speed = if key == "input" { reading_speed.filter(|speed| *speed > 0.0) } else { took.filter(|_| tokens > 0.0).map(|took| tokens / took) };
            ui.label(name);
            ui.label(match counted {
                None => "—".into(),
                Some(_) if key == "input" => format!("{tokens:.0}"),
                Some(_) => about(format!("{tokens:.0}")),
            });
            ui.label(seconds(took));
            fill_cell(ui, |ui| ui.label(speed.map_or("—".into(), |speed| format!("{speed:.1} tok/s"))));
            ui.end_row();
        }
        ui.label(egui::RichText::new(tr("Model together")).strong());
        ui.label(egui::RichText::new(if jf(usage, "output").is_some() { format!("{all:.0}") } else { "—".into() }).strong());
        ui.label(egui::RichText::new(seconds(Some(time))).strong());
        ui.end_row();
    });
    about_row(ui, pal, tr("Whole test, with loading, checks and retakes"), &seconds(total_s));
    if jbool(usage, "estimated") {
        message(ui, pal, tr("The model program reported one number for thinking and answer together. They are divided here by the length of both texts."));
    }
}

fn section(ui: &mut egui::Ui, pal: &Palette, title: &str) {
    ui.add_space(8.0);
    ui.label(egui::RichText::new(title).size(14.0).strong().color(pal.text));
    ui.add_space(2.0);
}

fn settings_rows(ui: &mut egui::Ui, pal: &Palette, settings: Option<&Value>) {
    for (key, value) in settings.and_then(Value::as_object).into_iter().flatten() {
        if let Some(value) = setting_value(value) {
            about_row(ui, pal, &setting_label(key), &truncate(&value, 60));
        }
    }
}

fn phase_label(phase: &str) -> &'static str {
    match phase {
        "loading" => tr("Loading the model"),
        "generating" => tr("Writing the answer"),
        "checking" => tr("Checking the result"),
        _ => tr("Waiting"),
    }
}

/// The three parts of a test with the current one marked.
fn steps(ui: &mut egui::Ui, pal: &Palette, phase: &str) {
    let phases = ["loading", "generating", "checking"];
    let now = phases.iter().position(|name| *name == phase);
    ui.horizontal_wrapped(|ui| {
        for (index, name) in phases.into_iter().enumerate() {
            let (rect, _) = ui.allocate_exact_size(Vec2::splat(18.0), Sense::hover());
            match now {
                Some(now) if index < now => paint_icon(ui.painter(), rect, Icon::Check, pal.success, 2.0),
                Some(now) if index == now => paint_spinner(ui.painter(), rect.center(), 6.0, pal.accent, ui.input(|input| input.time) as f32),
                _ => {
                    ui.painter().circle_stroke(rect.center(), 5.0, Stroke::new(1.5, pal.muted));
                }
            }
            let color = if now == Some(index) { pal.text } else { pal.muted };
            ui.label(egui::RichText::new(phase_label(name)).size(13.5).color(color));
            ui.add_space(8.0);
        }
    });
}

pub(super) fn state_of(pal: &Palette, status: &str) -> (Icon, Color32, String) {
    match status {
        "success" => (Icon::Check, pal.success, tr("Passed").into()),
        "failed" => (Icon::Alert, pal.error, tr("Failed").into()),
        "running" => (Icon::Play, pal.accent, tr("Running").into()),
        "not_measured" => (Icon::Info, pal.warn, tr("Not measured").into()),
        "interrupted" => (Icon::Info, pal.warn, tr("Interrupted").into()),
        other => (Icon::Info, pal.muted, tr_any(other)),
    }
}

fn row_background(ui: &egui::Ui, pal: &Palette, rect: Rect, selected: bool, hovered: bool) {
    let inner = rect.shrink2(Vec2::new(0.0, 1.0));
    if selected {
        ui.painter().rect_filled(inner, round(8), pal.accent.linear_multiply(if pal.dark { 0.16 } else { 0.10 }));
    } else if hovered {
        ui.painter().rect_filled(inner, round(8), pal.card_alt);
    }
}

fn card(ui: &mut egui::Ui, pal: &Palette, size: Vec2, add: impl FnOnce(&mut egui::Ui)) {
    let (rect, _) = ui.allocate_exact_size(size, Sense::hover());
    ui.painter().rect(rect, round(14), pal.card, Stroke::new(1.0, pal.border), egui::StrokeKind::Inside);
    let inner = rect.shrink(16.0);
    let mut child = ui.new_child(egui::UiBuilder::new().max_rect(inner).layout(Layout::top_down(Align::Min)));
    child.set_clip_rect(inner.expand(4.0).intersect(ui.clip_rect()));
    add(&mut child);
}

pub(super) fn chart_card(ui: &mut egui::Ui, pal: &Palette, title: &str, hint: &str, add: impl FnOnce(&mut egui::Ui)) {
    super::card(ui, pal, |ui| {
        ui.set_min_height(182.0);
        ui.spacing_mut().item_spacing.y = 3.0;
        ui.label(egui::RichText::new(title).size(15.0).strong().color(pal.text));
        ui.label(egui::RichText::new(hint).size(13.0).color(pal.muted));
        ui.add_space(4.0);
        add(ui);
    });
}

pub(super) fn picker(ui: &mut egui::Ui, id: &str, name: &str, value: &mut String, options: &[(String, String)]) {
    let selected = options.iter().find(|option| option.0 == *value).map_or(value.as_str(), |option| &option.1);
    let combo = egui::ComboBox::from_id_salt(id).width(130.0).selected_text(truncate(selected, 24)).show_ui(ui, |ui| {
        for (option, label) in options {
            ui.selectable_value(value, option.clone(), truncate(label, 60));
        }
    });
    combo.response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::ComboBox, true, name));
}

#[cfg(test)]
mod tests {
    use super::*;

    fn app() -> NativeApp {
        let mut app = NativeApp::new();
        app.sandbox_runs = vec![
            json!({"run_id": "a", "model": "m1", "task": "t", "status": "measured", "final_success": true, "final_score": 1.0, "generation_tok_s": 10.0, "ts": "2026-12-01T10:00:00"}),
            json!({"run_id": "b", "model": "m1", "task": "t", "status": "measured", "final_success": false, "final_score": 0.5, "generation_tok_s": 30.0, "ts": "2026-12-02T10:00:00"}),
            json!({"run_id": "c", "model": "m2", "task": "t", "status": "not_measured", "final_score": 0.0, "ts": "2026-12-03T10:00:00"}),
        ];
        app
    }

    #[test]
    fn a_run_that_was_not_measured_does_not_lower_the_average() {
        let bars = by_model(&app().all_runs(), test_score, "");
        assert_eq!(bars.len(), 1);
        assert_eq!((bars[0].id.as_str(), bars[0].value), ("m1", 75.0));
    }

    #[test]
    fn the_table_is_sorted_by_the_chosen_column() {
        let mut app = app();
        let order = |app: &NativeApp| app.sorted_rows().iter().map(|row| jstr(&row.raw, "run_id").to_string()).collect::<String>();
        assert_eq!(order(&app), "cba");
        app.results.sort = (Column::Speed, true);
        assert_eq!(order(&app), "bac");
        app.results.sort = (Column::Score, false);
        assert_eq!(order(&app), "cba");
    }

    #[test]
    fn a_finished_test_opens_its_new_run() {
        let mut app = app();
        let job = |status: &str| Ok(json!({"jobs": [{"job_id": "j", "task": "t", "model": "m1", "status": status}]}));
        app.results_message(ResultsMsg::Started(Ok(json!({"job_id": "j"}))));
        app.results_message(ResultsMsg::Live(job("running")));
        assert_eq!(app.results.running(), 1);
        app.results_message(ResultsMsg::Live(job("done")));
        assert_eq!(app.results.running(), 0);
        app.sandbox_runs.push(json!({"run_id": "new", "model": "m1", "task": "t", "status": "measured", "ts": "2026-12-04T10:00:00"}));
        app.results_refreshed();
        assert_eq!(app.results.selected.as_deref(), Some("new:m1:2026-12-04T10:00:00"));
    }

    #[test]
    fn axis_limits_and_dates_are_easy_to_read() {
        assert_eq!([round_up(0.0), round_up(6.1), round_up(47.0), round_up(120.0)], [1.0, 10.0, 50.0, 200.0]);
        assert_eq!(when("2026-12-04T09:05:00"), "4.12. 09:05");
        assert_eq!(when(""), "—");
    }
}
