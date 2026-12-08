"""Build a navigable index of the sandbox results, per model and per test.

The real artifacts stay where the history records them; moving them would
break the stored workdir paths. This writes ``results/INDEX.md`` with both
groupings (and a WebUI link per run) so the folder can be browsed comfortably.

    python tools/index_results.py
    python tools/index_results.py --base-url http://127.0.0.1:8082/
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from pathlib import Path

from lm_optimizer.services.sandbox_history import list_runs, run_id


def _cell(value) -> str:
    text = "-" if value is None else str(value)
    return text.replace("|", "\\|")


def _latest(rows: list[dict]) -> dict[tuple[str, str], dict]:
    """Newest run per (model, task); list_runs is newest first."""
    latest: dict[tuple[str, str], dict] = {}
    for row in rows:
        latest.setdefault((str(row.get("model")), str(row.get("task"))), row)
    return latest


def _table(header: list[str], lines: list[list[str]]) -> list[str]:
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(line) + " |" for line in lines]
    return out


def build(rows: list[dict], base_url: str) -> str:
    latest = _latest(rows)
    lines = [
        "# Results index",
        "",
        f"Generated from {len(rows)} stored runs ({len(latest)} latest model/test pairs).",
        "The artifact folders are unchanged; this file only groups them.",
        "",
    ]

    header = ["Test", "Status", "Score", "Decode", "TTFT", "Context", "Workdir", "Open"]
    by_model: dict[str, list[dict]] = defaultdict(list)
    by_test: dict[str, list[dict]] = defaultdict(list)
    for (model, task), row in latest.items():
        by_model[model].append(row)
        by_test[task].append(row)

    lines += ["## By model", ""]
    for model in sorted(by_model):
        entries = sorted(
            by_model[model],
            key=lambda r: (-(r.get("final_score") or 0), str(r.get("task"))),
        )
        lines += [f"### {model}", ""]
        lines += _table(
            header,
            [
                [
                    _cell(r.get("task")),
                    _cell(r.get("status")),
                    _cell(r.get("final_score")),
                    _cell(r.get("generation_tok_s")),
                    _cell(r.get("ttft_s")),
                    _cell(r.get("settings", {}).get("context_length") if r.get("settings") else None),
                    f"`{_cell(r.get('workdir'))}`",
                    f"[open]({base_url}?run={run_id(r)})",
                ]
                for r in entries
            ],
        )
        lines.append("")

    lines += ["## By test", ""]
    for task in sorted(by_test):
        entries = sorted(
            by_test[task],
            key=lambda r: (-(r.get("final_score") or 0), str(r.get("model"))),
        )
        lines += [f"### {task}", ""]
        lines += _table(
            ["Model", "Status", "Score", "Decode", "TTFT", "Open"],
            [
                [
                    _cell(r.get("model")),
                    _cell(r.get("status")),
                    _cell(r.get("final_score")),
                    _cell(r.get("generation_tok_s")),
                    _cell(r.get("ttft_s")),
                    f"[open]({base_url}?run={run_id(r)})",
                ]
                for r in entries
            ],
        )
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8080/",
        help="WebUI base URL used for the run links",
    )
    parser.add_argument("--out", default="results/INDEX.md")
    args = parser.parse_args()
    rows = list_runs(100000)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build(rows, args.base_url), encoding="utf-8")
    print(f"wrote {out} ({len(rows)} runs)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
