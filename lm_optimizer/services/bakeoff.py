"""Model bake-off: load time, generation time (incl. thinking) and sandbox scores.

Runs a model x task matrix while keeping the model loaded between tasks, so
the measured load cost is paid once and reported separately from generation.
Generation time always includes the model's thinking/reasoning phase, because
it is measured around the single chat call and thinking is enabled explicitly.

Examples:
    python tools/model_bakeoff.py --models qwen9b,e4b --tasks email_write,company_website
    python tools/model_bakeoff.py --models all --tasks company_website,blender_city
    python tools/model_bakeoff.py --models bonsai --tasks email_write,company_website --vram-only
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import statistics
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from lm_optimizer.domain.models import LoadConfiguration
from lm_optimizer.paths import resource_root
from lm_optimizer.services.model_gate import ModelGate, ModelGateTimeout
from lm_optimizer.services.sandbox_history import (
    dedupe_written_rows,
    fingerprint,
    normalize_settings,
    record_run,
)
from lm_optimizer.services.model_eligibility import sees_pictures
from lm_optimizer.services.sandbox_lab import (
    SANDBOX_TASKS,
    SandboxPolicy,
    compose_prompt,
    sampling_temperature,
    with_thinking_room,
    feedback_images,
    with_retakes,
)
from lm_optimizer.services.sandbox_runner import (
    SandboxRunner,
    apply_retention,
    build_command_for,
    finish_answer,
)

CANDIDATES = {
    "qwen9b": "qwen3.8-9b-distill",
    "e4b": "nvidia-nemotron-3.5-bolt-e4b",
    "bonsai": "prism-ml/bonsai-27b",
    "swift": "swift-qwen3.8-27b",
    "twin": "qwen3.8-27b-twin-turbo-fable-cold-fusion-709-ultra-heretic-uncensored-nm-dau-neo-mtp",
    "nemotron74b": "nvidia-nemotron-3.5-bolt-74b-a9b",
    "qwen35b": "qwen/qwen3.6-35b-a3b",
    "gemma": "google/gemma-4-26b-a4b-qat",
    "gptoss": "openai-gpt-oss-20b-claude-4.5-opus-heretic-uncensored-i1",
}

DEFAULT_TASKS = "email_write,company_website,blender_city"
DEFAULT_ROOT = Path("results") / "bakeoff"


def _merge_attempt_details(gen_attempts: list[dict], scored: list[dict]) -> list[dict]:
    """Attach per-attempt scoring to the rows the generate() helper collected.

    The generation rows carry timing (gen_s/tokens/tok_s); the runner's scored
    attempts carry the verdict (attempt/passed/score/error/duration_s). The
    UI reads both from one list, so they must land in the same dicts.
    """
    merged: list[dict] = []
    for index, gen in enumerate(gen_attempts):
        row = dict(gen)
        if index < len(scored):
            row.update(
                attempt=scored[index].get("attempt", index),
                passed=scored[index].get("passed"),
                score=scored[index].get("score"),
                error=scored[index].get("error", ""),
                duration_s=scored[index].get("duration_s"),
            )
        merged.append(row)
    return merged


def _slug(model: str) -> str:
    out = model
    for ch in '/\\:@ ':
        out = out.replace(ch, "_")
    return out[:80]


def task_settings(
    *,
    thinking: bool,
    reasoning_effort: str,
    context: int,
    max_output_tokens: int,
    kv_ram: bool,
    safe: bool,
    kv_quant: str | None = None,
    threads: str | int | None = None,
    min_speed: float = 1.0,
    temperature: float | None = 0.0,
) -> dict:
    """Settings that decide whether two bakeoff runs are the same test.

    The reasoning identity is derived from the value actually sent on the
    wire: ``--thinking --reasoning-effort off`` still sends ``off``, so it is
    the same test as ``--no-thinking``.
    """
    level = (reasoning_effort or "").strip().lower()
    if not thinking:
        wire = "off"
    elif level in ("", "default"):
        wire = None
    else:
        wire = reasoning_effort
    return normalize_settings(
        temperature=temperature,
        max_output_tokens=max_output_tokens,
        thinking=wire not in (None, "off"),
        reasoning_effort=wire,
        context_length=context,
        kv_ram=kv_ram,
        safe=safe,
        kv_quant=kv_quant,
        threads=threads,
    )


def _backend_models() -> list[str]:
    """List models from the configured backend (LM Studio / Ollama)."""
    import asyncio

    from lm_optimizer.cli.main import get_client

    client = get_client()

    async def _list() -> list[str]:
        await client.connect(echo_probe=False)
        try:
            models = await client.list_models(force_refresh=True)
        finally:
            await client.close()
        return [m.id for m in models if "embed" not in m.id.lower()]

    return asyncio.run(_list())


def _resolve_models(spec: str) -> list[str]:
    raw = (spec or "all").strip()
    if raw.lower() in ("all", "*"):
        models = _backend_models()
        if not models:
            raise RuntimeError(
                "No models returned by the configured backend; pass --models explicitly"
            )
        return models
    resolved = []
    for part in (p.strip() for p in raw.split(",") if p.strip()):
        resolved.append(CANDIDATES.get(part, part))
    return resolved


def _load_config(
    model: str, context: int, kv_ram: bool = False, safe: bool = False
) -> tuple[LoadConfiguration, int]:
    from lm_optimizer.cli.sandbox_duel import _load_best_config

    try:
        cfg, _ = _load_best_config(model)
    except ValueError:
        cfg = LoadConfiguration(context_length=context)
    # A fixed context makes the comparison fair and bounds KV-cache cost.
    cfg = replace(cfg, context_length=context)
    if kv_ram:
        cfg = replace(cfg, offload_kv_cache_to_gpu=False)
    if safe:
        # Large models on a 6 GB card: one sequence, small batches, KV in RAM.
        cfg = replace(
            cfg,
            offload_kv_cache_to_gpu=False,
            eval_batch_size=128,
            physical_batch_size=128,
            parallel=1,
        )
    return cfg, context


def _task_version(tid: str) -> str:
    """Stable fingerprint of a task's prompt and checks."""

    definition = SANDBOX_TASKS[tid]
    payload = (
        definition.prompt
        + str(
            [
                (c.name, c.kind, c.value, c.weight, c.critical, c.negate)
                for c in definition.checks
            ]
        )
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:12]


async def _run_task(
    client,
    model: str,
    task_id: str,
    *,
    thinking: bool,
    load_s: float | None,
    root: Path,
    reasoning_effort: str,
    context: int,
    kv_ram: bool = False,
    safe: bool = False,
    origin: str = "local",
    kv_quant: str | None = None,
    threads: str | int | None = None,
    min_speed: float = 1.0,
) -> dict:
    definition = with_retakes(SANDBOX_TASKS[task_id])
    wire = reasoning_effort if thinking else "off"
    definition = with_thinking_room(definition, wire)

    settings = task_settings(
        thinking=thinking,
        reasoning_effort=reasoning_effort,
        context=context,
        max_output_tokens=definition.max_output_tokens,
        kv_ram=kv_ram,
        safe=safe,
        kv_quant=kv_quant,
        threads=threads,
        min_speed=min_speed,
        temperature=sampling_temperature(task_id, wire),
    )
    if definition.kind.value != "blender":
        settings["retakes"] = "improve"
    run_key = fingerprint(model, task_id, definition.prompt, settings, origin, task_version=_task_version(task_id))
    # The model must receive exactly the reasoning value the fingerprint assumes.
    reasoning_value = settings["reasoning_effort"] if settings["thinking"] else "off"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base_dir = root / _slug(model) / task_id
    workdir = base_dir / stamp
    from lm_optimizer.services.sandbox_lab import compute_sandbox_timeout
    _eff = compute_sandbox_timeout(definition, min_speed)
    policy = SandboxPolicy(
        workdir=workdir,
        network_enabled=False,
        timeout_s=_eff,
        allowed_executables=definition.allowed_executables,
    )
    metrics: dict = {"attempts": [], "gen_s": 0.0, "tokens": 0, "thinking_chars": 0}

    async def generate(feedback: str) -> str:
        first = await ask(compose_prompt(definition.prompt, feedback), feedback)
        return await finish_answer(first, ask, definition, feedback)

    async def ask(prompt: str, feedback: str = "") -> str:
        started = time.perf_counter()
        images = feedback_images(feedback)
        if getattr(definition, "image_path", ""):
            import base64
            from pathlib import Path
            img_path = Path(definition.image_path)
            if img_path.exists():
                mime = "image/png" if img_path.suffix.lower() == ".png" else "image/jpeg"
                b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
                images = [f"data:{mime};base64,{b64}"]
        response = await client.chat_completion(
            model=model,
            input_text=prompt,
            images=images,
            temperature=settings["temperature"],
            max_output_tokens=definition.max_output_tokens,
            reasoning=reasoning_value,
        )
        elapsed = time.perf_counter() - started
        if isinstance(response, dict):
            usage = response.get("usage") or {}
            choices = response.get("choices") or []
            tokens = int(usage.get("completion_tokens", 0) or 0)
            thinking_text = response.get("thinking_text") or ""
            stats = response.get("stats") or {}
            content = (
                (choices[0].get("message") or {}).get("content", "")
                if choices
                else ""
            )
        else:
            tokens = int(response.usage.completion_tokens or 0)
            thinking_text = response.thinking_text or ""
            stats = response.stats or {}
            content = response.choices[0].message.content if response.choices else ""
        thinking_chars = len(thinking_text)
        metrics["gen_s"] += elapsed
        metrics["tokens"] += tokens
        metrics["thinking_chars"] += thinking_chars
        metrics["attempts"].append(
            {
                "gen_s": round(elapsed, 1),
                "tokens": tokens,
                "tok_s": round(tokens / elapsed, 2) if elapsed else 0.0,
                "thinking_chars": thinking_chars,
                "server_tok_s": stats.get("tokens_per_second"),
                "ttft_s": stats.get("time_to_first_token_seconds"),
            }
        )
        return content

    runner = SandboxRunner(
        task=definition,
        policy=policy,
        workdir=workdir,
        command=build_command_for(definition),
        model=model,
        context_length=context,
        sees=await asyncio.to_thread(sees_pictures, model),
    )
    result = await runner.run_async(generate)
    payload = result.as_dict()
    record_run(
        model,
        task_id,
        payload,
        workdir=str(workdir),
        duration_s=metrics["gen_s"],
        prompt=definition.prompt,
        settings=settings,
        origin=origin,
    )
    apply_retention(base_dir, policy)

    gen_s = round(metrics["gen_s"], 1)
    measured = str(payload.get("status") or "measured") == "measured"
    score = payload.get("final_score")
    return {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "model": model,
        "task": task_id,
        "task_version": _task_version(task_id),
        "context": None,
        "run_key": run_key,
        "settings": settings,
        "origin": "frontier" if str(origin).lower() == "frontier" else "local",
        "load_s": round(load_s, 1) if load_s is not None else None,
        "load_measured": load_s is not None,
        "gen_s": gen_s,
        "total_s": round((load_s or 0.0) + metrics["gen_s"], 1),
        "tokens": metrics["tokens"],
        "tok_s": round(metrics["tokens"] / metrics["gen_s"], 2) if metrics["gen_s"] else 0.0,
        "thinking_chars": metrics["thinking_chars"],
        "status": "measured" if measured else "not_measured",
        "first_pass_success": payload.get("first_pass_success"),
        "final_success": payload.get("final_success"),
        "repair_count": payload.get("repair_count"),
        "final_score": score if measured else None,
        "penalized_score": payload.get("penalized_score") if measured else None,
        "error": payload.get("error") or "",
        "critical_failures": payload.get("critical_failures") or [],
        "attempts": _merge_attempt_details(
            metrics["attempts"], payload.get("attempts") or []
        ),
        "workdir": str(workdir),
    }


async def _run_model(
    model: str,
    tasks: list[str],
    *,
    thinking: bool,
    context: int,
    root: Path,
    reasoning_effort: str,
    kv_ram: bool = False,
    safe: bool = False,
    origin: str = "local",
    kv_quant: str | None = None,
    threads: str | int | None = None,
    min_speed: float = 1.0,
) -> list[dict]:
    from lm_optimizer.cli.main import get_client
    from lm_optimizer.services.lmstudio_defaults import read_load_defaults

    declared = read_load_defaults(model)
    kv_quant = kv_quant or declared.get("kv_quant")
    threads = threads if threads not in (None, "") else declared.get("threads")

    client = get_client()
    rows: list[dict] = []
    await client.connect(echo_probe=False)
    try:
        cfg, _ = _load_config(model, context, kv_ram, safe)
        gate = ModelGate(client)
        print(f"[load] {model} ctx={context}", flush=True)
        try:
            lease = await gate.acquire(model, cfg)
        except ModelGateTimeout as exc:
            print(f"[load] BLOCKED {model}: {exc}", flush=True)
            return [
                {
                    "ts": datetime.now().isoformat(timespec="seconds"),
                    "model": model,
                    "task": "(load)",
                    "thinking": thinking,
                    "context": context,
                    "load_s": 0.0,
                    "error": f"model gate: {exc}"[:300],
                }
            ]
        load_s = lease.load_s if lease.load_measured else None
        suffix = " (reused)" if lease.reused else ""
        if not lease.load_measured:
            suffix += " (load response lost; load time not measured)"
        if lease.fallback:
            suffix += f" (fallback for {model})"
        print(f"[load] ok {lease.load_s:.1f}s{suffix}", flush=True)
        try:
            for task_id in tasks:
                # Vision tasks are not applicable to models without a vision
                # projector (mmproj-*.gguf). Record an explicit row instead of
                # silently skipping, so coverage and means stay honest.
                if task_id.startswith("vision_"):
                    try:
                        from lm_optimizer.services.model_eligibility import has_vision

                        if not has_vision(lease.model):
                            row = {
                                "ts": datetime.now().isoformat(timespec="seconds"),
                                "model": lease.model,
                                "task": task_id,
                                "task_version": _task_version(task_id),
                                "thinking": thinking,
                                "context": context,
                                "status": "not_applicable",
                                "final_score": None,
                                "final_success": False,
                                "gen_s": 0.0,
                                "tok_s": 0.0,
                                "thinking_chars": 0,
                                "tokens": 0,
                                "total_s": 0.0,
                                "load_s": load_s,
                                "error": "model has no vision projector (mmproj)",
                            }
                            rows.append(row)
                            print(
                                f"[task] {task_id}: not_applicable (no vision projector)",
                                flush=True,
                            )
                            continue
                    except Exception as exc:
                        print(f"[task] eligibility check failed: {exc}", flush=True)
                print(f"[task] {lease.model} :: {task_id}", flush=True)
                row = await _run_task(
                    client,
                    lease.model,
                    task_id,
                    thinking=thinking,
                    load_s=load_s,
                    root=root,
                    reasoning_effort=reasoning_effort,
                    context=context,
                    kv_ram=kv_ram,
                    safe=safe,
                    origin=origin,
                    kv_quant=kv_quant,
                    threads=threads,
                )
                row["context"] = context
                rows.append(row)
                print(
                    f"[task] {task_id}: score={row['final_score']} "
                    f"pass={row['final_success']} gen={row['gen_s']}s "
                    f"tok/s={row['tok_s']} think_chars={row['thinking_chars']}",
                    flush=True,
                )
        finally:
            await gate.release(lease)
    finally:
        await client.close()
    return rows


def _write_summary(rows: list[dict], root: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = root / f"summary_{stamp}.md"
    by_model: dict[str, list[dict]] = {}
    for row in rows:
        by_model.setdefault(row["model"], []).append(row)
    lines = ["# Model bake-off", "", f"Generated: {stamp}", ""]
    lines.append(
        "| model | task | score | pass | load_s | gen_s | total_s | "
        "tok/s | thinking_chars |"
    )
    lines.append("|---|---|---:|---|---:|---:|---:|---:|---:|")
    for model, model_rows in by_model.items():
        for row in model_rows:
            score = row.get("final_score")
            score_text = "-" if score is None else score
            if row.get("status") == "not_measured":
                score_text = "not measured"
            if row.get("status") == "not_applicable":
                score_text = "n/a (no vision)"
            lines.append(
                f"| {model} | {row.get('task')} | {score_text} | "
                f"{row.get('final_success')} | {row.get('load_s')} | "
                f"{row.get('gen_s')} | {row.get('total_s')} | "
                f"{row.get('tok_s')} | {row.get('thinking_chars')} |"
            )
    lines.append("")
    lines.append("## Model totals (load once + all tasks)")
    lines.append("")
    lines.append("| model | load_s | gen_s | total_s | tokens | tok/s | mean_score | scored | applicable |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for model, model_rows in by_model.items():
        applicable_rows = [r for r in model_rows if r.get("status") != "not_applicable"]
        # Experimental tasks (vision_*) are reported separately and excluded
        # from the primary mean, per R4-5 Option B.
        primary_rows = [
            r for r in applicable_rows
            if not getattr(
                SANDBOX_TASKS.get(r.get("task", "")), "experimental", False
            )
        ]
        experimental_rows = [
            r for r in applicable_rows
            if getattr(
                SANDBOX_TASKS.get(r.get("task", "")), "experimental", False
            )
        ]
        loads = [r.get("load_s") for r in model_rows if r.get("load_s") is not None]
        load_s = loads[0] if loads else None
        gen_s = round(sum(r.get("gen_s") or 0.0 for r in primary_rows), 1)
        tokens = sum(r.get("tokens") or 0 for r in primary_rows)
        scores = [r["final_score"] for r in primary_rows if r.get("final_score") is not None]
        toks = round(tokens / gen_s, 2) if gen_s else 0.0
        mean = round(statistics.fmean(scores), 3) if scores else None
        total = round((load_s or 0.0) + gen_s, 1)
        lines.append(
            f"| {model} | {load_s if load_s is not None else 'n/a'} | {gen_s} | {total} | "
            f"{tokens} | {toks} | {mean if mean is not None else '-'} | "
            f"{len(scores)}/{len(primary_rows)} | {len(applicable_rows)}/{len(model_rows)} |"
        )
    lines.append("")
    lines.append("")
    # Experimental (vision) block — separate from primary mean.
    exp_models = {r.get("model") for r in rows if getattr(SANDBOX_TASKS.get(r.get("task", "")), "experimental", False)}
    if exp_models:
        lines.append("## Experimental (vision) — excluded from primary mean")
        lines.append("")
        lines.append("| model | vision tasks | passed | mean score |")
        lines.append("|---|---:|---:|---:|")
        for model in sorted(exp_models):
            exp_rows = [r for r in by_model.get(model, []) if getattr(SANDBOX_TASKS.get(r.get("task", "")), "experimental", False)]
            if not exp_rows:
                continue
            passed = sum(1 for r in exp_rows if r.get("final_success"))
            scores = [r["final_score"] for r in exp_rows if r.get("final_score") is not None]
            mean = round(statistics.fmean(scores), 3) if scores else None
            lines.append(f"| {model} | {len(exp_rows)} | {passed} | {mean if mean is not None else '-'} |")
        lines.append("")

    lines.append("## Fit (per model)")
    lines.append("")
    lines.append("| model | tok/s | vision | text score | vision score |")
    lines.append("|---|---:|---|---:|---:|")
    for model, model_rows in by_model.items():
        applicable = [r for r in model_rows if r.get("status") != "not_applicable"]
        vision_rows = [r for r in applicable if str(r.get("task", "")).startswith("vision_")]
        text_rows = [r for r in applicable if not str(r.get("task", "")).startswith("vision_")]
        vision_scores = [r["final_score"] for r in vision_rows if r.get("final_score") is not None]
        text_scores = [r["final_score"] for r in text_rows if r.get("final_score") is not None]
        vision_mean = round(statistics.fmean(vision_scores), 3) if vision_scores else None
        text_mean = round(statistics.fmean(text_scores), 3) if text_scores else None
        gen_s = round(sum(r.get("gen_s") or 0.0 for r in applicable), 1)
        tokens = sum(r.get("tokens") or 0 for r in applicable)
        toks = round(tokens / gen_s, 2) if gen_s else 0.0
        vision_flag = "yes" if any(r.get("status") != "not_applicable" and str(r.get("task", "")).startswith("vision_") for r in model_rows) else "no"
        # refine vision flag using model_eligibility
        try:
            from lm_optimizer.services.model_eligibility import has_vision

            vision_flag = "yes" if has_vision(model) else "no"
        except Exception:
            pass
        lines.append(
            f"| {model} | {toks} | {vision_flag} | "
            f"{text_mean if text_mean is not None else '-'} | "
            f"{vision_mean if vision_mean is not None else '-'} |"
        )
    lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


async def run_bakeoff(
    models: list[str],
    tasks: list[str],
    *,
    thinking: bool,
    context: int,
    out: str,
    reasoning_effort: str,
    kv_ram: bool = False,
    safe: bool = False,
    origin: str = "local",
    kv_quant: str | None = None,
    threads: str | int | None = None,
    min_speed: float = 1.0,
) -> int:
    unknown = [t for t in tasks if t not in SANDBOX_TASKS]
    if unknown:
        print(f"Unknown task(s): {', '.join(unknown)}")
        return 2
    root = Path(out)
    root.mkdir(parents=True, exist_ok=True)
    jsonl = root / "runs.jsonl"
    all_rows: list[dict] = []
    for model in models:
        try:
            rows = await _run_model(
                model,
                tasks,
                thinking=thinking,
                context=context,
                root=root,
                reasoning_effort=reasoning_effort,
                kv_ram=kv_ram,
                safe=safe,
                origin=origin,
                kv_quant=kv_quant,
                threads=threads,
                min_speed=min_speed,
            )
        except Exception as exc:  # one bad model must not stop the sweep
            print(f"[model] {model} crashed: {type(exc).__name__}: {exc}", flush=True)
            rows = [
                {
                    "ts": datetime.now().isoformat(timespec="seconds"),
                    "model": model,
                    "task": "(crash)",
                    "error": f"{type(exc).__name__}: {exc}"[:300],
                }
            ]
        for row in rows:
            with jsonl.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        # Same test (model + task + prompt + settings) keeps its newest measured
        # row. Legacy/unmeasured rows are left for the explicit `prune-runs`.
        try:
            dedupe_written_rows(jsonl, rows)
        except OSError:
            pass  # history maintenance never fails a measurement sweep
        all_rows.extend(rows)
    path = _write_summary(all_rows, root)
    print(f"\nsummary: {path}")

    # Keep the leaderboard current: every completed sweep regenerates it.
    try:
        import importlib.util

        sb_path = resource_root() / "tools" / "generate_scoreboard.py"
        if sb_path.exists():
            spec = importlib.util.spec_from_file_location("generate_scoreboard", sb_path)
            if spec and spec.loader:
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                sb_text = module.generate_scoreboard()
                (Path("results") / "SCOREBOARD_AUTO.md").write_text(
                    sb_text, encoding="utf-8"
                )
                print("scoreboard: results/SCOREBOARD_AUTO.md")
    except Exception as exc:
        print(f"scoreboard refresh skipped: {exc}")

    return 0


async def main_async(args) -> int:
    models = _resolve_models(args.models)
    tasks = [t.strip() for t in args.tasks.split(",") if t.strip()]
    return await run_bakeoff(
        models,
        tasks,
        thinking=args.thinking,
        context=args.context,
        out=args.out,
        reasoning_effort=args.reasoning_effort,
        kv_ram=args.kv_ram,
        safe=args.safe,
        origin=args.origin,
        kv_quant=args.kv_quant,
        threads=args.threads,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", default="all", help="aliases/full ids, comma separated")
    parser.add_argument("--tasks", default=DEFAULT_TASKS, help="comma separated sandbox task ids")
    parser.add_argument("--context", type=int, default=8192, help="fixed context for every model")
    parser.add_argument("--thinking", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument(
        "--kv-ram",
        action="store_true",
        help="keep the KV cache in system RAM (offload_kv_cache_to_gpu=false)",
    )
    parser.add_argument(
        "--safe",
        action="store_true",
        help="minimal memory config: parallel 1, batch 128, KV cache in RAM",
    )
    parser.add_argument(
        "--reasoning-effort",
        default="on",
        help="Reasoning level: off|on|low|medium|high|xhigh|default or any server value",
    )
    parser.add_argument("--out", default=str(DEFAULT_ROOT))
    parser.add_argument(
        "--origin",
        default="local",
        choices=("local", "frontier"),
        help="local (this hardware) or frontier (an API provider)",
    )
    parser.add_argument(
        "--kv-quant",
        default=None,
        help="Declared KV-cache quantization set in LM Studio (q4|q5|q8|f16). "
        "Not sent over REST; recorded so KV comparisons stay distinct.",
    )
    parser.add_argument(
        "--threads",
        default=None,
        help="Declared CPU threads set in LM Studio (max or a number). Recorded only.",
    )
    return asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
