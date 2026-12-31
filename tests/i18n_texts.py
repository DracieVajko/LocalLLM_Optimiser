"""Collect every visible text of the web page, so a test can check its translation.

The page builds its HTML in JavaScript template literals. ``texts`` reads the
script the way a browser would see the result: ``${...}`` becomes ``{}`` and the
HTML around the text is removed. Plain strings that look like something a person
reads (a capital letter first, or several words) are collected as well.
"""

from __future__ import annotations

import html
import re

ATTRIBUTES = r"(?:title|placeholder|aria-label|alt|data-tip|data-tooltip)"


def _string_end(source: str, start: int) -> int:
    quote, i = source[start], start + 1
    while i < len(source) and source[i] != quote:
        i += 2 if source[i] == "\\" else 1
    return i


def _template(source: str, start: int, found: list[tuple[str, str]]) -> int:
    """Read the template literal at ``start``; return the index after it."""
    text, i = [], start + 1
    while source[i] != "`":
        if source[i] == "\\":
            text.append(source[i + 1])
            i += 2
        elif source.startswith("${", i):
            # An icon is an element of its own, not a part of the text.
            text.append("<i>" if source.startswith("${icon(", i) else "{}")
            i = _code(source, i + 2, found, inside=True)
        else:
            text.append(source[i])
            i += 1
    found.append(("template", "".join(text)))
    return i + 1


def _code(source: str, i: int, found: list[tuple[str, str]], *, inside: bool = False) -> int:
    depth, last = 0, ""
    while i < len(source):
        char = source[i]
        if source.startswith("//", i):
            i = source.find("\n", i)
            if i < 0:
                return len(source)
            continue
        if source.startswith("/*", i):
            i = source.index("*/", i) + 2
            continue
        if char in "'\"":
            end = _string_end(source, i)
            found.append(("string", source[i + 1 : end].replace("\\'", "'")))
            i, last = end + 1, char
            continue
        if char == "`":
            i, last = _template(source, i, found), char
            continue
        if char == "/" and last in "(,=:[!&|?{};":
            # A regular expression literal.
            i += 1
            in_class = False
            while source[i] != "/" or in_class:
                if source[i] == "\\":
                    i += 1
                elif source[i] == "[":
                    in_class = True
                elif source[i] == "]":
                    in_class = False
                i += 1
            i, last = i + 1, "/"
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            if inside and depth == 0:
                return i + 1
            depth -= 1
        if not char.isspace():
            last = char
        i += 1
    return i


def _tidy(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _readable(text: str) -> bool:
    return bool(re.search(r"[A-Za-z]{2}", text.replace("{}", "")))


def markup_texts(markup: str) -> set[str]:
    """Texts and spoken attributes of a piece of HTML; code samples are left out."""
    markup = re.sub(r"<!--.*?-->", "", markup, flags=re.DOTALL)
    markup = re.sub(r"<(script|style|code|pre)\b.*?</\1>", "<x>", markup, flags=re.DOTALL)
    found = {_tidy(m) for m in re.findall(rf'\b{ATTRIBUTES}="([^"]*)"', markup)}
    found |= {_tidy(part) for part in re.split(r"<[^<>]*>", markup)}
    return {text for text in found if _readable(text)}


def texts(page: str) -> set[str]:
    """Every text of the page a person can read (and a few that only look so)."""
    scripts = re.findall(r"<script>(.*?)</script>", page, flags=re.DOTALL)
    result = markup_texts(page)
    pieces: list[tuple[str, str]] = []
    for script in scripts:
        _code(script, 0, pieces)
    for kind, piece in pieces:
        if "<" in piece and ">" in piece:
            result |= markup_texts(piece)
        elif _readable(piece) and (
            kind == "template" or re.match(r"[A-Z]", piece) or " " in piece.strip()
        ):
            result.add(_tidy(piece))
    return result
