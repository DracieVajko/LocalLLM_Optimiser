"""A model-gate failure is not a measured 0.0 sandbox result."""

from lm_optimizer.cli.lab import _gate_failure_result


def test_gate_failure_is_not_measured():
    result = _gate_failure_result("email_write", "model gate: no slot", 12.3)

    assert result.status == "not_measured"
    assert result.final_success is False
    assert result.final_score is None
    assert result.load_s == 12.3
    assert "no slot" in result.error
