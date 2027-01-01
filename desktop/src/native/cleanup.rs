//! Deleting results: ticked ones, by model, by result, or of models that are gone.
//!
//! The window counts the results, the user sees the number and the models, and
//! only the ids of exactly those results are sent to the engine.

use super::*;
use std::collections::BTreeSet;

/// The choice of models that are no longer on this computer.
const GONE: &str = "gone";

pub(super) enum CleanupMsg {
    Models(Result<Value, String>),
    Deleted(Result<Value, String>),
}

#[derive(Default)]
pub(super) struct Cleanup {
    pub ticked: BTreeSet<String>,
    pub open: bool,
    only_ticked: bool,
    model: String,
    status: String,
    /// Which models are still here, from the engine.
    here: Option<Result<Value, String>>,
    asking: bool,
    kept_models: BTreeSet<String>,
    deleting: bool,
}

impl NativeApp {
    pub(super) fn cleanup_ticked(&mut self) {
        self.cleanup.open = true;
        self.cleanup.only_ticked = true;
    }

    /// Open the window for one model, or for all with "all".
    pub(super) fn cleanup_choose(&mut self, model: &str, status: &str) {
        // The disk is looked at again each time: models come and go.
        let (ticked, asking) = (std::mem::take(&mut self.cleanup.ticked), self.cleanup.asking);
        self.cleanup = Cleanup { ticked, asking, open: true, model: model.into(), status: status.into(), ..Cleanup::default() };
    }

    pub(super) fn ask_models_here(&mut self) {
        let Some(port) = self.port else { return };
        if self.cleanup.asking || cfg!(test) {
            return;
        }
        self.cleanup.asking = true;
        let tx = self.tx.clone();
        thread::spawn(move || {
            let answer = search::ask(port, "GET", "/api/results/models", None);
            let _ = tx.send(WorkerMsg::Cleanup(CleanupMsg::Models(answer)));
        });
    }

    pub(super) fn cleanup_message(&mut self, message: CleanupMsg) {
        match message {
            CleanupMsg::Models(answer) => {
                self.cleanup.asking = false;
                self.cleanup.here = Some(answer);
            }
            CleanupMsg::Deleted(Ok(answer)) => {
                self.cleanup = Cleanup::default();
                self.results.selected = None;
                self.push_toast(trf!("Deleted results: {}", ji(&answer, "deleted").unwrap_or(0)));
                self.refresh();
            }
            CleanupMsg::Deleted(Err(reason)) => {
                self.cleanup.deleting = false;
                self.push_error(reason);
            }
        }
    }

    pub(super) fn cleanup_unknown(&self) -> bool {
        self.cleanup.here.is_none()
    }

    /// Models that have results but are no longer on this computer.
    pub(super) fn gone_models(&self) -> Vec<String> {
        let Some(Ok(answer)) = &self.cleanup.here else { return Vec::new() };
        arr(answer, "models").iter().filter(|model| !jbool(model, "installed")).map(|model| jstr(model, "model").to_string()).collect()
    }

    /// Exactly the results that the window would delete now.
    fn cleanup_rows(&self) -> Vec<RunRow> {
        let state = &self.cleanup;
        let gone = self.gone_models();
        self.all_runs()
            .into_iter()
            .filter(|row| row.status != "running")
            .filter(|row| {
                if state.only_ticked {
                    return state.ticked.contains(&row.id);
                }
                let model = match state.model.as_str() {
                    "all" => true,
                    GONE => gone.contains(&row.model_id) && !state.kept_models.contains(&row.model_id),
                    id => row.model_id == id,
                };
                model && (state.status == "all" || row.status == state.status)
            })
            .collect()
    }

    fn delete_results(&mut self, rows: &[RunRow]) {
        let Some(port) = self.port else { return };
        self.cleanup.deleting = true;
        let ids = |tests: bool| rows.iter().filter(|row| row.sandbox == tests).map(|row| if tests { jstr(&row.raw, "run_id") } else { &row.id }).collect::<Vec<_>>();
        let body = json!({"tests": ids(true), "searches": ids(false)});
        let tx = self.tx.clone();
        thread::spawn(move || {
            let answer = search::ask(port, "POST", "/api/results/delete", Some(&body));
            let _ = tx.send(WorkerMsg::Cleanup(CleanupMsg::Deleted(answer)));
        });
    }

    pub(super) fn cleanup_window(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        if !self.cleanup.open {
            return;
        }
        let mut open = true;
        let mut close = false;
        egui::Window::new(tr("Delete results"))
            .collapsible(false)
            .resizable(false)
            .anchor(egui::Align2::CENTER_CENTER, [0.0, 0.0])
            .default_width(480.0)
            .frame(egui::Frame::window(ui.style()).inner_margin(egui::Margin::same(16)))
            .open(&mut open)
            .show(ui.ctx(), |ui| {
                ui.set_width(480.0);
                if !self.cleanup.only_ticked {
                    self.cleanup_choice(ui, pal);
                }
                let rows = self.cleanup_rows();
                let mut models: Vec<(String, usize)> = Vec::new();
                for row in &rows {
                    match models.iter_mut().find(|known| known.0 == row.model_label) {
                        Some(known) => known.1 += 1,
                        None => models.push((row.model_label.clone(), 1)),
                    }
                }
                ui.add_space(8.0);
                ui.label(egui::RichText::new(trf!("Results to delete: {}", rows.len())).size(16.0).strong().color(pal.text));
                egui::ScrollArea::vertical().id_salt("cleanup-models").max_height(150.0).show(ui, |ui| {
                    for (model, count) in &models {
                        ui.label(egui::RichText::new(format!("{model}: {count}")).size(13.0).color(pal.muted));
                    }
                });
                ui.add_space(6.0);
                ui.label(egui::RichText::new(tr("Their files are deleted too. This cannot be undone.")).size(13.0).color(pal.error));
                ui.add_space(10.0);
                ui.horizontal(|ui| {
                    let text = if self.cleanup.deleting { tr("Deleting…").to_string() } else { trf!("Delete: {}", rows.len()) };
                    let button = egui::Button::new(egui::RichText::new(text).strong().color(pal.error)).fill(pal.error_bg);
                    if ui.add_enabled(!rows.is_empty() && !self.cleanup.deleting, button).clicked() {
                        self.delete_results(&rows);
                    }
                    close = ui.button(tr("Cancel")).clicked();
                });
            });
        if !open || close {
            self.cleanup.open = false;
        }
    }

    fn cleanup_choice(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        let mut models: Vec<(String, String)> = Vec::new();
        for row in self.all_runs() {
            if !models.iter().any(|known| known.0 == row.model_id) {
                models.push((row.model_id, row.model_label));
            }
        }
        models.sort_by_key(|model| model.1.to_lowercase());
        models.insert(0, ("all".into(), tr("All models").into()));
        models.insert(1, (GONE.into(), tr("Models no longer on this computer").into()));
        let states = [("all", tr("All results")), ("success", tr("Passed")), ("failed", tr("Failed")), ("not_measured", tr("Not measured"))];
        results::picker(ui, "cleanup-model", tr("Model"), &mut self.cleanup.model, &models);
        ui.add_space(4.0);
        results::picker(ui, "cleanup-status", tr("Status"), &mut self.cleanup.status, &states.map(|(id, name)| (id.to_string(), name.to_string())));
        if self.cleanup.model != GONE {
            return;
        }
        if self.cleanup.here.is_none() {
            self.ask_models_here();
            ui.label(tr("Looking for the models on this computer…"));
            return;
        }
        if let Some(Err(reason)) = &self.cleanup.here {
            ui.label(egui::RichText::new(reason).color(pal.error));
            return;
        }
        let gone = self.gone_models();
        if gone.is_empty() {
            ui.label(tr("All models with results are still on this computer."));
        }
        ui.add_space(4.0);
        for id in gone {
            let mut on = !self.cleanup.kept_models.contains(&id);
            let name = truncate(&self.model_label(&id), 56);
            if ui.checkbox(&mut on, name).on_hover_text(&id).changed() {
                if on {
                    self.cleanup.kept_models.remove(&id);
                } else {
                    self.cleanup.kept_models.insert(id);
                }
            }
        }
        if let Some(Ok(answer)) = &self.cleanup.here {
            let silent: Vec<&str> = arr(answer, "silent").iter().filter_map(Value::as_str).collect();
            if !silent.is_empty() {
                message_line(ui, pal, &trf!("These programs are not running, so their models may be missing here: {}. Untick a model you still have.", silent.join(", ")));
            }
        }
    }
}

fn message_line(ui: &mut egui::Ui, pal: &Palette, text: &str) {
    ui.add_space(4.0);
    ui.add(egui::Label::new(egui::RichText::new(text).size(13.0).color(pal.warn)).wrap());
}

#[cfg(test)]
mod tests {
    use super::*;

    fn app() -> NativeApp {
        let mut app = NativeApp::new();
        let run = |id: &str, model: &str, passed: bool| json!({"run_id": id, "model": model, "task": "t", "ts": id, "status": "measured", "final_success": passed});
        app.sandbox_runs = vec![run("1", "a/kept", true), run("2", "a/kept", false), run("3", "a/gone", false), run("4", "a/also-gone", true)];
        app.runs = Vec::new();
        app
    }

    fn ids(app: &NativeApp) -> Vec<String> {
        let mut ids: Vec<String> = app.cleanup_rows().iter().map(|row| jstr(&row.raw, "run_id").to_string()).collect();
        ids.sort();
        ids
    }

    #[test]
    fn only_the_chosen_results_are_deleted() {
        let mut app = app();
        app.cleanup_choose("all", "failed");
        assert_eq!(ids(&app), ["2", "3"]);
        app.cleanup_choose("a/kept", "all");
        assert_eq!(ids(&app), ["1", "2"]);
        app.cleanup.ticked.insert(app.all_runs().iter().find(|row| jstr(&row.raw, "run_id") == "4").unwrap().id.clone());
        app.cleanup_ticked();
        assert_eq!(ids(&app), ["4"]);
    }

    #[test]
    fn nothing_counts_as_gone_until_the_engine_says_so() {
        let mut app = app();
        app.cleanup_choose(GONE, "all");
        assert!(ids(&app).is_empty());
        let model = |id: &str, installed: bool| json!({"model": id, "installed": installed});
        app.cleanup_message(CleanupMsg::Models(Ok(json!({"models": [model("a/kept", true), model("a/gone", false), model("a/also-gone", false)], "silent": []}))));
        assert_eq!(ids(&app), ["3", "4"]);
        app.cleanup.kept_models.insert("a/also-gone".into());
        assert_eq!(ids(&app), ["3"]);
    }
}
