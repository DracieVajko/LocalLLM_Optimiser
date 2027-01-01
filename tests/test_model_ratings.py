"""Ratings, comparison, token split, opening of result files and the uv updater."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lm_optimizer.services import components, model_ratings, open_result, run_detail, token_usage


def row(model: str, task: str, score: float, **more) -> dict:
    return {"model": model, "task": task, "status": "measured", "final_score": score, "scoring_version": 11,
            "final_success": score == 1, "generate_s": 10.0, "run_id": f"{model}-{task}", "ts": "2026-12-01"} | more  # fmt: skip


def test_results_of_different_rules_are_never_averaged() -> None:
    rows = [row("a", "email_write", 1.0), row("a", "email_write", 0.0, scoring_version=9)]
    cell = model_ratings.ratings(rows=rows)["cells"][0]
    assert (cell["score"], cell["runs"], cell["version"]) == (100.0, 1, 11)


def test_every_test_weighs_the_same_and_unmeasured_runs_do_not_count() -> None:
    rows = [row("a", "email_write", 1.0)] * 3 + [row("a", "cad_text_plate", 0.0), row("a", "blender_city", 0.0, status="not_measured")]
    found = model_ratings.ratings(rows=rows)["models"][0]
    assert (found["score"], found["tests"], found["runs"]) == (50.0, 2, 4)
    assert [item["area"] for item in found["strong"]] == ["writing"]
    assert [item["area"] for item in found["weak"]] == ["cad"]
    assert "vision" in found["untested"]


def test_filters_by_model_test_and_area() -> None:
    rows = [row("a", "email_write", 1.0), row("b", "email_write", 0.5), row("b", "cad_text_plate", 0.5)]
    assert [m["model"] for m in model_ratings.ratings(models=["b"], rows=rows)["models"]] == ["b"]
    assert {c["task"] for c in model_ratings.ratings(area="cad", rows=rows)["cells"]} == {"cad_text_plate"}
    assert len(model_ratings.ratings(tasks=["email_write"], rows=rows)["all_tasks"]) == 2


def test_a_comparison_uses_only_common_tests() -> None:
    rows = [row("a", "email_write", 1.0), row("b", "email_write", 0.5), row("c", "email_write", 0.2), row("a", "cad_text_plate", 0.0)]
    found = model_ratings.compare(["a", "b", "c", "a"], rows=rows)
    assert [test["task"] for test in found["tests"]] == ["email_write"]
    assert found["missing"]["b"] == ["cad_text_plate"]
    assert (found["verdict"]["keep"], found["verdict"]["reason"]) == ("a", "score")
    assert {"few_tests", "better", "area"} <= {fact["kind"] for fact in found["verdict"]["facts"]}
    assert model_ratings.compare(["a"], rows=rows)["verdict"] is None


def test_a_comparison_prefers_runs_scored_by_the_same_rules() -> None:
    rows = [row("a", "email_write", 0.0), row("a", "email_write", 1.0, scoring_version=10), row("b", "email_write", 1.0, scoring_version=10)]
    test = model_ratings.compare(["a", "b"], rows=rows)["tests"][0]
    assert test["same_rules"] and [cell["score"] for cell in test["results"]] == [100.0, 100.0]
    rows = [row("a", "email_write", 1.0), row("b", "email_write", 1.0, scoring_version=10)]
    assert not model_ratings.compare(["a", "b"], rows=rows)["tests"][0]["same_rules"]


def test_equal_scores_are_decided_by_time_or_not_at_all() -> None:
    rows = [row("a", "email_write", 1.0, generate_s=40.0), row("b", "email_write", 0.98)]
    assert model_ratings.compare(["a", "b"], rows=rows)["verdict"]["keep"] == "b"
    rows[1]["generate_s"] = 39.0
    assert model_ratings.compare(["a", "b"], rows=rows)["verdict"]["keep"] == ""


def test_tokens_are_split_and_an_estimate_says_so() -> None:
    stats = {"input_tokens": 100, "total_output_tokens": 50, "time_to_first_token_seconds": 1.0}
    known = token_usage.split_usage(stats | {"reasoning_output_tokens": 30, "thinking_seconds": 4.0}, 1, 1, 9.0)
    assert known == {"input": 100, "thinking": 30, "output": 20, "input_s": 1.0, "thinking_s": 4.0, "output_s": 4.0, "estimated": False}  # fmt: skip
    guessed = token_usage.split_usage(stats, 300, 100, 9.0)
    assert (guessed["thinking"], guessed["output"], guessed["estimated"]) == (38, 12, True)
    assert token_usage.split_usage({}, 5, 5, 1.0) is None
    silent = token_usage.split_usage({"input_tokens": 0, "total_output_tokens": 0, "time_to_first_token_seconds": 1.0}, 0, 9, 9.0)  # fmt: skip
    assert (silent["input"], silent["output"], silent["output_s"]) == (None, None, 8.0)
    both = token_usage.add_usage(known, guessed)
    assert (both["input"], both["thinking"], both["estimated"]) == (200, 68, True)
    assert token_usage.add_usage(None, known) is known


def test_reasons_are_sentences_with_their_values() -> None:
    mesh = "tris=984 components=82 watertight=True size=168.46x40; x=168.46 expected 160; components=82 expected 1 | quality 67/100 (one solid)"
    assert run_detail.explain(mesh) == [
        {"text": "The length is {} mm instead of {} mm.", "args": ["168.46", "160"]},
        {"text": "The part is made of {} loose pieces instead of {}.", "args": ["82", "1"]},
    ]
    old = {"error": "a (miss); b (exit (1) x); c (cut he", "failing_checks": ["a", "b", "c"]}
    assert run_detail._reasons(old, "") == {"a": "miss", "b": "exit (1) x", "c": "cut he"}


def test_every_reason_is_translated() -> None:
    folder = Path(run_detail.__file__).parents[1] / "ui" / "static" / "i18n"
    texts = [*run_detail.PLAIN_REASONS.values(), *(text for _, text in run_detail.REASON_PATTERNS)]
    for path in folder.glob("*.json"):
        words = json.loads(path.read_text(encoding="utf-8"))
        assert not [text for text in texts if text not in words], path.name


@pytest.fixture
def results(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "results" / "sandbox" / "t" / "one"
    folder.mkdir(parents=True)
    for name in ("part.stl", "run.py", "index.html"):
        (folder / name).write_text("x", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("x", encoding="utf-8")
    return folder


def test_only_result_files_that_cannot_run_are_opened(results, monkeypatch) -> None:
    started = []
    monkeypatch.setattr(open_result.os, "startfile", lambda path: started.append(Path(path).name), raising=False)
    monkeypatch.setattr(open_result, "_start", lambda command: started.append(Path(command[-1]).name))
    open_result.open_file("t/one/part.stl")
    assert started == ["part.stl"]
    for name in ("t/one/run.py", "t/one/index.html"):
        with pytest.raises(open_result.OpenError):
            open_result.open_file(name)
    for place in ("../../secret.txt", "..\\..\\secret.txt", "C:/Windows/win.ini", "/etc/passwd"):
        with pytest.raises((PermissionError, FileNotFoundError)):
            open_result.open_file(place)
        with pytest.raises((PermissionError, FileNotFoundError)):
            open_result.open_folder(place)
    assert started == ["part.stl"]


def test_opening_is_refused_for_other_computers(results) -> None:
    from lm_optimizer.api.main import app

    answer = TestClient(app, client=("203.0.113.5", 1)).post("/api/sandbox/open", json={"file_path": "t/one/part.stl"})
    assert answer.status_code in (401, 403)


def uv_at(folder: Path) -> str:
    folder.mkdir(parents=True, exist_ok=True)
    program = folder / ("uv.exe" if components.sys.platform == "win32" else "uv")
    program.write_text("x", encoding="utf-8")
    return str(program)


@pytest.fixture
def uv_home(tmp_path, monkeypatch):
    for name in ("LOCALAPPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "local"))
    monkeypatch.setattr(components.Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(components, "configured_path", lambda _id: None)
    monkeypatch.setattr(components, "which", lambda name: f"/bin/{name}" if name != "uv" else None)
    return tmp_path


def test_uv_is_updated_by_what_installed_it(uv_home, monkeypatch) -> None:
    update = lambda: components.build_command(components.get_component("uv"), "update")  # noqa: E731
    loose = uv_at(uv_home / "home" / ".local" / "bin")
    monkeypatch.setenv("PATH", str(Path(loose).parent))
    assert components.find_uv() == loose and components.uv_manager(loose) == ""
    assert "self" not in (update() or [])

    scoop = uv_at(uv_home / "scoop" / "shims")
    monkeypatch.setenv("PATH", components.os.pathsep.join([str(Path(loose).parent), str(Path(scoop).parent)]))
    assert components.find_uv() == scoop
    assert update() == ["/bin/scoop", "update", "uv"]

    receipt = uv_home / "local" / "uv" / "uv-receipt.json"
    receipt.parent.mkdir(parents=True)
    receipt.write_text(json.dumps({"install_prefix": str(Path(loose).parent)}), encoding="utf-8")
    assert update() == [loose, "self", "update"]


def test_uv_from_winget_is_upgraded_by_winget(uv_home, monkeypatch) -> None:
    folder = uv_home / "local" / "Microsoft" / "WinGet" / "Packages" / "astral-sh.uv_x"
    monkeypatch.setenv("PATH", str(folder))
    path = uv_at(folder)
    monkeypatch.setattr(components.sys, "platform", "win32")
    if not path.endswith(".exe"):
        pytest.skip("names of programs differ on this system")
    assert components.build_command(components.get_component("uv"), "update")[:4] == ["/bin/winget", "upgrade", "--id", "astral-sh.uv"]
