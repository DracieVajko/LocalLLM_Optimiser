//! How the window looks: colours, sizes and corners the user can choose.

use super::*;
use std::cell::Cell;

/// Rows of cards grow in steps of this, so a longer name does not move the page.
const STEP: f32 = 24.0;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum Colours {
    Paper,
    Ocean,
    Forest,
    Violet,
    Sunset,
    Contrast,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum Size {
    Small,
    Normal,
    Large,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) struct Look {
    pub colours: Colours,
    /// Buttons, rows and the space around them.
    pub elements: Size,
    pub corners: Size,
    pub menu: Size,
    /// Cards next to each other and below each other have one height.
    pub equal: bool,
    /// Models next to each other on the Models page; 0 is a list.
    pub models: u8,
}

impl Default for Look {
    fn default() -> Self {
        Self { colours: Colours::Paper, elements: Size::Normal, corners: Size::Normal, menu: Size::Normal, equal: true, models: 2 }
    }
}

thread_local!(static LOOK: Cell<Option<Look>> = const { Cell::new(None) });

pub(super) fn set(look: Look) {
    LOOK.with(|cell| cell.set(Some(look)));
}

fn get() -> Look {
    LOOK.with(Cell::get).unwrap_or_default()
}

fn by_size<T>(size: Size, small: T, normal: T, large: T) -> T {
    match size {
        Size::Small => small,
        Size::Normal => normal,
        Size::Large => large,
    }
}

/// A length that follows the chosen size of the elements.
pub(super) fn scaled(value: f32) -> f32 {
    (value * by_size(get().elements, 0.8, 1.0, 1.25)).round()
}

/// Space between two cards, in both directions.
pub(super) fn gap_size() -> f32 {
    by_size(get().elements, 8.0, 12.0, 18.0)
}

pub(super) fn card_margin() -> egui::Margin {
    egui::Margin::same(by_size(get().elements, 11, 16, 22))
}

pub(super) fn round(radius: u8) -> egui::CornerRadius {
    egui::CornerRadius::same(by_size(get().corners, radius / 5, radius, radius.saturating_mul(3) / 2))
}

pub(super) fn menu_width() -> f32 {
    by_size(get().menu, 218.0, 258.0, 310.0)
}

/// The height all cards of a row get when the tallest of them needs `natural`.
pub(super) fn block_height(natural: f32) -> f32 {
    if get().equal { (natural / STEP).ceil() * STEP } else { 0.0 }
}

impl Colours {
    pub const ALL: [Colours; 6] = [Colours::Paper, Colours::Ocean, Colours::Forest, Colours::Violet, Colours::Sunset, Colours::Contrast];

    pub fn label(self) -> &'static str {
        match self {
            Colours::Paper => tr("Paper"),
            Colours::Ocean => tr("Ocean"),
            Colours::Forest => tr("Forest"),
            Colours::Violet => tr("Violet"),
            Colours::Sunset => tr("Sunset"),
            Colours::Contrast => tr("High contrast"),
        }
    }

    /// Background, card, second card, border, soft border, accent, text on the accent.
    fn tones(self, dark: bool) -> Option<[u32; 7]> {
        Some(match (self, dark) {
            (Colours::Paper, _) => return None,
            (Colours::Ocean, false) => [0xeef4f7, 0xfcfeff, 0xf3f8fa, 0xd3dfe5, 0xe5edf1, 0x0b6285, 0xffffff],
            (Colours::Ocean, true) => [0x081118, 0x0f1a23, 0x14212b, 0x23343f, 0x182630, 0x5cc8f2, 0x06151d],
            (Colours::Forest, false) => [0xf0f4ee, 0xfdfffb, 0xf5f8f2, 0xd7e0d2, 0xe8eee4, 0x2c6e3f, 0xffffff],
            (Colours::Forest, true) => [0x0a110c, 0x121b14, 0x172219, 0x26352a, 0x1b271e, 0x7fd895, 0x08160c],
            (Colours::Violet, false) => [0xf4f1f8, 0xfefdff, 0xf8f5fc, 0xe0d9ea, 0xeee9f4, 0x6a3fc7, 0xffffff],
            (Colours::Violet, true) => [0x0f0c15, 0x17131f, 0x1d1827, 0x2f2840, 0x231d30, 0xbda2ff, 0x140c24],
            (Colours::Sunset, false) => [0xf8f2ec, 0xfffdfa, 0xfbf6f0, 0xe9dccf, 0xf3eae1, 0xa23d0d, 0xffffff],
            (Colours::Sunset, true) => [0x120d0a, 0x1b1512, 0x221b17, 0x372b24, 0x2a201b, 0xffa36b, 0x1f0e04],
            (Colours::Contrast, false) => [0xffffff, 0xffffff, 0xf2f2f2, 0x6b6b6b, 0xbdbdbd, 0x0033cc, 0xffffff],
            (Colours::Contrast, true) => [0x000000, 0x0a0a0a, 0x1a1a1a, 0x8c8c8c, 0x4d4d4d, 0xffe14d, 0x000000],
        })
    }

    pub fn palette(self, dark: bool) -> Palette {
        let mut pal = Palette::new(dark);
        let Some(tones) = self.tones(dark) else { return pal };
        [pal.bg, pal.card, pal.card_alt, pal.border, pal.border_soft, pal.accent, pal.accent_text] = tones.map(colour);
        pal.input_bg = if dark { pal.bg } else { pal.card };
        // The menu is dark in both modes, so its mark takes the light accent.
        if let Some(night) = self.tones(true) {
            (pal.lime, pal.lime_ink) = (colour(night[5]), colour(night[6]));
        }
        if self == Colours::Contrast {
            pal.text = if dark { Color32::WHITE } else { Color32::BLACK };
            pal.muted = if dark { Color32::from_gray(0xd0) } else { Color32::from_gray(0x33) };
            (pal.sidebar, pal.sidebar_text, pal.sidebar_muted) = (Color32::BLACK, Color32::WHITE, Color32::from_gray(0xd0));
        }
        pal
    }
}

fn colour(rgb: u32) -> Color32 {
    let [_, r, g, b] = rgb.to_be_bytes();
    Color32::from_rgb(r, g, b)
}

fn size_name(size: Size) -> &'static str {
    by_size(size, "small", "normal", "large")
}

fn size_of(name: &str) -> Size {
    [Size::Small, Size::Large].into_iter().find(|size| size_name(*size) == name).unwrap_or(Size::Normal)
}

impl Look {
    pub fn parse(value: &Value) -> Self {
        let name = jstr(value, "colours");
        Self {
            colours: Colours::ALL.into_iter().find(|colours| format!("{colours:?}") == name).unwrap_or(Colours::Paper),
            elements: size_of(jstr(value, "elements")),
            corners: size_of(jstr(value, "corners")),
            menu: size_of(jstr(value, "menu")),
            equal: value.get("equal").and_then(Value::as_bool).unwrap_or(true),
            models: value.get("models").and_then(Value::as_u64).filter(|count| *count <= 4).unwrap_or(2) as u8,
        }
    }

    pub fn to_json(self) -> Value {
        json!({
            "colours": format!("{:?}", self.colours), "elements": size_name(self.elements),
            "corners": size_name(self.corners), "menu": size_name(self.menu), "equal": self.equal, "models": self.models,
        })
    }
}

/// The choices, with a sample of every set of colours.
pub(super) fn chooser(ui: &mut egui::Ui, pal: &Palette, look: &mut Look) {
    ui.label(egui::RichText::new(tr("Colours")).size(13.0).color(pal.muted));
    ui.horizontal_wrapped(|ui| {
        for colours in Colours::ALL {
            let (sample, active) = (colours.palette(pal.dark), look.colours == colours);
            let text = results::fitted(ui, colours.label(), 13.0, sample.text, 130.0);
            let (rect, response) = ui.allocate_exact_size(Vec2::new(text.size().x + 46.0, 36.0), Sense::click());
            let edge = if active { Stroke::new(2.0, pal.accent) } else { Stroke::new(1.0, pal.border) };
            ui.painter().rect(rect, round(8), sample.card, edge, egui::StrokeKind::Inside);
            ui.painter().circle_filled(rect.left_center() + Vec2::new(18.0, 0.0), 7.0, sample.accent);
            results::put(ui, rect.left_center() + Vec2::new(33.0, 0.0), text, sample.text);
            response.widget_info(|| egui::WidgetInfo::selected(egui::Role::Button, true, active, colours.label()));
            if response.clicked() {
                look.colours = colours;
            }
        }
    });
    ui.add_space(6.0);
    choices(ui, pal, tr("Size of buttons, rows and spaces"), &mut look.elements, &[(Size::Small, tr("Compact")), (Size::Normal, tr("Normal")), (Size::Large, tr("Large"))]);
    choices(ui, pal, tr("Corners"), &mut look.corners, &[(Size::Small, tr("Sharp")), (Size::Normal, tr("Normal")), (Size::Large, tr("Round"))]);
    choices(ui, pal, tr("Width of the menu"), &mut look.menu, &[(Size::Small, tr("Narrow")), (Size::Normal, tr("Normal")), (Size::Large, tr("Wide"))]);
    choices(ui, pal, tr("Height of blocks"), &mut look.equal, &[(true, tr("All equal")), (false, tr("By content"))]);
    if *look != Look::default() && ui.button(tr("Back to the original look")).clicked() {
        *look = Look::default();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_look_is_remembered_and_a_broken_one_is_the_original() {
        let look = Look { colours: Colours::Violet, elements: Size::Small, corners: Size::Large, menu: Size::Large, equal: false, models: 3 };
        assert_eq!(Look::parse(&look.to_json()), look);
        assert_eq!(Look::parse(&json!({"colours": "Gone", "elements": 3})), Look::default());
    }

    #[test]
    fn rows_of_cards_keep_one_height_when_their_content_changes_a_little() {
        set(Look::default());
        assert_eq!(block_height(170.0), block_height(190.0));
        assert!(block_height(193.0) > block_height(190.0));
        set(Look { equal: false, ..Look::default() });
        assert_eq!(block_height(170.0), 0.0);
    }
}
