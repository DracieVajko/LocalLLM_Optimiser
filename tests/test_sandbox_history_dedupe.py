from __future__ import annotations

import json
from pathlib import Path

from lm_optimizer.services import sandbox_history as sh


def test_cli_and_bakeoff_settings_fingerprint_identically():
    cli = sh.settings_from_reasoning("off", context_length=8192, max_output_tokens=2048)
    bakeoff = sh.normalize_settings(
        temperature=0.0,
        max_output_tokens=2048,
        thinking=False,
        reasoning_effort="on",
        context_length=8192,
    )
    assert sh.fingerprint("m", "email_write", "do it", cli) == sh.fingerprint(
        "m", "email_write", "do it", bakeoff
    )


def test_fingerprint_changes_with_every_setting():
    base = sh.normalize_settings(context_length=8192)
    variants = [
        sh.normalize_settings(context_length=4096),
        sh.normalize_settings(context_length=8192, thinking=True),
        sh.normalize_settings(context_length=8192, reasoning_effort="high"),
        sh.normalize_settings(context_length=8192, kv_ram=True),
        sh.normalize_settings(context_length=8192, safe=True),
        sh.normalize_settings(context_length=8192, temperature=0.2),
    ]
    keys = {sh.fingerprint("m", "t", "p", s) for s in variants}
    assert len(keys) == len(variants)
    assert sh.fingerprint("m", "t", "p", base) not in keys
    assert sh.fingerprint("m", "t", "other", base) != sh.fingerprint("m", "t", "p", base)


def _result(score=1.0, status="measured"):
    return {
        "status": status,
        "first_pass_success": score == 1.0,
        "final_success": score == 1.0,
        "repair_count": 0,
        "final_score": score if status == "measured" else None,
        "penalized_score": score if status == "measured" else None,
        "artifacts": ["out.txt"],
        "critical_failures": [],
        "error": "",
    }


def test_measured_rerun_replaces_and_deletes_old_workdir(tmp_path, monkeypatch):
    monkeypatch.setattr(sh, "RESULTS_ROOT", tmp_path)
    history = tmp_path / "runs.jsonl"
    old = tmp_path / "sandbox" / "email_write" / "old"
    new = tmp_path / "sandbox" / "email_write" / "new"
    old.mkdir(parents=True)
    new.mkdir(parents=True)
    settings = sh.normalize_settings(context_length=8192)

    sh.record_run(
        "m", "email_write", _result(), workdir=str(old), duration_s=1,
        path=history, prompt="p", settings=settings,
    )
    sh.record_run(
        "m", "email_write", _result(0.5), workdir=str(new), duration_s=1,
        path=history, prompt="p", settings=settings,
    )

    rows = sh.list_runs(10, path=history)
    assert len(rows) == 1
    assert rows[0]["final_score"] == 0.5
    assert not old.exists()
    assert new.exists()


def test_not_measured_rerun_keeps_the_old_record(tmp_path, monkeypatch):
    monkeypatch.setattr(sh, "RESULTS_ROOT", tmp_path)
    history = tmp_path / "runs.jsonl"
    settings = sh.normalize_settings()
    sh.record_run("m", "t", _result(1.0), path=history, prompt="p", settings=settings)
    sh.record_run(
        "m", "t", _result(status="not_measured"), path=history,
        prompt="p", settings=settings,
    )
    assert [r["status"] for r in sh.list_runs(10, path=history)] == [
        "not_measured",
        "measured",
    ]


def test_different_settings_or_prompt_coexist(tmp_path, monkeypatch):
    monkeypatch.setattr(sh, "RESULTS_ROOT", tmp_path)
    history = tmp_path / "runs.jsonl"
    sh.record_run(
        "m", "t", _result(), path=history, prompt="p",
        settings=sh.normalize_settings(context_length=8192),
    )
    sh.record_run(
        "m", "t", _result(), path=history, prompt="p",
        settings=sh.normalize_settings(context_length=4096),
    )
    sh.record_run(
        "m", "t", _result(), path=history, prompt="different",
        settings=sh.normalize_settings(context_length=8192),
    )
    assert len(sh.list_runs(10, path=history)) == 3


def test_workdir_outside_results_is_never_deleted(tmp_path, monkeypatch):
    monkeypatch.setattr(sh, "RESULTS_ROOT", tmp_path / "results")
    outside = tmp_path / "precious"
    outside.mkdir()
    history = tmp_path / "runs.jsonl"
    settings = sh.normalize_settings()
    sh.record_run(
        "m", "t", _result(), workdir=str(outside), path=history,
        prompt="p", settings=settings,
    )
    sh.record_run("m", "t", _result(), workdir="", path=history, prompt="p", settings=settings)
    assert outside.exists()


def test_malformed_line_survives_rewrite(tmp_path, monkeypatch):
    monkeypatch.setattr(sh, "RESULTS_ROOT", tmp_path)
    history = tmp_path / "runs.jsonl"
    settings = sh.normalize_settings()
    sh.record_run("m", "t", _result(), path=history, prompt="p", settings=settings)
    with history.open("a", encoding="utf-8") as handle:
        handle.write("not json\n")
    sh.record_run("m", "t", _result(), path=history, prompt="p", settings=settings)
    text = history.read_text(encoding="utf-8")
    assert "not json" in text
    assert sum(1 for line in text.splitlines() if line.startswith("{")) == 1


def _row(model, task, *, key=None, status="measured", score=1.0,
         ts="2026-01-01T00:00:00", workdir=""):
    return {
        "model": model,
        "task": task,
        "run_key": key,
        "status": status,
        "final_score": score if status == "measured" else None,
        "ts": ts,
        "workdir": workdir,
    }


def test_cli_settings_include_the_effective_context():
    settings = sh.settings_from_reasoning(
        "off", context_length=8192, max_output_tokens=2048
    )
    assert settings["thinking"] is False
    assert settings["context_length"] == 8192
    assert settings["reasoning_effort"] is None
    high = sh.settings_from_reasoning(
        "high", context_length=8192, max_output_tokens=2048
    )
    assert high["thinking"] is True
    assert high["reasoning_effort"] == "high"


def test_prune_dry_run_does_not_touch_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(sh, "RESULTS_ROOT", tmp_path)
    path = tmp_path / "runs.jsonl"
    rows = [_row("m", "t", ts="1"), _row("m", "t", ts="2")]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    before = path.read_text(encoding="utf-8")
    report = sh.prune_history(path, apply=False)
    assert report["removed"] == 1
    assert path.read_text(encoding="utf-8") == before


def test_prune_apply_keeps_newest_measured_per_group(tmp_path, monkeypatch):
    monkeypatch.setattr(sh, "RESULTS_ROOT", tmp_path)
    path = tmp_path / "runs.jsonl"
    rows = [
        _row("m", "t", key="rk1:a", ts="1"),
        _row("m", "t", key="rk1:a", ts="2", status="not_measured"),
        _row("m", "t", key="rk1:a", ts="3"),
        _row("m", "t", key="rk1:b", ts="4"),
    ]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    report = sh.prune_history(path, apply=True)
    kept = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert report["removed"] == 2
    assert [(r["run_key"], r["ts"]) for r in kept] == [("rk1:a", "3"), ("rk1:b", "4")]


def test_prune_keeps_load_and_crash_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(sh, "RESULTS_ROOT", tmp_path)
    path = tmp_path / "runs.jsonl"
    rows = [
        _row("m", "(load)", ts="1"),
        _row("m", "(load)", ts="2"),
        _row("m", "(crash)", ts="3"),
    ]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    assert sh.prune_history(path, apply=True)["removed"] == 0


def test_prune_drops_legacy_rows_once_a_keyed_row_exists(tmp_path, monkeypatch):
    monkeypatch.setattr(sh, "RESULTS_ROOT", tmp_path)
    path = tmp_path / "runs.jsonl"
    rows = [_row("m", "t", ts="1"), _row("m", "t", key="rk1:a", ts="2")]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    sh.prune_history(path, apply=True)
    kept = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [r["run_key"] for r in kept] == ["rk1:a"]


def test_delete_refuses_the_results_root_itself(tmp_path, monkeypatch):
    root = tmp_path / "sandbox"
    (root / "email_write" / "run1").mkdir(parents=True)
    monkeypatch.setattr(sh, "RESULTS_ROOT", tmp_path)
    assert sh.delete_workdir(str(root)) is False
    assert (root / "email_write" / "run1").exists()


def test_delete_refuses_a_parent_of_the_results_root(tmp_path, monkeypatch):
    monkeypatch.setattr(sh, "RESULTS_ROOT", tmp_path)
    assert sh.delete_workdir(str(tmp_path)) is False


def test_rewrite_retries_while_the_file_is_locked(tmp_path, monkeypatch):
    path = tmp_path / "runs.jsonl"
    path.write_text('{"a": 1}\n', encoding="utf-8")
    real_replace = sh.os.replace
    calls = {"n": 0}

    def flaky_replace(src, dst):
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError("locked")
        return real_replace(src, dst)

    monkeypatch.setattr(sh.os, "replace", flaky_replace)
    monkeypatch.setattr(sh.time, "sleep", lambda _s: None, raising=False)
    sh._write_entries(path, ['{"a": 2}'])
    assert path.read_text(encoding="utf-8") == '{"a": 2}\n'
    assert calls["n"] == 3


def test_blank_lines_survive_a_rewrite(tmp_path, monkeypatch):
    monkeypatch.setattr(sh, "RESULTS_ROOT", tmp_path)
    path = tmp_path / "runs.jsonl"
    settings = sh.normalize_settings()
    sh.record_run("m", "t", _result(), path=path, prompt="p", settings=settings)
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    sh.record_run("m", "t", _result(), path=path, prompt="p", settings=settings)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines.count("") == 1
    assert sum(1 for line in lines if line.startswith("{")) == 1


def test_prune_report_lists_the_directories_it_would_delete(tmp_path, monkeypatch):
    monkeypatch.setattr(sh, "RESULTS_ROOT", tmp_path)
    old = tmp_path / "sandbox" / "t" / "old"
    old.mkdir(parents=True)
    path = tmp_path / "runs.jsonl"
    rows = [_row("m", "t", ts="1", workdir=str(old)), _row("m", "t", ts="2")]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    report = sh.prune_history(path, apply=False)
    assert str(old) in report["directories"]
    assert old.exists()


def test_a_model_literally_named_special_is_pruned(tmp_path, monkeypatch):
    monkeypatch.setattr(sh, "RESULTS_ROOT", tmp_path)
    path = tmp_path / "runs.jsonl"
    rows = [_row("special", "t", ts="1"), _row("special", "t", ts="2")]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    assert sh.prune_history(path, apply=True)["removed"] == 1


def test_on_write_dedupe_never_collapses_other_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(sh, "RESULTS_ROOT", tmp_path)
    path = tmp_path / "runs.jsonl"
    rows = [
        _row("m", "t", ts="1"),                      # legacy, measured
        _row("m", "t", key="rk1:a", ts="2", status="not_measured"),
        _row("m", "t", key="rk1:a", ts="3"),
        _row("m", "t", key="rk1:a", ts="4"),
    ]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    removed = sh.dedupe_written_rows(path, rows[-1:])
    kept = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    # The legacy row survives (no key to match); the unmeasured and the older
    # measured row of the same key go, because a measured rerun supersedes them.
    assert removed == 2
    assert [r["ts"] for r in kept] == ["1", "4"]


def test_run_id_is_stable_across_reads(tmp_path, monkeypatch):
    path = tmp_path / "runs.jsonl"
    settings = sh.normalize_settings()
    sh.record_run("m", "t", _result(), path=path, prompt="p", settings=settings)
    first = sh.list_runs(10, path=path)[0]["run_id"]
    sh.record_run("other", "t", _result(), path=path, prompt="p", settings=settings)
    again = [r for r in sh.list_runs(10, path=path) if r["model"] == "m"][0]["run_id"]
    assert first == again


def test_frontier_runs_are_marked_and_never_replace_local_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(sh, "RESULTS_ROOT", tmp_path)
    path = tmp_path / "runs.jsonl"
    settings = sh.normalize_settings(context_length=8192)
    sh.record_run("m", "t", _result(1.0), path=path, prompt="p", settings=settings)
    sh.record_run(
        "m", "t", _result(0.5), path=path, prompt="p", settings=settings, origin="frontier"
    )
    rows = sh.list_runs(10, path=path)
    assert len(rows) == 2
    assert [sh.origin_of(r) for r in rows] == ["frontier", "local"]
    assert rows[0]["run_key"] != rows[1]["run_key"]


def test_origin_defaults_to_local_for_legacy_rows():
    assert sh.origin_of({"model": "m"}) == "local"
    assert sh.origin_of({"model": "m", "origin": "frontier"}) == "frontier"
    assert sh.origin_of({"model": "m", "origin": "nonsense"}) == "local"


def test_mark_origin_dry_run_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(sh, "RESULTS_ROOT", tmp_path)
    path = tmp_path / "runs.jsonl"
    rows = [_row("deepseek-v4.1-flash (agent)", "t", ts="1"), _row("local-model", "t", ts="2")]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    before = path.read_text(encoding="utf-8")
    report = sh.mark_origin(path, model_match="deepseek", origin="frontier", apply=False)
    assert report["matched"] == 1
    assert report["changed"] == 1
    assert path.read_text(encoding="utf-8") == before


def test_mark_origin_relabels_only_matching_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(sh, "RESULTS_ROOT", tmp_path)
    path = tmp_path / "runs.jsonl"
    rows = [_row("deepseek-v4.1-flash (agent)", "t", ts="1"), _row("local-model", "t", ts="2")]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    report = sh.mark_origin(path, model_match="deepseek", origin="frontier", apply=True)
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert report["changed"] == 1
    assert [sh.origin_of(r) for r in rows] == ["frontier", "local"]

def test_record_run_stores_the_prompt_text(tmp_path: Path):
    path = tmp_path / "runs.jsonl"
    sh.record_run(
        "m",
        "t",
        {"status": "measured", "final_success": True, "final_score": 1.0},
        path=path,
        prompt="hello model",
        settings={"temperature": 0.0},
    )
    row = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert row["prompt_text"] == "hello model"


def test_record_run_stores_generation_prefill_and_load_metrics(tmp_path: Path):
    history = tmp_path / "sandbox_runs.jsonl"
    sh.record_run(
        "model",
        "email_write",
        {
            "status": "measured",
            "final_success": True,
            "final_score": 1.0,
            "penalized_score": 0.9,
            "generation_tok_s": 12.5,
            "prefill_tok_s": 200.0,
            "load_s": 3.2,
            "generate_s": 4.4,
            "ttft_s": 0.6,
            "prompt_tokens": 120,
            "completion_tokens": 40,
            "thinking_chars": 17,
            "attempts": [{"attempt": 0, "score": 1.0}],
        },
        path=history,
    )
    row = json.loads(history.read_text(encoding="utf-8").splitlines()[0])
    assert row["generation_tok_s"] == 12.5
    assert row["prefill_tok_s"] == 200.0
    assert row["load_s"] == 3.2
    assert row["generate_s"] == 4.4
    assert row["ttft_s"] == 0.6
    assert row["prompt_tokens"] == 120
    assert row["completion_tokens"] == 40
    assert row["thinking_chars"] == 17
    assert row["thinking_present"] is True

def test_record_run_stores_the_execution_backend(tmp_path: Path):
    path = tmp_path / "runs.jsonl"
    sh.record_run(
        "m",
        "t",
        {"status": "measured", "final_success": True, "final_score": 1.0},
        path=path,
        execution_backend="mcp",
    )
    row = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert row["execution_backend"] == "mcp"
