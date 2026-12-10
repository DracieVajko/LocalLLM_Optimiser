"""The evidence-based scoring engine: weights, hard gates, facts, reliability."""

import pytest

from lm_optimizer.benchmarks.scoring import (
    PROFILES,
    ExecutionStatus,
    Fact,
    FactScorer,
    HardGate,
    HardGateEngine,
    MetricResult,
    ScoringEngine,
    pass_at_k,
    pass_power_k,
    reliability_report,
)


def _metrics(**pairs):
    return {
        name: MetricResult(name=name, score=score, weight=weight)
        for name, (score, weight) in pairs.items()
    }


def test_weighted_score_matches_the_worked_example():
    metrics = _metrics(
        functionality=(95, 0.40),
        quality=(85, 0.30),
        correctness=(90, 0.20),
        efficiency=(70, 0.10),
    )
    assert ScoringEngine.calculate(metrics) == 88.5


def test_weights_must_sum_to_one():
    metrics = _metrics(functionality=(90, 0.5), quality=(80, 0.4))
    with pytest.raises(ValueError, match="sum to 1.0"):
        ScoringEngine.calculate(metrics)


def test_invalid_scores_and_weights_are_rejected():
    with pytest.raises(ValueError, match="Invalid score"):
        ScoringEngine.calculate(_metrics(a=(120, 1.0)))
    with pytest.raises(ValueError, match="Invalid weight"):
        ScoringEngine.calculate(_metrics(a=(50, -1.0), b=(50, 2.0)))
    with pytest.raises(ValueError, match="No metrics"):
        ScoringEngine.calculate({})


def test_hard_gate_caps_the_score():
    gates = [
        HardGate(name="Application starts", passed=True, max_score_if_failed=20),
        HardGate(name="Required output exists", passed=False, max_score_if_failed=30),
    ]
    assert HardGateEngine.apply(score=88.5, gates=gates) == 30.0
    applied = HardGateEngine.applied(88.5, gates)
    assert [item["name"] for item in applied] == ["Required output exists"]


def test_hard_gate_never_raises_a_score():
    gates = [HardGate(name="x", passed=False, max_score_if_failed=90)]
    assert HardGateEngine.apply(score=40.0, gates=gates) == 40.0


def test_fact_coverage_is_importance_weighted():
    facts = [
        Fact("F1", "Deployment postponed", 2.0),
        Fact("F2", "API issue affects production", 3.0),
        Fact("F3", "Budget approved", 1.0),
        Fact("F4", "Client needs update", 2.0),
    ]
    assert FactScorer.coverage(facts, {"F1", "F2", "F4"}) == 87.5
    assert FactScorer.coverage([], set()) == 100.0


def test_fact_precision_penalises_invented_claims():
    assert FactScorer.precision({"F1", "F2"}, {"F1", "F2", "F9"}) == pytest.approx(66.67, abs=0.01)


def test_reliability_reports_spread_not_only_the_mean():
    report = reliability_report([95, 40, 90])
    assert report["average"] == 75.0
    assert report["median"] == 90
    assert report["standard_deviation"] > 20
    assert report["stability_score"] < 80


def test_pass_at_k_and_pass_power_k():
    # 3 runs, 2 successes.
    assert pass_at_k(3, 2, 2) == 1.0
    assert pass_power_k(3, 2, 2) == pytest.approx(1 / 3, abs=1e-6)
    assert pass_at_k(5, 0, 1) == 0.0
    assert pass_power_k(5, 5, 3) == 1.0
    with pytest.raises(ValueError):
        pass_at_k(3, 2, 4)


def test_every_profile_is_a_valid_weight_set():
    for name, profile in PROFILES.items():
        assert abs(sum(profile.values()) - 1.0) < 1e-9, name
        assert all(weight >= 0 for weight in profile.values()), name


def test_weighted_ratio_is_the_exact_legacy_attempt_score():
    from lm_optimizer.benchmarks.scoring import weighted_ratio

    assert weighted_ratio([(1.0, True), (3.0, False)]) == 0.25
    assert weighted_ratio([(2.0, True)]) == 1.0
    assert weighted_ratio([]) == 0.0


def test_status_states_distinguish_environment_from_model():
    assert ExecutionStatus.ENVIRONMENT_FAILED.value == "environment_failed"
    assert ExecutionStatus.UNSUPPORTED.value == "unsupported"
    assert ExecutionStatus.TIMEOUT.value == "timeout"
    assert ExecutionStatus.PASSED.value == "passed"


def test_summarize_epochs_reports_spread_and_ci_only_with_enough_runs():
    from lm_optimizer.benchmarks.scoring import summarize_epochs

    two = summarize_epochs([90, 40])
    assert two["n"] == 2
    assert two["ci95"] is None  # two points: no honest 95 % interval

    three = summarize_epochs([95, 40, 90])
    assert three["score"] == 90  # median
    assert three["ci95"] is not None
    assert three["ci95"][0] <= three["score"] <= three["ci95"][1]


def test_reduce_scores_pass_power_k_is_strict():
    from lm_optimizer.benchmarks.scoring import reduce_scores

    assert reduce_scores([1.0, 1.0], "pass^2") == 1.0
    assert reduce_scores([1.0, 0.5], "pass^2") == 0.0
    assert reduce_scores([], "median") is None
    assert reduce_scores([3, 1, 2], "median") == 2


def test_paired_diff_is_significant_when_every_pair_agrees():
    from lm_optimizer.benchmarks.scoring import paired_diff

    better = paired_diff([1.0, 0.5, 0.2], [0.8, 0.4, 0.0])
    assert better["significant"] is True
    assert better["mean_diff"] == round(0.5 / 3, 4)

    coin_flip = paired_diff([1.0, 0.0, 1.0, 0.0], [0.0, 1.0, 0.0, 1.0])
    assert coin_flip["significant"] is False


def test_item_stats_flags_saturated_dead_and_good_items():
    from lm_optimizer.benchmarks.scoring import item_stats, keep_items

    matrix = {
        "weak": {"easy": 1.0, "hard": 0.0, "mid": 0.2},
        "mid": {"easy": 1.0, "hard": 0.0, "mid": 0.6},
        "strong": {"easy": 1.0, "hard": 0.0, "mid": 1.0},
    }
    stats = item_stats(matrix)
    assert stats["easy"]["status"] == "saturated"
    assert stats["hard"]["status"] == "dead"
    assert stats["mid"]["status"] == "good"
    kept = keep_items(matrix)
    assert "mid" in kept
    assert "easy" not in kept and "hard" not in kept


def test_rank_stability_is_one_when_dropping_items_never_reorders():
    from lm_optimizer.benchmarks.scoring import rank_stability

    matrix = {
        "a": {"x": 1.0, "y": 1.0, "z": 0.9},
        "b": {"x": 0.5, "y": 0.6, "z": 0.4},
        "c": {"x": 0.0, "y": 0.1, "z": 0.0},
    }
    assert rank_stability(matrix, trials=50) == 1.0
