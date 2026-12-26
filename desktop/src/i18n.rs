//! Slovak and English texts of the window.
//!
//! The English text in the source is the key; Slovak comes from the dictionary
//! the browser page uses too, so both say the same thing. The tests refuse a
//! visible text that is not wrapped in `tr`/`trf!` or has no Slovak.

use std::collections::HashMap;
use std::sync::OnceLock;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Lang {
    En,
    Sk,
}

impl Lang {
    pub fn code(self) -> &'static str {
        match self {
            Lang::En => "en",
            Lang::Sk => "sk",
        }
    }

    pub fn from_code(code: &str) -> Option<Self> {
        match code {
            "en" => Some(Lang::En),
            "sk" => Some(Lang::Sk),
            _ => None,
        }
    }

    /// The language of the system: Slovak for a Slovak system, else English.
    pub fn system() -> Self {
        static SYSTEM: OnceLock<Lang> = OnceLock::new();
        *SYSTEM.get_or_init(|| match sys_locale::get_locale() {
            Some(locale) if locale.to_ascii_lowercase().starts_with("sk") => Lang::Sk,
            _ => Lang::En,
        })
    }
}

#[cfg(not(test))]
mod current {
    use std::sync::atomic::{AtomicBool, Ordering};
    static SLOVAK: AtomicBool = AtomicBool::new(false);
    pub fn set(slovak: bool) {
        SLOVAK.store(slovak, Ordering::Relaxed);
    }
    pub fn slovak() -> bool {
        SLOVAK.load(Ordering::Relaxed)
    }
}

/// Tests run side by side, so each has a language of its own.
#[cfg(test)]
mod current {
    use std::cell::Cell;
    thread_local!(static SLOVAK: Cell<bool> = const { Cell::new(false) });
    pub fn set(slovak: bool) {
        SLOVAK.with(|cell| cell.set(slovak));
    }
    pub fn slovak() -> bool {
        SLOVAK.with(Cell::get)
    }
}

pub fn set(lang: Lang) {
    current::set(lang == Lang::Sk);
}

pub fn dictionary() -> &'static HashMap<String, String> {
    static WORDS: OnceLock<HashMap<String, String>> = OnceLock::new();
    WORDS.get_or_init(|| {
        serde_json::from_str(include_str!("../../lm_optimizer/ui/static/i18n/sk.json")).unwrap_or_default()
    })
}

/// A text of the window in the chosen language.
pub fn tr(text: &'static str) -> &'static str {
    if current::slovak() {
        dictionary().get(text).map_or(text, String::as_str)
    } else {
        text
    }
}

/// A word that comes from the engine (a state, a name of a test). Unknown words
/// are shown as they are; an underscore is never shown.
pub fn tr_any(text: &str) -> String {
    if current::slovak() {
        if let Some(found) = dictionary().get(text) {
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
