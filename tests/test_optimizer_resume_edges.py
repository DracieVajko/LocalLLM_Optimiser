"""Optimizer pause/resume edge branches that used to be unverified."""

from unittest.mock import MagicMock

from lm_optimizer.services.orchestration import optimizer as opt_mod
from lm_optimizer.storage import run_checkpoint


def _bare_optimizer():
    opt = opt_mod.AdaptiveOptimizer.__new__(opt_mod.AdaptiveOptimizer)
    state = MagicMock()
    state.should_pause = False
    state.run = None
    opt.state = state
    opt._log_event = MagicMock()
    return opt, state


def test_pause_flag_path_returns_none_when_checkpoint_dir_fails(monkeypatch):
    opt, state = _bare_optimizer()
    state.run = MagicMock()
    state.run.id = "r1"

    def fail():
        raise OSError("no checkpoint dir")

    monkeypatch.setattr(run_checkpoint, "checkpoint_dir", fail)
    assert opt._pause_flag_path() is None


def test_should_pause_honours_scheduler_global_flag(monkeypatch, tmp_path):
    opt, _ = _bare_optimizer()
    monkeypatch.setattr(run_checkpoint, "checkpoint_dir", lambda: tmp_path)
    assert opt._should_pause() is False
    (tmp_path / "scheduler_pause.flag").write_text("quiet", encoding="utf-8")
    assert opt._should_pause() is True


def test_should_pause_is_safe_when_checkpoint_dir_fails(monkeypatch):
    opt, _ = _bare_optimizer()

    def fail():
        raise OSError("broken")

    monkeypatch.setattr(run_checkpoint, "checkpoint_dir", fail)
    assert opt._should_pause() is False


def test_reconcile_recovery_handles_invalid_cursor_steps(monkeypatch):
    opt, state = _bare_optimizer()
    monkeypatch.setattr(opt_mod.run_repo, "save", lambda run: "r1")
    state.checkpoint_seq = 0

    merged = opt._reconcile_recovery_state(
        {"recovery_log": [{"s": 1}], "recovery_cursor": {"step": "bad"}, "checkpoint_seq": "x"},
        {"recovery_log": [], "recovery_cursor": {"step": None}},
    )
    assert merged["recovery_log"] == [{"s": 1}]
    # Invalid steps are treated as 0, so the DB cursor wins the tie.
    assert state.recovery_cursor == {"step": None}
    assert state.checkpoint_seq == 0
    opt._log_event.assert_called_once()
