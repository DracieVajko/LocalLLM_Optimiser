"""Export every prompt this project uses into one editable folder.

The values are read from the live objects (not copied by hand), so the
export cannot drift from what the code sends:

    tasks/       one file per sandbox task and prompt variant
    quality/     the fixed quality-suite prompts
    vision/      the vision task prompts from the manifest
    compare/     the committed copy-paste prompt bundle
    constants/   standalone prompt constants (MCP / Sculta protocol, probes)
    builders/    the source of every function that assembles a prompt
    README.md    what each file is and where it is used

Run:  python tools/export_all_prompts.py [--out DIR]
Then zip the folder if you want to hand it over.
"""

from __future__ import annotations

import argparse
import inspect
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

HEADER = "source: {source}\n\n"


def _write(path: Path, text: str, source: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(HEADER.format(source=source) + text, encoding="utf-8")


def export_tasks(out: Path, index: list[tuple[str, str]]) -> None:
    from lm_optimizer.services.sandbox_lab import SANDBOX_TASKS

    for task_id, task in sorted(SANDBOX_TASKS.items()):
        _write(
            out / "tasks" / f"{task_id}.prompt.txt",
            task.prompt,
            f"lm_optimizer/services/sandbox_lab.py SANDBOX_TASKS[{task_id!r}].prompt",
        )
        index.append((f"tasks/{task_id}.prompt.txt", f"{task_id} - default prompt"))
        if task.mcp_prompt:
            _write(
                out / "tasks" / f"{task_id}.mcp_prompt.txt",
                task.mcp_prompt,
                f"SANDBOX_TASKS[{task_id!r}].mcp_prompt (body of the MCP variant)",
            )
            index.append((f"tasks/{task_id}.mcp_prompt.txt", f"{task_id} - MCP task body"))
        if task.sculta_prompt:
            _write(
                out / "tasks" / f"{task_id}.sculta_prompt.txt",
                task.sculta_prompt,
                f"SANDBOX_TASKS[{task_id!r}].sculta_prompt (body of the Sculta variant)",
            )
            index.append(
                (f"tasks/{task_id}.sculta_prompt.txt", f"{task_id} - Sculta task body")
            )


def export_quality(out: Path, index: list[tuple[str, str]]) -> None:
    from lm_optimizer.benchmark.suite import BENCHMARK_SUITE

    for item in BENCHMARK_SUITE:
        name = getattr(item, "id", None) or getattr(item, "name", "prompt")
        _write(
            out / "quality" / f"{name}.txt",
            item.prompt,
            f"lm_optimizer/benchmark/suite.py BENCHMARK_SUITE[{name!r}].prompt",
        )
        index.append((f"quality/{name}.txt", f"quality suite - {name}"))


def export_vision(out: Path, index: list[tuple[str, str]]) -> None:
    from lm_optimizer.services.sandbox_lab import SANDBOX_TASKS

    for task_id, task in sorted(SANDBOX_TASKS.items()):
        if task.kind.value != "vision":
            continue
        _write(
            out / "vision" / f"{task_id}.txt",
            task.prompt,
            f"benchmarks/vision/manifest.json -> SANDBOX_TASKS[{task_id!r}].prompt",
        )
        index.append((f"vision/{task_id}.txt", f"{task_id} - vision prompt"))


def export_compare(out: Path, index: list[tuple[str, str]]) -> None:
    source = ROOT / "benchmarks" / "compare" / "prompts"
    if not source.is_dir():
        return
    target = out / "compare"
    target.mkdir(parents=True, exist_ok=True)
    for path in sorted(source.glob("*.txt")):
        shutil.copy2(path, target / path.name)
        index.append(
            (f"compare/{path.name}", "copy-paste bundle (benchmarks/compare/prompts)")
        )


def export_constants(out: Path, index: list[tuple[str, str]]) -> None:
    targets = [
        ("lm_optimizer.services.sandbox_lab", ["MCP_SYSTEM_SPEC", "SCULTA_SYSTEM_SPEC", "MINECRAFT_BASE_PROMPT", "MINECRAFT_TECHNICAL_CONTRACT", "CITY_MAP_LAYOUT"]),
        ("lm_optimizer.services.research_agent", ["SYSTEM_PROMPT"]),
        ("lm_optimizer.services.matrix", ["PROMPT"]),
        ("lm_optimizer.services.speculative", ["PROBE_PROMPT"]),
        ("lm_optimizer.services.speed_probe", ["SPEED_PROBE_PROMPT"]),
        ("lm_optimizer.services.mtp_ab", ["PROBE_PROMPT"]),
    ]
    import importlib

    for module_name, names in targets:
        module = importlib.import_module(module_name)
        short = module_name.rsplit(".", 1)[-1]
        for name in names:
            value = getattr(module, name, None)
            if not isinstance(value, str):
                continue
            _write(
                out / "constants" / f"{short}.{name}.txt",
                value,
                f"{module_name.replace('.', '/')}.py {name}",
            )
            index.append((f"constants/{short}.{name}.txt", f"{short}.{name}"))

    # Iterative-development follow-ups are a tuple, not a single string.
    from lm_optimizer.services import sandbox_lab as _lab

    continuations = getattr(_lab, "MINECRAFT_CONTINUATIONS", ())
    if continuations:
        body = "\n\n".join(
            f"# follow-up {index + 1}\n{text}" for index, text in enumerate(continuations)
        )
        _write(
            out / "constants" / "sandbox_lab.MINECRAFT_CONTINUATIONS.txt",
            body,
            "lm_optimizer/services/sandbox_lab.py MINECRAFT_CONTINUATIONS",
        )
        index.append(
            (
                "constants/sandbox_lab.MINECRAFT_CONTINUATIONS.txt",
                "natural follow-up requests for iterative development",
            )
        )


def export_builders(out: Path, index: list[tuple[str, str]]) -> None:
    targets = [
        ("lm_optimizer.services.sandbox_lab", ["build_web_prompt", "random_web_prompt", "build_minecraft_prompt", "build_minecraft_iteration_prompt"]),
        ("lm_optimizer.services.sandbox_runner", ["build_repair_feedback"]),
        ("lm_optimizer.services.sandbox_ai_compare", ["build_task_prompt", "build_overall_prompt"]),
        ("lm_optimizer.services.research_web", ["build_research_prompt"]),
        ("lm_optimizer.services.web_research", ["build_report_prompt"]),
        ("lm_optimizer.services.recall_probe", ["build_recall_prompt"]),
    ]
    import importlib

    for module_name, names in targets:
        module = importlib.import_module(module_name)
        short = module_name.rsplit(".", 1)[-1]
        for name in names:
            function = getattr(module, name, None)
            if not callable(function):
                continue
            _write(
                out / "builders" / f"{short}.{name}.py.txt",
                inspect.getsource(function),
                f"{module_name.replace('.', '/')}.py {name}()",
            )
            index.append(
                (f"builders/{short}.{name}.py.txt", f"{short}.{name}() - template source")
            )

    from lm_optimizer.services.judge_service import PromptBuilder

    _write(
        out / "builders" / "judge_service.PromptBuilder.py.txt",
        inspect.getsource(PromptBuilder),
        "lm_optimizer/services/judge_service.py PromptBuilder",
    )
    index.append(
        ("builders/judge_service.PromptBuilder.py.txt", "judge / AI-compare prompt builder")
    )


def export_all(out: Path) -> Path:
    out = out.resolve()
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    index: list[tuple[str, str]] = []
    export_tasks(out, index)
    export_quality(out, index)
    export_vision(out, index)
    export_compare(out, index)
    export_constants(out, index)
    export_builders(out, index)

    lines = [
        "# Every prompt in LocalLLM Optimiser",
        "",
        "Each file starts with a `source:` line naming the code location it was",
        "exported from. Edit the code, then re-run `python tools/export_all_prompts.py`",
        "so the export cannot drift from what the models receive.",
        "",
        "| File | What it is |",
        "|---|---|",
    ]
    lines += [f"| `{name}` | {desc} |" for name, desc in sorted(index)]
    (out / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        default=str(Path.home() / "Downloads" / "llm_optimiser_prompts"),
        help="Folder to write (default: ~/Downloads/llm_optimiser_prompts)",
    )
    args = parser.parse_args()
    out = export_all(Path(args.out))
    count = len([p for p in out.rglob("*") if p.is_file()])
    print(f"{count} prompt files -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
