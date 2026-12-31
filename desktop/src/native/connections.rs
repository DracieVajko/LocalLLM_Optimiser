//! Programs a model can work in: Blender and CAD programs such as Fusion.

use super::*;

const PAUSE: Duration = Duration::from_secs(3);

#[derive(Default)]
pub(super) struct Connections {
    pub list: Vec<Value>,
    asking: bool,
    asked: Option<Instant>,
    error: String,
}

#[cfg(test)]
impl Connections {
    /// Drawing alone sends no request.
    pub fn hold(&mut self) {
        self.asking = true;
    }
}

impl NativeApp {
    fn ask_connections(&mut self, open: Option<&str>) {
        let Some(port) = self.port else { return };
        self.connections.asking = true;
        self.connections.asked = Some(Instant::now());
        let path = open.map(|id| format!("/api/connections/{id}"));
        let tx = self.tx.clone();
        thread::spawn(move || {
            let answer = match path {
                Some(path) => search::ask(port, "POST", &path, Some(&json!({ "confirm": true }))),
                None => search::ask(port, "GET", "/api/connections", None),
            };
            let _ = tx.send(WorkerMsg::Connections(answer));
        });
    }

    pub(super) fn connections_message(&mut self, answer: Result<Value, String>) {
        self.connections.asking = false;
        match answer {
            Ok(value) => {
                self.connections.list = arr(&value, "connections").to_vec();
                self.connections.error.clear();
            }
            Err(reason) => self.connections.error = reason,
        }
    }

    /// One row per program, or only the one named. Asks again while it is shown.
    pub(super) fn connection_rows(&mut self, ui: &mut egui::Ui, pal: &Palette, only: Option<&str>) {
        ui.ctx().request_repaint_after(PAUSE);
        if !self.connections.asking && self.connections.asked.is_none_or(|at| at.elapsed() >= PAUSE) {
            self.ask_connections(None);
        }
        let mut open = None;
        for item in self.connections.list.iter().filter(|item| only.is_none_or(|id| jstr(item, "id") == id)) {
            let state = jstr(item, "state");
            ui.horizontal_wrapped(|ui| {
                ui.label(egui::RichText::new(jstr(item, "name")).strong());
                match state {
                    "connected" => badge(ui, pal, tr("CONNECTED"), pal.success, pal.success_bg),
                    "starting" => badge(ui, pal, tr("WORKING"), pal.muted, pal.card_alt),
                    "planned" => badge(ui, pal, tr("PLANNED"), pal.muted, pal.card_alt),
                    "missing" => badge(ui, pal, tr("NOT FOUND"), pal.error, pal.error_bg),
                    _ => badge(ui, pal, tr("NOT CONNECTED"), pal.warn, pal.warn_bg),
                }
                if matches!(state, "not_connected" | "restart" | "failed")
                    && ui.add_enabled(!self.connections.asking, egui::Button::new(tr("Connect"))).clicked()
                {
                    open = Some(jstr(item, "id").to_string());
                }
                if state == "missing" && !jstr(item, "website").is_empty() {
                    ui.hyperlink_to(tr("Open website"), jstr(item, "website"));
                }
            });
            ui.label(egui::RichText::new(connection_text(jstr(item, "id"), state, jstr(item, "message"))).size(13.0).color(pal.muted));
        }
        if !self.connections.error.is_empty() {
            ui.label(egui::RichText::new(&self.connections.error).size(13.0).color(pal.error));
        }
        if let Some(id) = open {
            self.ask_connections(Some(&id));
        }
    }

    pub(super) fn connections_panel(&mut self, ui: &mut egui::Ui, pal: &Palette) {
        panel(ui, pal, tr("Connections"), tr("Programs a model can work in"), |ui| {
            self.connection_rows(ui, pal, None);
            ui.add_space(4.0);
            ui.label(
                egui::RichText::new(tr("A Blender test clears the open scene; a copy is saved first. While connected, programs on this computer can control Blender or Fusion."))
                    .size(13.0)
                    .color(pal.muted),
            );
        });
    }
}

/// What to do next, in the language of the window.
fn connection_text(id: &str, state: &str, message: &str) -> String {
    match (id, state) {
        (_, "connected") => tr("Ready for tests.").into(),
        (_, "starting") => tr("Opening the program…").into(),
        (_, "planned") => tr("Its makers have not released the connection yet. The 3D tests are added when they do.").into(),
        (_, "missing") => tr("The program is not installed on this computer.").into(),
        ("blender", "not_connected") => tr("Click Connect to open Blender.").into(),
        ("blender", "restart") => tr("Blender is open but not connected. Save your work, close Blender and click Connect.").into(),
        ("fusion", "not_connected") => {
            tr("In Fusion open Preferences > General > API, turn on Fusion MCP Server and open a design.").into()
        }
        _ => tr_any(message),
    }
}
