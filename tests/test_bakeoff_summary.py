"""Bake-off summary: module-level task fingerprint and experimental block."""

from types import SimpleNamespace

from lm_optimizer.services import bakeoff


def test_task_version_is_stable_and_module_level():
    version = bakeoff._task_version("email_write")
    assert len(version) == 12
    assert version == bakeoff._task_version("email_write")
    assert version != bakeoff._task_version("company_website")


def test_write_summary_includes_experimental_vision_block(monkeypatch, tmp_path):
    fake_tasks = {
        "email_write": SimpleNamespace(experimental=False),
        "vision_probe": SimpleNamespace(experimental=True),
    }
    monkeypatch.setattr(bakeoff, "SANDBOX_TASKS", fake_tasks)

    def row(task, score):
        return {
            "model": "model-x",
            "task": task,
            "status": "measured",
            "final_score": score,
            "final_success": score == 1.0,
            "load_s": 2.0,
            "gen_s": 1.0,
            "total_s": 3.0,
            "tokens": 10,
            "tok_s": 10.0,
            "thinking_chars": 0,
        }

    path = bakeoff._write_summary(
        [row("email_write", 0.8), row("vision_probe", 1.0)], tmp_path
    )
    text = path.read_text(encoding="utf-8")
    assert "Experimental (vision)" in text
    assert "| model-x | 1 | 1 | 1.0 |" in text
    assert "model-x | email_write" in text
