//! UI language for the window.
//!
//! The English text in the source is the key; translations come from JSON
//! dictionaries shared with the browser page (static/i18n/<lang>.json).
//! The tests refuse a visible text that is not wrapped in `tr`/`trf!` or has no Slovak.

use std::collections::HashMap;
use std::sync::OnceLock;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Lang {
    En,
    Sk,
    Cs,
    De,
    Pl,
    Hu,
    Uk,
    Es,
    Fr,
}

impl Lang {
    pub fn code(self) -> &'static str {
        match self {
            Lang::En => "en",
            Lang::Sk => "sk",
            Lang::Cs => "cs",
            Lang::De => "de",
            Lang::Pl => "pl",
            Lang::Hu => "hu",
            Lang::Uk => "uk",
            Lang::Es => "es",
            Lang::Fr => "fr",
        }
    }

    pub fn label(self) -> &'static str {
        match self {
            Lang::En => "English",
            Lang::Sk => "Slovenčina",
            Lang::Cs => "Čeština",
            Lang::De => "Deutsch",
            Lang::Pl => "Polski",
            Lang::Hu => "Magyar",
            Lang::Uk => "Українська",
            Lang::Es => "Español",
            Lang::Fr => "Français",
        }
    }

    pub fn from_code(code: &str) -> Option<Self> {
        match code {
            "en" => Some(Lang::En),
            "sk" => Some(Lang::Sk),
            "cs" => Some(Lang::Cs),
            "de" => Some(Lang::De),
            "pl" => Some(Lang::Pl),
            "hu" => Some(Lang::Hu),
            "uk" => Some(Lang::Uk),
            "es" => Some(Lang::Es),
            "fr" => Some(Lang::Fr),
            _ => None,
        }
    }

    /// The language of the system.
    pub fn system() -> Self {
        static SYSTEM: OnceLock<Lang> = OnceLock::new();
        *SYSTEM.get_or_init(|| match sys_locale::get_locale() {
            Some(locale) => {
                let l = locale.to_ascii_lowercase();
                for lang in [Lang::Sk, Lang::Cs, Lang::De, Lang::Pl, Lang::Hu, Lang::Uk, Lang::Es, Lang::Fr] {
                    if l.starts_with(lang.code()) {
                        return lang;
                    }
                }
                Lang::En
            }
            _ => Lang::En,
        })
    }
}

#[cfg(not(test))]
mod current {
    use super::Lang;
    use std::sync::atomic::{AtomicU8, Ordering};
    static LANG: AtomicU8 = AtomicU8::new(0);
    fn to_u8(lang: Lang) -> u8 {
        match lang {
            Lang::En => 0, Lang::Sk => 1, Lang::Cs => 2, Lang::De => 3, Lang::Pl => 4,
            Lang::Hu => 5, Lang::Uk => 6, Lang::Es => 7, Lang::Fr => 8,
        }
    }
    fn from_u8(v: u8) -> Lang {
        match v {
            1 => Lang::Sk, 2 => Lang::Cs, 3 => Lang::De, 4 => Lang::Pl,
            5 => Lang::Hu, 6 => Lang::Uk, 7 => Lang::Es, 8 => Lang::Fr,
            _ => Lang::En,
        }
    }
    pub fn set(lang: Lang) { LANG.store(to_u8(lang), Ordering::Relaxed); }
    pub fn get() -> Lang { from_u8(LANG.load(Ordering::Relaxed)) }
}

/// Tests run side by side, so each has a language of its own.
#[cfg(test)]
mod current {
    use super::Lang;
    use std::cell::Cell;
    thread_local!(static LANG: Cell<Lang> = const { Cell::new(Lang::En) });
    pub fn set(lang: Lang) { LANG.with(|c| c.set(lang)); }
    pub fn get() -> Lang { LANG.with(Cell::get) }
}

pub fn set(lang: Lang) {
    current::set(lang);
}

fn load_dict(json: &str) -> HashMap<String, String> {
    serde_json::from_str(json).unwrap_or_default()
}

fn dict_for(lang: Lang) -> &'static HashMap<String, String> {
    static SK: OnceLock<HashMap<String, String>> = OnceLock::new();
    static CS: OnceLock<HashMap<String, String>> = OnceLock::new();
    static DE: OnceLock<HashMap<String, String>> = OnceLock::new();
    static PL: OnceLock<HashMap<String, String>> = OnceLock::new();
    static HU: OnceLock<HashMap<String, String>> = OnceLock::new();
    static UK: OnceLock<HashMap<String, String>> = OnceLock::new();
    static ES: OnceLock<HashMap<String, String>> = OnceLock::new();
    static FR: OnceLock<HashMap<String, String>> = OnceLock::new();
    match lang {
        Lang::En => {
            static EN: OnceLock<HashMap<String, String>> = OnceLock::new();
            EN.get_or_init(HashMap::new)
        }
        Lang::Sk => SK.get_or_init(|| load_dict(include_str!("../../lm_optimizer/ui/static/i18n/sk.json"))),
        Lang::Cs => CS.get_or_init(|| load_dict(include_str!("../../lm_optimizer/ui/static/i18n/cs.json"))),
        Lang::De => DE.get_or_init(|| load_dict(include_str!("../../lm_optimizer/ui/static/i18n/de.json"))),
        Lang::Pl => PL.get_or_init(|| load_dict(include_str!("../../lm_optimizer/ui/static/i18n/pl.json"))),
        Lang::Hu => HU.get_or_init(|| load_dict(include_str!("../../lm_optimizer/ui/static/i18n/hu.json"))),
        Lang::Uk => UK.get_or_init(|| load_dict(include_str!("../../lm_optimizer/ui/static/i18n/uk.json"))),
        Lang::Es => ES.get_or_init(|| load_dict(include_str!("../../lm_optimizer/ui/static/i18n/es.json"))),
        Lang::Fr => FR.get_or_init(|| load_dict(include_str!("../../lm_optimizer/ui/static/i18n/fr.json"))),
    }
}

/// Slovak dictionary (used by tests/coverage checks).
#[cfg(test)]
pub fn dictionary() -> &'static HashMap<String, String> {
    dict_for(Lang::Sk)
}

/// A text of the window in the chosen language.
pub fn tr(text: &'static str) -> &'static str {
    let lang = current::get();
    if lang == Lang::En {
        return text;
    }
    dict_for(lang).get(text).map_or(text, String::as_str)
}

/// A word that comes from the engine (a state, a name of a test). Unknown words
/// are shown as they are; an underscore is never shown.
pub fn tr_any(text: &str) -> String {
    let lang = current::get();
    if lang != Lang::En {
        if let Some(found) = dict_for(lang).get(text) {
            return found.clone();
        }
    }
    if text.contains(' ') {
        text.to_string()
    } else {
        text.replace('_', " ")
    }
}

/// Put `args` into `template`: `{}` takes the next one, `{1}` the second.
pub fn fill(template: &str, args: &[String]) -> String {
    let (mut out, mut rest, mut next) = (String::new(), template, 0);
    while let Some(open) = rest.find('{') {
        let Some(close) = rest[open..].find('}').map(|at| open + at) else { break };
        out.push_str(&rest[..open]);
        let index = rest[open + 1..close].parse().unwrap_or_else(|_| {
            next += 1;
            next - 1
        });
        out.push_str(args.get(index).map_or("", String::as_str));
        rest = &rest[close + 1..];
    }
    out + rest
}

/// A value as `trf!` puts it into a text.
pub fn shown(value: &dyn std::fmt::Display) -> String {
    value.to_string()
}

/// `format!` for a translated text. The text uses plain `{}` only.
#[macro_export]
macro_rules! trf {
    ($text:literal $(, $arg:expr)* $(,)?) => {
        $crate::i18n::fill($crate::i18n::tr($text), &[$($crate::i18n::shown(&$arg)),*])
    };
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Texts that are the same in both languages: names, units, commands.
    const SAME: &[&str] = &[
        "LLMOptimiser", "LM Studio", "Ollama", "Unsloth", "Unsloth Desktop", "CPU", "GPU", "VRAM", "MTP", "MoE",
        "ID", "Enter", "Shift D", "Ctrl + / −", "Ctrl 0", "English", "Slovenčina", "GitHub: {message}", "llama.cpp", "llama.cpp URL", "WINDIR", "HOME", "PATH",
        "LOCALAPPDATA", "PYTHONUNBUFFERED", "PYTHONUTF8",
        "PUT", "POST", "GET", "DELETE", "Not Found", "Content-Type", "User-Agent",
    ];

    fn is_visible(text: &str) -> bool {
        let words = regex_free_words(text);
        let shown = text.chars().next().is_some_and(char::is_uppercase) || text.contains(' ') || text == "online" || text == "offline";
        words && shown && !SAME.contains(&text) && !is_technical(text)
    }

    /// A small word given straight to a label or a badge.
    fn is_shown_here(before: &str, text: &str) -> bool {
        (before.contains("ui.label(") || before.contains("badge(ui"))
            && ["ui.label(", "badge(ui, pal,", "{"].iter().any(|end| before.trim_end().ends_with(end))
            && text.len() > 2
            && text.chars().all(char::is_alphabetic)
            && !SAME.contains(&text)
    }

    /// At least two letters in a row outside `{...}`.
    fn regex_free_words(text: &str) -> bool {
        let (mut depth, mut run) = (0, 0);
        for c in text.chars() {
            match c {
                '{' => depth += 1,
                '}' => depth -= 1,
                _ => {}
            }
            run = if depth == 0 && c.is_alphabetic() { run + 1 } else { 0 };
            if run >= 2 {
                return true;
            }
        }
        false
    }

    fn is_technical(text: &str) -> bool {
        const UNITS: &[&str] = &["ms", "GB", "MB", "KB", "t/s", "s", "tok/s"];
        let only_units = text
            .split([' ', '·'])
            .filter(|part| !part.is_empty() && !part.starts_with('{'))
            .all(|part| UNITS.contains(&part));
        only_units
            || text.contains("CARGO_")
            || text.contains(".ttf")
            || text.contains("\\\\")
            || text.contains("HTTP/1")
            || text.contains("import ")
            || text.starts_with("llmoptimiser ")
            || text.starts_with("llmoptimiser-")
            || text.starts_with("LM_OPTIMIZER")
            || text.starts_with("Library/")
            || text.starts_with("Contents")
            || text.contains(".exe")
            || text.contains(".app")
            || text.contains(".txt")
            || text.contains(".cmd")
            || text.contains("DracieVajko/")
            || text.ends_with("SystemRoot")
            || text.chars().all(|c| c.is_ascii_uppercase() || c == '_') && text.contains('_')
    }

    /// Every string of the program part of a source file with the code before it.
    fn literals(source: &str) -> Vec<(usize, String, String)> {
        let program = source.split("#[cfg(test)]\nmod tests").next().unwrap_or("");
        let (mut found, mut last) = (Vec::new(), "");
        for (number, line) in program.lines().enumerate() {
            if line.trim_start().starts_with("//") {
                continue;
            }
            let bytes: Vec<char> = line.chars().collect();
            let mut i = 0;
            while i < bytes.len() {
                if bytes[i] == '/' && bytes.get(i + 1) == Some(&'/') {
                    break;
                }
                if bytes[i] == '\'' && bytes.get(i + 2) == Some(&'\'') {
                    i += 3;
                    continue;
                }
                if bytes[i] != '"' {
                    i += 1;
                    continue;
                }
                let start = i;
                i += 1;
                while i < bytes.len() && bytes[i] != '"' {
                    i += if bytes[i] == '\\' { 2 } else { 1 };
                }
                let mut before: String = bytes[..start].iter().collect();
                if before.trim().is_empty() {
                    before = last.trim_end().to_string(); // the call began on the line above
                }
                let text: String = bytes[start + 1..i.min(bytes.len())].iter().collect();
                let text = text.replace("\\n", "\n");
                found.push((number + 1, before, text));
                i += 1;
            }
            last = line;
        }
        found
    }

    const SOURCES: &[(&str, &str)] = &[
        ("native.rs", include_str!("native.rs")),
        ("native/search.rs", include_str!("native/search.rs")),
        ("native/results.rs", include_str!("native/results.rs")),
        ("native/ratings.rs", include_str!("native/ratings.rs")),
        ("native/cleanup.rs", include_str!("native/cleanup.rs")),
        ("native/look.rs", include_str!("native/look.rs")),
("native/connections.rs", include_str!("native/connections.rs")),
        ("engine.rs", include_str!("engine.rs")),
        ("update.rs", include_str!("update.rs")),
    ];

    #[test]
    fn every_visible_text_is_translated() {
        let mut problems = Vec::new();
        for (file, source) in SOURCES {
            for (line, before, text) in literals(&source.replace("\r\n", "\n")) {
                let wrapped = ["tr(", "trf!("].iter().any(|call| before.ends_with(call));
                if wrapped {
                    match dictionary().get(&text) {
                        None if !SAME.contains(&text.as_str()) => problems.push(format!("{file}:{line} has no Slovak: {text}")),
                        _ => {}
                    }
                } else if is_visible(&text) || is_shown_here(&before, &text) {
                    problems.push(format!("{file}:{line} is not wrapped in tr or trf!: {text}"));
                }
            }
        }
        assert!(problems.is_empty(), "{}", problems.join("\n"));
    }

    #[test]
    fn translations_use_only_values_that_exist() {
        for (english, slovak) in dictionary() {
            let count = english.matches("{}").count();
            assert!(!slovak.trim().is_empty(), "empty Slovak: {english}");
            assert!(slovak.matches("{}").count() <= count, "too many values: {english}");
            for part in slovak.split('{').skip(1) {
                if let Ok(index) = part.split('}').next().unwrap_or("").parse::<usize>() {
                    assert!(index < count, "value {index} does not exist: {english}");
                }
            }
        }
    }

    #[test]
    fn values_are_put_in_order_or_by_number() {
        let args = ["a".to_string(), "b".to_string()];
        assert_eq!(fill("{} of {}", &args), "a of b");
        assert_eq!(fill("{1} z {0}", &args), "b z a");
        assert_eq!(fill("no value {", &args), "no value {");
    }
}
