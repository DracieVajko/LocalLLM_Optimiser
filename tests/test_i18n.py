"""Every visible text of the Web UI has a Slovak translation.

The native window has the same test in ``desktop/src/i18n.rs``; both read the
one dictionary ``lm_optimizer/ui/static/i18n/sk.json``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from lm_optimizer.api.prism_routes import TESTS
from lm_optimizer.services.components import COMPONENTS
from lm_optimizer.services.sandbox_lab import SANDBOX_TASKS
from tests.i18n_texts import texts

UI = Path(__file__).resolve().parents[1] / "lm_optimizer" / "ui"
SLOVAK = json.loads((UI / "static" / "i18n" / "sk.json").read_text(encoding="utf-8"))
PAGE = (UI / "templates" / "workspace.html").read_text(encoding="utf-8")

# The same in both languages: names, units, file types and keys.
SAME = {
    "CPU", "GPU", "VRAM", "MTP", "mtp", "UI", "HTTP", "MIT", "HTML", "HTM", "SVG", "PNG", "JPG", "JPEG", "GIF",
    "WEBP", "TXT", "PNG / JPG", "Ctrl K", "Esc", "Escape", "LLMOptimiser", "LM Studio", "Ollama", "Unsloth",
    "Unsloth Desktop", "llama.cpp", "llama.cpp URL", "English", "Slovenčina", "Čeština", "Deutsch", "Español", "Français", "Magyar", "Polski",
    "Українська", "Python · FastAPI · SQLite",
    "DracieVajko/LocalLLM_Optimiser", "tok/s", "{} ms", "{} tok/s", "{} – {} tok/s", "· MoE (", "· NM {}",
}  # fmt: skip

# Text of the program that a person never reads as a sentence.
TECHNICAL = {
    "POST", "PUT", "Content-Type", "DOMContentLoaded", "use strict", "noopener noreferrer", "opacity 200ms",
    "fetch failed:", "Unhandled rejection:", "continue", "file", "exit_app", "stop_lms", "stop_scheduler",
    "/{}/path", "qwen3.8-9b-distill", "qwythos-9b-claude-mythos-5-1m", 'stroke-dasharray="6 4"',
    'disabled title="No scored run yet"', ".bulk-bar strong", ".search-box .field-input",
    "#test-dialog [data-action=test-preview-tab]",
}  # fmt: skip
TECHNICAL_START = re.compile(
    r"--|/api/|POST /api/|https?://|file:///|\[data-|python -m |llm-optimiser "
)


def missing(found: set[str]) -> list[str]:
    known = SLOVAK.keys() | SAME | TECHNICAL
    return sorted(text for text in found if text not in known and not TECHNICAL_START.match(text))


def test_every_text_of_the_page_is_translated() -> None:
    found = texts(PAGE)
    assert len(found) > 900, "the page was not read"
    assert missing(found) == []


def test_texts_joined_with_a_value_are_translated() -> None:
    """``'Saved to ' + folder`` is shown as one text, so its key needs the value."""
    script = PAGE[PAGE.index("<script>", PAGE.index("reference-api.js")) :]
    joined = {"{}" + part for part in re.findall(r"\+ ?'([^'<=/&-]*[A-Za-z]{3}[^'<=/-]*)'", script)}
    joined |= {
        part + "{}" for part in re.findall(r"'([^'<=/&-]*[A-Za-z]{3}[^'<=/-]*)' ?\+", script)
    }
    program = {
        "toast{}",
        "dot {}",
        " error{}",
        "HTTP {}",
        "fetch failed: {}",
        "Unhandled rejection: {}",
    }
    assert len(joined) > 20
    # The page translates the pieces between dots on their own.
    pieces = {piece for part in joined - program for piece in part.split(" · ") if piece != "{}"}
    unknown = {piece for piece in pieces if not any(piece in key for key in SLOVAK)}
    assert unknown == set()


def test_the_check_finds_a_new_text() -> None:
    page = PAGE.replace("</body>", "<p>A text nobody translated</p></body>")
    assert missing(texts(page)) == ["A text nobody translated"]


def test_a_translation_uses_only_values_that_exist() -> None:
    for english, slovak in SLOVAK.items():
        count = english.count("{}")
        assert slovak.strip(), english
        assert slovak.count("{}") <= count, english
        assert all(int(index) < count for index in re.findall(r"\{(\d+)\}", slovak)), english


def test_words_of_the_engine_are_translated() -> None:
    words = {task.title for task in SANDBOX_TASKS.values()}
    words |= {test[key] for test in TESTS for key in ("name", "note")}
    words |= {component.purpose for component in COMPONENTS}
    words |= {
        "completed",
        "failed",
        "running",
        "pending",
        "cancelled",
        "interrupted",
        "success",
        "not_measured",
    }
    assert len(words) > 20
    assert missing(words) == []


def test_every_language_is_complete() -> None:
    """A language has every text of the Slovak one and uses only existing values."""
    for path in sorted((UI / "static" / "i18n").glob("*.json")):
        texts_of = json.loads(path.read_text(encoding="utf-8"))
        assert texts_of.keys() == SLOVAK.keys(), path.name
        for english, translated in texts_of.items():
            assert translated.strip(), (path.name, english)
            values = english.count("{}")
            plain = translated.count("{}")
            numbered = [int(number) for number in re.findall(r"\{(\d+)\}", translated)]
            assert plain <= values and all(n < values for n in numbered), (path.name, english)
