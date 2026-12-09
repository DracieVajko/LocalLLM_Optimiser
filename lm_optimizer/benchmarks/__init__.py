"""Benchmark engine: contracts, scoring and evidence for every benchmark.

This package is additive: the existing sandbox scoring
(``lm_optimizer.services.sandbox_lab.score_attempt``) keeps its semantics and
its historical results. New benchmarks and new reports can opt into the
versioned scoring engine here.
"""

from lm_optimizer.benchmarks.scoring import (
    EVALUATOR_VERSION,
    PROFILES,
    BenchmarkResult,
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

__all__ = [
    "EVALUATOR_VERSION",
    "PROFILES",
    "BenchmarkResult",
    "ExecutionStatus",
    "Fact",
    "FactScorer",
    "HardGate",
    "HardGateEngine",
    "MetricResult",
    "ScoringEngine",
    "pass_at_k",
    "pass_power_k",
    "reliability_report",
]
