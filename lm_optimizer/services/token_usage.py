"""Where the tokens and the time of a run went: reading, thinking, answering.

Servers report the tokens they read and the tokens they wrote. Only some say
how many of the written ones were thinking; for the others the share is worked
out from the stream or from the length of the text and marked as estimated.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

_COUNTS = ("input", "thinking", "output")
_TIMES = ("input_s", "thinking_s", "output_s")


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value >= 0 else None


def split_usage(
    stats: Mapping[str, Any], thinking_chars: int, output_chars: int, seconds: float | None
) -> dict[str, Any] | None:
    """Tokens and seconds of one model call; None when nothing was measured.

    Every call reads and writes something, so a server that says 0 did not count.
    """
    read = _number(stats.get("input_tokens")) or None
    counted = _number(stats.get("total_output_tokens")) or None
    first = _number(stats.get("time_to_first_token_seconds"))
    if read is None and counted is None and (first is None or seconds is None):
        return None
    written = counted or 0.0
    chars = thinking_chars + output_chars
    by_length = thinking_chars / chars if chars else 0.0
    thinking = _number(stats.get("reasoning_output_tokens"))
    estimated = False
    if thinking is None:
        share = _number(stats.get("thinking_share"))
        thinking = written * (by_length if share is None else min(share, 1.0))
        estimated = thinking_chars > 0
    thinking = min(thinking, written)
    usage: dict[str, Any] = {
        "input": None if read is None else round(read),
        "thinking": None if counted is None else round(thinking),
        "output": None if counted is None else round(written) - round(thinking),
        "input_s": None, "thinking_s": None, "output_s": None,
        "estimated": estimated and counted is not None,
    }  # fmt: skip
    if first is not None and seconds is not None:
        writing = max(seconds - first, 0.0)
        measured = _number(stats.get("thinking_seconds"))
        if measured is None:
            measured = writing * (thinking / written if written else by_length)
        measured = min(measured, writing)
        usage.update(
            input_s=round(first, 2),
            thinking_s=round(measured, 2),
            output_s=round(writing - measured, 2),
        )
    return usage


def add_usage(total: dict[str, Any] | None, part: dict[str, Any] | None) -> dict[str, Any] | None:
    """Sum two calls. A part that was not reported stays unknown, never zero."""
    if total is None or part is None:
        return total or part
    joined: dict[str, Any] = {"estimated": bool(total["estimated"] or part["estimated"])}
    for key in (*_COUNTS, *_TIMES):
        known = [value for value in (total.get(key), part.get(key)) if value is not None]
        joined[key] = round(sum(known), 2) if known else None
    return joined


def usage_of_row(row: Mapping[str, Any], output_chars: int = 0) -> dict[str, Any] | None:
    """The stored split, or an estimate for a run from before it was stored."""
    stored = row.get("usage")
    if isinstance(stored, dict):
        if not stored.get("thinking") and not stored.get("output"):
            stored = stored | {"thinking": None, "output": None}
        return stored | {"input": stored.get("input") or None}
    return split_usage(
        {
            "input_tokens": row.get("prompt_tokens"),
            "total_output_tokens": row.get("completion_tokens"),
            "time_to_first_token_seconds": row.get("ttft_s"),
        },
        int(row.get("thinking_chars") or 0),
        output_chars,
        _number(row.get("generate_s")),
    )
