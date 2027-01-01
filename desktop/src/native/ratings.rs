//! How good the models are, and which one to keep.
//!
//! The engine counts (`/api/ratings`, `/api/ratings/compare`); these pages
//! choose what is counted and put the facts into words.

use super::results::Bar;
use super::*;
use std::collections::BTreeSet;

const AREAS: [&str; 9] = ["web", "writing", "research", "thinking", "security", "cad", "blender", "vision", "custom"];
const MOST_COMPARED: usize = 12;

pub(super) enum RatingsMsg {
    Ratings(String, Result<Value, String>),
    Compared(String, Result<Value, String>),
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(super) enum Measure {
    Score,
    First,
    Passed,
    Speed,
    Reading,
    Time,
    Thinking,
    Output,
}

impl Measure {
    pub const ALL: [Measure; 8] = [
        Measure::Score, Measure::First, Measure::Passed, Measure::Speed,
        Measure::Reading, Measure::Time, Measure::Thinking, Measure::Output,
    ];

    fn key(self) -> &'static str {
        match self {
            Measure::Score => "score",
            Measure::First => "first_score",
            Measure::Passed => "passed",
            Measure::Speed => "speed",
            Measure::Reading => "prompt_speed",
            Measure::Time => "time_s",
            Measure::Thinking => "thinking",
            Measure::Output => "output",
        }
    }

    fn label(self) -> &'static str {
        match self {
            Measure::Score => tr("Score"),
            Measure::First => tr("First try"),
            Measure::Passed => tr("Passed"),
            Measure::Speed => tr("Writing speed"),
            Measure::Reading => tr("Prompt reading speed"),
            Measure::Time => tr("Time for a test"),
            Measure::Thinking => tr("Thinking tokens"),
            Measure::Output => tr("Answer tokens"),
        }
    }

    /// A smaller number is the better one.
    fn low_is_good(self) -> bool {
        matches!(self, Measure::Time | Measure::Thinking | Measure::Output)
    }

    /// Long answers are neither good nor bad.
    fn has_best(self) -> bool {
        !matches!(self, Measure::Thinking | Measure::Output)
    }

    fn of(self, item: &Value) -> Option<f64> {
        jf(item, self.key())
    }

    fn show(self, value: Option<f64>) -> String {
        let Some(number) = value else { return "—".into() };
        match self {
            Measure::Score | Measure::First => format!("{number:.0}"),
            Measure::Passed => format!("{number:.0} %"),
            Measure::Speed | Measure::Reading => format!("{number:.1} tok/s"),
            Measure::Time => results::seconds(value),
            Measure::Thinking | Measure::Output => format!("{number:.0}"),
        }
    }
}

#[derive(Default)]
struct Question {
    /// The address of the newest question; an answer to an older one is dropped.
    asked: String,
    answer: Value,
    error: String,
}

pub(super) struct Ratings {
    /// Nothing chosen means everything.
    models: BTreeSet<String>,
    tasks: BTreeSet<String>,
    area: String,
    pub measure: Measure,
    sort: (Option<Measure>, bool),
    rated: Question,
    pub compared: Vec<String>,
    compared_tasks: BTreeSet<String>,
    comparison: Question,
    #[cfg(test)]
    held: bool,
}

impl Default for Ratings {
    fn default() -> Self {
        Self {
            models: BTreeSet::new(),
            tasks: BTreeSet::new(),
            area: String::new(),
            measure: Measure::Score,
            sort: (Some(Measure::Score), true),
            rated: Question::default(),
            compared: Vec::new(),
            compared_tasks: BTreeSet::new(),
            comparison: Question::default(),
            #[cfg(test)]
            held: false,
        }
    }
}

impl Ratings {
    /// New runs arrived: ask again, and keep the old answer until then.
    pub fn outdated(&mut self) {
        self.rated.asked.clear();
        self.comparison.asked.clear();
    }

    #[cfg(test)]
    pub fn show(&mut self, rated: Value, compared: Value) {
        self.held = true;
        self.rated.answer = rated;
        self.comparison.answer = compared;
    }
}

pub(super) fn area_label(area: &str) -> &'static str {
    match area {
        "web" => tr("Web pages and games"),
        "writing" => tr("Writing"),
        "research" => tr("Research"),
        "thinking" => tr("Thinking and logic"),
        "security" => tr("Security"),
        "cad" => tr("3D parts (CAD)"),
        "blender" => tr("Blender"),
        "vision" => tr("Pictures"),
        _ => tr("Own tests"),
    }
}

fn address(path: &str, models: impl Iterator<Item = impl AsRef<str>>, tasks: &BTreeSet<String>, area: &str) -> String {
    let mut parts: Vec<String> = models.map(|id| format!("model={}", api::encode_segment(id.as_ref()))).collect();
    parts.extend(tasks.iter().map(|id| format!("task={}", api::encode_segment(id))));
    if !area.is_empty() {
        parts.push(format!("area={}", api::encode_segment(area)));
    }
    format!("{path}?{}", parts.join("&"))
}

/// A list in which any number of lines can be ticked. Nothing ticked = everything.
fn many(ui: &mut egui::Ui, id: &str, name: &str, chosen: &mut BTreeSet<String>, options: &[(String, String)]) {
    let text = match chosen.len() {
        0 => trf!("{}: all", name),
        1 => options.iter().find(|option| chosen.contains(&option.0)).map_or_else(|| name.to_string(), |option| truncate(&option.1, 24)),
        count => trf!("{}: {} chosen", name, count),
    };
    let combo = egui::ComboBox::from_id_salt(id)
        .width(210.0)
        .height(360.0)
        .close_behavior(egui::PopupCloseBehavior::CloseOnClickOutside)
        .selected_text(text)
        .show_ui(ui, |ui| {
            if ui.add_enabled(!chosen.is_empty(), egui::Button::new(tr("Show all"))).clicked() {
                chosen.clear();
            }
            for (option, label) in options {
                let mut on = chosen.contains(option);
                if ui.checkbox(&mut on, truncate(label, 60)).changed() {
                    if on {
                        chosen.insert(option.clone());
                    } else {
                        chosen.remove(option);
                    }
                }
            }
        });
    combo.response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::ComboBox, true, name));
}

/// Score of every model in every area; a darker field is a higher score.
fn heat(ui: &mut egui::Ui, pal: &Palette, rows: &[(String, &Value)], areas: &[&str]) {
    let name = (ui.available_width() * 0.26).clamp(150.0, 300.0);
    let width = ((ui.available_width() - name) / areas.len().max(1) as f32).max(44.0);
    ui.spacing_mut().item_spacing.y = 0.0;
    let (top, _) = ui.allocate_exact_size(Vec2::new(ui.available_width(), 24.0), Sense::hover());
    for (index, area) in areas.iter().enumerate() {
        let x = top.left() + name + width * index as f32;
        results::put(ui, Pos2::new(x + 6.0, top.center().y), results::fitted(ui, area_label(area), 12.0, pal.muted, width - 8.0), pal.muted);
    }
    for (label, model) in rows {
        let (line, _) = ui.allocate_exact_size(Vec2::new(ui.available_width(), 30.0), Sense::hover());
        results::put(ui, line.left_center(), results::fitted(ui, label, 13.0, pal.text, name - 12.0), pal.text);
        for (index, area) in areas.iter().enumerate() {
            let cell = Rect::from_min_size(Pos2::new(line.left() + name + width * index as f32, line.top()), Vec2::new(width, 30.0)).shrink(1.0);
            let found = arr(model, "areas").iter().find(|item| jstr(item, "area") == *area);
            let score = found.and_then(|item| jf(item, "score"));
            let fill = score.map_or(pal.card_alt, |score| heat_color(pal, score));
            ui.painter().rect_filled(cell, 4.0, fill);
            let text = Measure::Score.show(score);
            let color = if score.is_some() { pal.text } else { pal.muted };
            ui.painter().text(cell.center(), Align2::CENTER_CENTER, &text, FontId::proportional(13.0), color);
            let spoken = match score {
                Some(_) => trf!("{}, {}: score {}, {} tests", label, area_label(area), text, found.and_then(|item| ji(item, "tests")).unwrap_or(0)),
                None => trf!("{}, {}: not tested", label, area_label(area)),
            };
            let response = ui.interact(cell, ui.scope_id().with((label, area)), Sense::hover());
            response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Label, true, &spoken));
            response.on_hover_text(spoken);
        }
    }
}

pub(super) fn heat_color(pal: &Palette, score: f64) -> Color32 {
    mix_color(pal.card, pal.accent, (score / 100.0).clamp(0.0, 1.0) as f32 * if pal.dark { 0.34 } else { 0.38 })
}

/// Speed against score, one named mark for each model.
fn map(ui: &mut egui::Ui, pal: &Palette, rows: &[(String, &Value)], height: f32) {
    let points: Vec<(&str, f64, f64)> = rows
        .iter()
        .filter_map(|(label, model)| Some((label.as_str(), Measure::Speed.of(model)?, Measure::Score.of(model)?)))
        .collect();
    if points.is_empty() {
        empty_state(ui, pal, tr("Nothing measured in this selection yet."));
        return;
    }
    let (area, response) = ui.allocate_exact_size(Vec2::new(ui.available_width(), height), Sense::hover());
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Image, true, trf!("Speed and score of {} models. The table has the same numbers.", points.len())));
    let plot = Rect::from_min_max(area.min + Vec2::new(32.0, 8.0), area.max - Vec2::new(14.0, 22.0));
    let limit = results::round_up(points.iter().map(|point| point.1).fold(1.0, f64::max));
    let (painter, font) = (ui.painter(), FontId::proportional(12.0));
    for score in [0.0, 50.0, 100.0] {
        let y = plot.bottom() - plot.height() * score as f32 / 100.0;
        painter.hline(plot.x_range(), y, Stroke::new(1.0, pal.border));
        painter.text(Pos2::new(plot.left() - 7.0, y), Align2::RIGHT_CENTER, format!("{score:.0}"), font.clone(), pal.muted);
    }
    painter.text(Pos2::new(plot.left(), plot.bottom() + 5.0), Align2::LEFT_TOP, "0", font.clone(), pal.muted);
    painter.text(Pos2::new(plot.right(), plot.bottom() + 5.0), Align2::RIGHT_TOP, format!("{limit} tok/s"), font.clone(), pal.muted);
    let place = |speed: f64, score: f64| {
        Pos2::new(plot.left() + plot.width() * (speed / limit) as f32, plot.bottom() - plot.height() * (score / 100.0).clamp(0.0, 1.0) as f32)
    };
    for (_, speed, score) in &points {
        painter.circle_filled(place(*speed, *score), 7.0, pal.card);
        painter.circle_filled(place(*speed, *score), 5.0, pal.accent);
    }
    // A name is written where no other name or mark is in its way; all are in the tooltip.
    let mut taken: Vec<Rect> = points.iter().map(|point| Rect::from_center_size(place(point.1, point.2), Vec2::splat(12.0))).collect();
    for (label, speed, score) in &points {
        let text = results::fitted(ui, label, 12.0, pal.text, 130.0);
        let at = place(*speed, *score);
        let size = text.size();
        let spots = [
            Vec2::new(10.0, -size.y / 2.0), Vec2::new(-size.x - 10.0, -size.y / 2.0),
            Vec2::new(-size.x / 2.0, 8.0), Vec2::new(-size.x / 2.0, -size.y - 8.0),
        ];
        if let Some(spot) = spots.into_iter().map(|shift| Rect::from_min_size(at + shift, size)).find(|spot| {
            area.contains_rect(*spot) && !taken.iter().any(|other| other.intersects(*spot))
        }) {
            painter.galley(spot.min, text, pal.text);
            taken.push(spot);
        }
    }
    let near = response.hover_pos().and_then(|pointer| {
        points.iter().filter(|point| place(point.1, point.2).distance(pointer) < 16.0)
            .min_by(|a, b| place(a.1, a.2).distance(pointer).total_cmp(&place(b.1, b.2).distance(pointer)))
    });
    if let Some((label, speed, score)) = near {
        painter.circle_stroke(place(*speed, *score), 9.0, Stroke::new(1.5, pal.text));
        response.on_hover_text_at_pointer(format!("{label}\n{}", trf!("Score {} · {} tok/s", format!("{score:.0}"), format!("{speed:.1}"))));
    }
}

/// The best model for a number. A model with few tests cannot win over one with many.
fn leader(models: &[Value], measure: Measure) -> Option<&Value> {
    let most = models.iter().filter_map(|model| ji(model, "tests")).max()?;
    let counted = models.iter().filter(|model| ji(model, "tests").unwrap_or(0) * 2 >= most && measure.of(model).is_some_and(|value| value > 0.0));
    let order = |a: &&Value, b: &&Value| measure.of(a).unwrap_or(0.0).total_cmp(&measure.of(b).unwrap_or(0.0));
    if measure.low_is_good() { counted.min_by(order) } else { counted.max_by(order) }
}

impl NativeApp {
    fn ask_ratings(&mut self, path: String, compared: bool) {
        #[cfg(test)]
        if self.ratings.held {
            return;
        }
        let Some(port) = self.port else { return };
        let question = if compared { &mut self.ratings.comparison } else { &mut self.ratings.rated };
        if question.asked == path {
            return;
        }
        question.asked = path.clone();
        let tx = self.tx.clone();
        thread::spawn(move || {
            let answer = search::ask(port, "GET", &path, None);
            let message = if compared { RatingsMsg::Compared(path, answer) } else { RatingsMsg::Ratings(path, answer) };
            let _ = tx.send(WorkerMsg::Ratings(message));
        });
    }

    pub(super) fn ratings_message(&mut self, message: RatingsMsg) {
        let (question, path, answer) = match message {
            RatingsMsg::Ratings(path, answer) => (&mut self.ratings.rated, path, answer),
            RatingsMsg::Compared(path, answer) => (&mut self.ratings.comparison, path, answer),
        };
        if question.asked != path {
            return;
        }
        match answer {
            Ok(value) => {
                question.answer = value;
                question.error.clear();
            }
            Err(reason) => question.error = reason,
        }
    }

    /// Id and name of every model that has a result.
    fn rated_models(&self) -> Vec<(String, String)> {
        let ids = arr(&self.ratings.rated.answer, "all_models").iter().filter_map(Value::as_str);
        let mut models: Vec<(String, String)> = ids.map(|id| (id.to_string(), self.model_label(id))).collect();
        models.sort_by_key(|model| model.1.to_lowercase());
        models
    }

    fn test_options(&self, items: &[Value]) -> Vec<(String, String)> {
        items.iter().map(|item| {
            let task = jstr(item, "task");
            (task.to_string(), format!("{} · {}", area_label(jstr(item, "area")), self.test_label(task)))
        }).collect()
    }

    // ------------------------------------------------------------- ratings

    pub(super) fn ratings_view(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        self.page_header(ui, pal, tr("Every test counts once, however often it was repeated. Results of older scoring rules are not mixed in."));
        let chosen = &self.ratings;
        self.ask_ratings(address("/api/ratings", chosen.models.iter(), &chosen.tasks, &chosen.area), false);
        let answer = self.ratings.rated.answer.clone();
        if !self.ratings.rated.error.is_empty() {
            toast_line(ui, pal, Icon::Alert, &self.ratings.rated.error, pal.error);
        }
        if answer.is_null() {
            if self.ratings.rated.error.is_empty() {
                ui.spinner();
            }
            return;
        }
        if arr(&answer, "all_models").is_empty() {
            empty_state(ui, pal, tr("No test has been measured yet. Start one with New run."));
            return;
        }
        let (models, tests) = (self.rated_models(), self.test_options(arr(&answer, "all_tasks")));
        ui.horizontal_wrapped(|ui| {
            many(ui, "rated-models", tr("Models"), &mut self.ratings.models, &models);
            let mut areas = vec![(String::new(), tr("All areas").to_string())];
            areas.extend(AREAS.iter().filter(|area| arr(&answer, "all_tasks").iter().any(|item| jstr(item, "area") == **area)).map(|area| ((*area).to_string(), area_label(area).to_string())));
            results::picker(ui, "rated-area", tr("Area"), &mut self.ratings.area, &areas);
            many(ui, "rated-tests", tr("Tests"), &mut self.ratings.tasks, &tests);
            let any = !self.ratings.models.is_empty() || !self.ratings.tasks.is_empty() || !self.ratings.area.is_empty();
            if any && ui.button(tr("Clear filters")).clicked() {
                self.ratings.models.clear();
                self.ratings.tasks.clear();
                self.ratings.area.clear();
            }
        });
        gap(ui);
        let list = arr(&answer, "models");
        if list.is_empty() {
            empty_state(ui, pal, tr("No result fits these filters."));
            return;
        }
        let named: Vec<(String, &Value)> = list.iter().map(|model| (self.model_label(jstr(model, "model")), model)).collect();
        card_row(ui, "kpi", 4, |cols| {
            let cards = [
                (Measure::Score, tr("Best score"), "/100", 0), (Measure::Speed, tr("Fastest writing"), "tok/s", 1),
                (Measure::Reading, tr("Fastest reading"), "tok/s", 0), (Measure::Time, tr("Shortest time"), "s", 0),
            ];
            for (col, (measure, title, unit, decimals)) in cols.iter_mut().zip(cards) {
                let best = leader(list, measure);
                let name = best.map_or_else(String::new, |model| self.model_label(jstr(model, "model")));
                kpi_card(col, pal, title, &fmt_num(best.and_then(|model| measure.of(model)), decimals), unit, &name);
            }
        });
        gap(ui);
        let mut picked = None;
        card_row(ui, "blocks", 2, |cols| {
            results::chart_card(&mut cols[0], pal, tr("Models side by side"), tr("Click a model to see its runs."), |ui| {
                let options = Measure::ALL.map(|measure| (format!("{measure:?}"), measure.label().to_string()));
                let mut value = format!("{:?}", self.ratings.measure);
                results::picker(ui, "rated-measure", tr("What to show"), &mut value, &options);
                self.ratings.measure = Measure::ALL.into_iter().find(|measure| format!("{measure:?}") == value).unwrap_or(Measure::Score);
                let measure = self.ratings.measure;
                let mut bars: Vec<Bar> = named.iter().filter_map(|(label, model)| {
                    let value = measure.of(model)?;
                    let tests = ji(model, "tests").unwrap_or(0);
                    Some(Bar {
                        id: jstr(model, "model").into(), label: label.clone(), value,
                        text: Some(measure.show(Some(value))),
                        hover: trf!("{}: {} {}, {} tests", label, measure.label(), measure.show(Some(value)), tests),
                    })
                }).collect();
                bars.sort_by(|a, b| if measure.low_is_good() { a.value.total_cmp(&b.value) } else { b.value.total_cmp(&a.value) });
                let max = if matches!(measure, Measure::Score | Measure::First | Measure::Passed) { 100.0 } else { bars.iter().map(|bar| bar.value).fold(0.0, f64::max) };
                ui.add_space(4.0);
                picked = results::bar_chart(ui, pal, &bars, max, "", 12);
            });
            results::chart_card(&mut cols[1], pal, tr("Speed and score"), tr("Up is better, right is faster."), |ui| {
                let height = 300.0;
                map(ui, pal, &named, height);
            });
        });
        gap(ui);
        let areas: Vec<&str> = AREAS.into_iter().filter(|area| list.iter().any(|model| arr(model, "areas").iter().any(|item| jstr(item, "area") == *area))).collect();
        panel(ui, pal, tr("Where each model is good"), tr("Average score in each area. A stronger colour is a higher score, a dash was not tested."), |ui| heat(ui, pal, &named, &areas));
        gap(ui);
        panel(ui, pal, tr("All numbers"), tr("Click a heading to sort. Times and tokens are averages for one test, retakes included."), |ui| {
            self.rating_table(ui, pal, &named, &mut picked);
        });
        gap(ui);
        for pair in named.chunks(2) {
            card_row(ui, "model-summaries", 2, |cols| {
                for (col, (label, model)) in cols.iter_mut().zip(pair) {
                    panel(col, pal, label, &trf!("{} tests, {} runs", ji(model, "tests").unwrap_or(0), ji(model, "runs").unwrap_or(0)), |ui| summary(ui, pal, model));
                }
            });
            gap(ui);
        }
        if let Some(id) = picked {
            self.clear_filters();
            self.model_filter = id;
            self.results.selected = None;
            self.view = View::Results;
        }
    }

    fn rating_table(&mut self, ui: &mut egui::Ui, pal: &Palette, named: &[(String, &Value)], picked: &mut Option<String>) {
        let (by, down) = self.ratings.sort;
        let mut rows: Vec<&(String, &Value)> = named.iter().collect();
        rows.sort_by(|a, b| {
            let order = match by {
                None => b.0.to_lowercase().cmp(&a.0.to_lowercase()),
                Some(measure) => {
                    // A missing number belongs to the end in both directions.
                    let missing = if down { f64::NEG_INFINITY } else { f64::INFINITY };
                    measure.of(a.1).unwrap_or(missing).total_cmp(&measure.of(b.1).unwrap_or(missing))
                }
            };
            if down { order.reverse() } else { order }
        });
        egui::ScrollArea::horizontal().id_salt("rating-table").show(ui, |ui| {
            let width = column_width(ui, 10, 230.0, 14.0);
            egui::Grid::new("rating-grid").num_columns(10).min_col_width(width.max(64.0)).striped(true).spacing([14.0, 7.0]).show(ui, |ui| {
                let mut heading = |ui: &mut egui::Ui, column: Option<Measure>, name: &str| {
                    let active = by == column;
                    let text = if active { format!("{name} {}", if down { "▼" } else { "▲" }) } else { name.to_string() };
                    let text = egui::RichText::new(text).size(13.0).strong().color(if active { pal.text } else { pal.muted });
                    let response = ui.add(egui::Button::new(text).frame(false));
                    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, true, trf!("Sort by: {}", name)));
                    if response.clicked() {
                        let first = column.is_none_or(|measure| !measure.low_is_good());
                        self.ratings.sort = (column, if active { !down } else { first });
                    }
                };
                heading(ui, None, tr("Model"));
                for measure in Measure::ALL {
                    heading(ui, Some(measure), measure.label());
                }
                fill_cell(ui, |ui| ui.label(egui::RichText::new(tr("Tests")).size(13.0).strong().color(pal.muted)));
                ui.end_row();
                for (label, model) in rows {
                    if ui.add(egui::Button::new(egui::RichText::new(truncate(label, 34)).size(13.5).strong().color(pal.text)).frame(false)).on_hover_text(label).clicked() {
                        *picked = Some(jstr(model, "model").to_string());
                    }
                    for measure in Measure::ALL {
                        let mut text = measure.show(measure.of(model));
                        if measure == Measure::Thinking && jbool(model, "estimated") {
                            text = trf!("about {}", text);
                        }
                        ui.label(text);
                    }
                    fill_cell(ui, |ui| ui.label(ji(model, "tests").unwrap_or(0).to_string()));
                    ui.end_row();
                }
            });
        });
    }

    // ------------------------------------------------------------- compare

    pub(super) fn compare_view(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        self.page_header(ui, pal, tr("Choose the models first, then the tests all of them did. Only the same tests are compared."));
        self.ask_ratings(address("/api/ratings", self.ratings.models.iter(), &self.ratings.tasks, &self.ratings.area), false);
        let models = self.rated_models();
        if models.len() < 2 {
            empty_state(ui, pal, tr("Two models with at least one measured test are needed."));
            return;
        }
        panel(ui, pal, tr("1. Models"), tr("Choose two or more"), |ui| {
            ui.horizontal_wrapped(|ui| {
                for (id, label) in &models {
                    let at = self.ratings.compared.iter().position(|model| model == id);
                    let room = at.is_some() || self.ratings.compared.len() < MOST_COMPARED;
                    let text = egui::RichText::new(truncate(label, 40)).size(13.0).strong().color(if at.is_some() { pal.accent_text } else { pal.text });
                    let button = egui::Button::new(text).fill(if at.is_some() { pal.accent } else { pal.card_alt }).stroke(Stroke::new(1.0, if at.is_some() { pal.accent } else { pal.border }));
                    let response = ui.add_enabled(room, button).on_hover_text(id);
                    response.widget_info(|| egui::WidgetInfo::selected(egui::Role::Button, room, at.is_some(), label));
                    if response.clicked() {
                        match at {
                            Some(index) => {
                                self.ratings.compared.remove(index);
                            }
                            None => self.ratings.compared.push(id.clone()),
                        }
                        self.ratings.compared_tasks.clear();
                    }
                }
            });
        });
        gap(ui);
        if self.ratings.compared.len() < 2 {
            empty_state(ui, pal, tr("Choose at least two models above."));
            return;
        }
        let path = address("/api/ratings/compare", self.ratings.compared.iter(), &self.ratings.compared_tasks, "");
        self.ask_ratings(path, true);
        if !self.ratings.comparison.error.is_empty() {
            toast_line(ui, pal, Icon::Alert, &self.ratings.comparison.error, pal.error);
            return;
        }
        let answer = self.ratings.comparison.answer.clone();
        let same = arr(&answer, "models").iter().filter_map(Value::as_str).eq(self.ratings.compared.iter().map(String::as_str));
        if !same {
            ui.spinner();
            return;
        }
        let common = self.test_options(arr(&answer, "available"));
        panel(ui, pal, tr("2. Tests"), &trf!("{} tests were done by all chosen models", common.len()), |ui| {
            if common.is_empty() {
                results::message(ui, pal, tr("These models have no test in common yet. Run the same test with each of them."));
            } else {
                ui.horizontal(|ui| many(ui, "compared-tests", tr("Tests"), &mut self.ratings.compared_tasks, &common));
            }
            for id in self.ratings.compared.clone() {
                let missing: Vec<String> = answer.get("missing").map_or(&[][..], |all| arr(all, &id)).iter().filter_map(Value::as_str).map(|task| self.test_label(task)).collect();
                if !missing.is_empty() {
                    results::message(ui, pal, &trf!("{} did not do: {}", self.model_label(&id), truncate(&missing.join(", "), 200)));
                }
            }
        });
        let tests = arr(&answer, "tests");
        if tests.is_empty() {
            return;
        }
        gap(ui);
        let verdict = answer.get("verdict").unwrap_or(&Value::Null);
        panel(ui, pal, tr("Which one to keep"), "", |ui| self.verdict(ui, pal, verdict));
        gap(ui);
        let totals = arr(&answer, "totals");
        panel(ui, pal, tr("Side by side"), &trf!("Averages of {} common tests. The best number in a row is coloured and bold.", tests.len()), |ui| self.totals_table(ui, pal, totals));
        gap(ui);
        let mut open = None;
        panel(ui, pal, tr("Test by test"), tr("Score and time of each model. Click a score to open that result."), |ui| self.tests_table(ui, pal, tests, &mut open));
        if let [test] = tests {
            gap(ui);
            self.results_beside(ui, pal, test, &mut open);
        }
        if let Some(run) = open {
            let row = self.all_runs().into_iter().find(|row| row.sandbox && jstr(&row.raw, "run_id") == run);
            if let Some(row) = row {
                self.clear_filters();
                self.results.select(row.id);
                self.view = View::Results;
            }
        }
    }

    /// The facts of the engine as sentences.
    fn verdict(&self, ui: &mut egui::Ui, pal: &Palette, verdict: &Value) {
        let keep = jstr(verdict, "keep");
        let title = match jstr(verdict, "reason") {
            "score" => trf!("Keep {}: it does these tests better.", self.model_label(keep)),
            "time" => trf!("Keep {}: the results are as good and it needs less time.", self.model_label(keep)),
            _ => tr("The numbers do not decide: the models are equally good here. Compare how their results look, or run more tests.").to_string(),
        };
        ui.add(egui::Label::new(egui::RichText::new(title).size(17.0).strong().color(pal.text)).wrap());
        ui.add_space(6.0);
        for fact in arr(verdict, "facts") {
            let (model, than) = (self.model_label(jstr(fact, "model")), self.model_label(jstr(fact, "than")));
            let number = |key: &str, decimals| fmt_num(jf(fact, key), decimals);
            let text = match jstr(fact, "kind") {
                "better" => trf!("{} has an average score {} points higher than {}.", model, number("points", 0), than),
                "close" => trf!("The average scores differ by only {} points, which can be chance.", number("points", 1)),
                "quicker" => trf!("{} finishes a test {} times faster than {}.", model, number("times", 1), than),
                "area" => trf!("{}: {} leads by {} points.", area_label(jstr(fact, "area")), model, number("points", 0)),
                "thinks_more" => trf!("{} thinks a lot: about {} tokens for a test.", model, number("tokens", 0)),
                "few_tests" => trf!("Number of common tests: {}. Take this as a hint, not as a proof.", number("count", 0)),
                "mixed_rules" => trf!("Tests scored by different rules: {}. Repeat them with both models for a fair result.", number("count", 0)),
                _ => continue,
            };
            let (icon, color) = match jstr(fact, "kind") {
                "few_tests" | "mixed_rules" | "close" | "thinks_more" => (Icon::Info, pal.warn),
                _ => (Icon::Check, pal.success),
            };
            ui.horizontal(|ui| {
                let (rect, _) = ui.allocate_exact_size(Vec2::splat(16.0), Sense::hover());
                paint_icon(ui.painter(), rect, icon, color, 2.0);
                ui.add(egui::Label::new(egui::RichText::new(text).size(14.0).color(pal.text)).wrap());
            });
        }
        ui.add_space(4.0);
        results::message(ui, pal, tr("The score says whether a result works, not whether it is beautiful. Choose one test above to see the results next to each other."));
    }

    fn totals_table(&self, ui: &mut egui::Ui, pal: &Palette, totals: &[Value]) {
        egui::ScrollArea::horizontal().id_salt("totals").show(ui, |ui| {
            let columns = totals.len() + 1;
            let width = column_width(ui, columns, 190.0, 18.0).max(110.0);
            egui::Grid::new("totals-grid").num_columns(columns).min_col_width(width).striped(true).spacing([18.0, 7.0]).show(ui, |ui| {
                let names: Vec<String> = totals.iter().map(|model| truncate(&self.model_label(jstr(model, "model")), 30)).collect();
                let mut headers = vec![tr("Average")];
                headers.extend(names.iter().map(String::as_str));
                table_header(ui, pal, &headers);
                let mut line = |name: &str, values: Vec<Option<f64>>, low: bool, best: bool, show: &dyn Fn(Option<f64>) -> String| {
                    ui.label(name);
                    let known = values.iter().flatten().copied();
                    let top = if low { known.fold(f64::INFINITY, f64::min) } else { known.fold(f64::NEG_INFINITY, f64::max) };
                    let alone = values.iter().flatten().filter(|value| (**value - top).abs() < 1e-9).count() == 1;
                    for value in values {
                        let wins = best && alone && value == Some(top);
                        let text = egui::RichText::new(show(value));
                        ui.label(if wins { text.strong().color(pal.success) } else { text.color(pal.text) });
                    }
                    ui.end_row();
                };
                for measure in Measure::ALL {
                    line(measure.label(), totals.iter().map(|model| measure.of(model)).collect(), measure.low_is_good(), measure.has_best(), &|value| measure.show(value));
                }
                line(tr("Tests won"), totals.iter().map(|model| jf(model, "wins")).collect(), false, true, &|value| fmt_num(value, 0));
            });
        });
    }

    fn tests_table(&self, ui: &mut egui::Ui, pal: &Palette, tests: &[Value], open: &mut Option<String>) {
        egui::ScrollArea::horizontal().id_salt("compared").show(ui, |ui| {
            let columns = self.ratings.compared.len() + 1;
            let width = column_width(ui, columns, 260.0, 18.0).max(120.0);
            egui::Grid::new("compared-grid").num_columns(columns).min_col_width(width).striped(true).spacing([18.0, 7.0]).show(ui, |ui| {
                let names: Vec<String> = self.ratings.compared.iter().map(|id| truncate(&self.model_label(id), 30)).collect();
                let mut headers = vec![tr("Test")];
                headers.extend(names.iter().map(String::as_str));
                table_header(ui, pal, &headers);
                for test in tests {
                    ui.label(truncate(&self.test_label(jstr(test, "task")), 44));
                    for cell in arr(test, "results") {
                        let wins = jstr(test, "winner") == jstr(cell, "model");
                        let text = format!("{} · {}", Measure::Score.show(jf(cell, "score")), results::seconds(jf(cell, "time_s")));
                        let text = egui::RichText::new(text).size(13.5);
                        let text = if wins { text.strong().color(pal.success) } else { text.color(pal.text) };
                        if ui.add(egui::Button::new(text).frame(false)).on_hover_text(tr("Open this result")).clicked() {
                            *open = Some(jstr(cell, "run_id").to_string());
                        }
                    }
                    ui.end_row();
                }
            });
        });
    }

    /// One test: what each model made, next to each other.
    fn results_beside(&mut self, ui: &mut egui::Ui, pal: &Palette, test: &Value, open: &mut Option<String>) {
        let rows = self.all_runs();
        let cells = arr(test, "results");
        for part in cells.chunks(if cells.len() == 3 { 3 } else { 2 }) {
            card_row(ui, "beside", part.len().max(2), |cols| {
                for (col, cell) in cols.iter_mut().zip(part) {
                    let run = jstr(cell, "run_id");
                    let about = trf!("Score {} in {}", Measure::Score.show(jf(cell, "score")), results::seconds(jf(cell, "time_s")));
                    panel(col, pal, &self.model_label(jstr(cell, "model")), &about, |ui| {
                        if let Some(row) = rows.iter().find(|row| row.sandbox && jstr(&row.raw, "run_id") == run) {
                            self.result_preview(ui, pal, row);
                        }
                        if ui.button(tr("Open this result")).clicked() {
                            *open = Some(run.to_string());
                        }
                    });
                }
            });
            gap(ui);
        }
    }
}

/// Strong and weak areas of one model in words.
fn summary(ui: &mut egui::Ui, pal: &Palette, model: &Value) {
    let list = |key: &str| -> String {
        arr(model, key).iter().map(|item| format!("{} ({})", area_label(jstr(item, "area")), Measure::Score.show(jf(item, "score")))).collect::<Vec<_>>().join(", ")
    };
    let (strong, weak) = (list("strong"), list("weak"));
    let untested: Vec<&str> = arr(model, "untested").iter().filter_map(Value::as_str).map(area_label).collect();
    let mut line = |icon, color, title: &str, text: &str| {
        ui.horizontal(|ui| {
            let (rect, _) = ui.allocate_exact_size(Vec2::splat(16.0), Sense::hover());
            paint_icon(ui.painter(), rect, icon, color, 2.0);
            ui.add(egui::Label::new(egui::RichText::new(format!("{title}: {text}")).size(13.5).color(pal.text)).wrap());
        });
    };
    line(Icon::Check, pal.success, tr("Strong"), if strong.is_empty() { tr("nothing above 85 points yet") } else { &strong });
    line(Icon::Alert, pal.error, tr("Falls behind"), if weak.is_empty() { tr("nothing below 60 points") } else { &weak });
    if !untested.is_empty() {
        line(Icon::Info, pal.muted, tr("Not tested"), &untested.join(", "));
    }
    let first = Measure::First.of(model).zip(Measure::Score.of(model)).map(|(first, last)| last - first).filter(|gain| *gain >= 5.0);
    if let Some(gain) = first {
        line(Icon::Refresh, pal.accent, tr("Retakes"), &trf!("a second try adds {} points on average", format!("{gain:.0}")));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_question_names_every_filter_safely() {
        let tasks = BTreeSet::from(["cad_text_plate".to_string()]);
        assert_eq!(address("/api/ratings", ["a/b&c"].iter(), &tasks, "cad"), "/api/ratings?model=a%2Fb%26c&task=cad_text_plate&area=cad");
    }

    #[test]
    fn an_answer_to_an_older_question_is_dropped() {
        let mut app = NativeApp::new();
        app.ratings.rated.asked = "new".into();
        app.ratings_message(RatingsMsg::Ratings("old".into(), Ok(json!({"models": []}))));
        assert!(app.ratings.rated.answer.is_null());
        app.ratings_message(RatingsMsg::Ratings("new".into(), Ok(json!({"models": []}))));
        assert!(app.ratings.rated.answer.is_object());
    }

    #[test]
    fn one_lucky_test_does_not_make_the_best_model() {
        let models = [json!({"model": "lucky", "tests": 1, "score": 100.0, "time_s": 1.0}), json!({"model": "proved", "tests": 20, "score": 95.0, "time_s": 50.0})];
        assert_eq!(leader(&models, Measure::Score).map(|model| jstr(model, "model")), Some("proved"));
        assert_eq!(leader(&models, Measure::Time).map(|model| jstr(model, "model")), Some("proved"));
    }
}
