"""Evidence-based scoring for the benchmark suite.

The design rule: a score is a weighted set of *named metrics* with evidence,
capped by explicit hard gates - never one opaque number. Environment failures
are their own states, so a dead backend can never be reported as a bad model.

This module is independent of any model, MCP server or runner:

    metrics = {"geometry": MetricResult("geometry", score=95, weight=0.25, ...),
               ...}
    raw = ScoringEngine.calculate(metrics)
    final = HardGateEngine.apply(raw, gates)

``EVALUATOR_VERSION`` is bumped whenever a formula or a profile changes: old
results keep the version they were computed with and are never silently
re-scored.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from statistics import mean, median, pstdev

#: Version of the scoring semantics in this module.
EVALUATOR_VERSION = "1.0.0"


class ExecutionStatus(str, Enum):
    """How an attempt ended. Only the first state can carry a quality score."""

    PASSED = "passed"
    TASK_FAILED = "task_failed"
    ENVIRONMENT_FAILED = "environment_failed"
    TOOL_FAILED = "tool_failed"
    TIMEOUT = "timeout"
    SCORING_FAILED = "scoring_failed"
    UNSUPPORTED = "unsupported"
    #: No usable output at all (empty completion, backend down before any call).
    NOT_MEASURED = "not_measured"


@dataclass
class MetricResult:
    """One scored criterion, with the evidence behind it."""

    name: str
    score: float
    weight: float
    evidence: list[str] = field(default_factory=list)


@dataclass
class HardGate:
    """A failure that caps the final score (it never raises it)."""

    name: str
    passed: bool
    max_score_if_failed: float


@dataclass
class BenchmarkResult:
    """Everything one benchmark run produced."""

    benchmark_id: str
    model_id: str
    status: ExecutionStatus
    metrics: dict[str, MetricResult] = field(default_factory=dict)
    artifacts: list[str] = field(default_factory=list)
    duration_seconds: float = 0.0
    tokens_used: int = 0
    tool_calls: int = 0
    errors: list[str] = field(default_factory=list)
    score: float | None = None
    evaluator_version: str = EVALUATOR_VERSION

    def as_dict(self) -> dict:
        return {
            "benchmark_id": self.benchmark_id,
            "model_id": self.model_id,
            "status": self.status.value,
            "score": self.score,
            "metrics": {
                name: {
                    "score": metric.score,
                    "weight": metric.weight,
                    "evidence": list(metric.evidence),
                }
                for name, metric in self.metrics.items()
            },
            "artifacts": list(self.artifacts),
            "duration_seconds": round(self.duration_seconds, 1),
            "tokens_used": self.tokens_used,
            "tool_calls": self.tool_calls,
            "errors": list(self.errors),
            "evaluator_version": self.evaluator_version,
        }


class ScoringEngine:
    """Weighted aggregation with strict validation."""

    @staticmethod
    def calculate(
        metrics: dict[str, MetricResult], digits: int | None = 2
    ) -> float:
        """Return the weighted score (0-100) or raise on an invalid set.

        The weights must sum to 1.0: a profile that silently sums to 0.9
        would inflate every score by 11%. ``digits=None`` keeps the raw float
        for callers that must preserve an exact legacy value.
        """
        if not metrics:
            raise ValueError("No metrics provided")
        total_weight = sum(metric.weight for metric in metrics.values())
        if not math.isfinite(total_weight) or abs(total_weight - 1.0) > 1e-6:
            raise ValueError(
                f"Metric weights must sum to 1.0 (got {total_weight:.6f})"
            )
        weighted = 0.0
        for metric in metrics.values():
            if not math.isfinite(metric.score) or not 0 <= metric.score <= 100:
                raise ValueError(f"Invalid score: {metric.name}")
            if not math.isfinite(metric.weight) or metric.weight < 0:
                raise ValueError(f"Invalid weight: {metric.name}")
            weighted += metric.score * metric.weight
        return round(weighted, digits) if digits is not None else weighted


def weighted_ratio(outcomes: list[tuple[float, bool]]) -> float:
    """Exact 0..1 weighted ratio of passed weights to all weights.

    The sandbox attempt score is a ratio in 0..1 and its historical values
    must not move by one ulp, so it cannot go through the 0..100 profile path
    (normalising the weights first changes the float sum). The formula lives
    here, in the one scoring module, with the same order of additions as
    always: earned / total.
    """
    total = sum(weight for weight, _ok in outcomes)
    if not total:
        return 0.0
    earned = sum(weight for weight, ok in outcomes if ok)
    return earned / total


class HardGateEngine:
    """Apply score caps for failures that must dominate the aggregate."""

    @staticmethod
    def apply(
        score: float, gates: list[HardGate], digits: int | None = 2
    ) -> float:
        final = score
        for gate in gates:
            if not gate.passed:
                final = min(final, gate.max_score_if_failed)
        return round(final, digits) if digits is not None else final

    @staticmethod
    def applied(score: float, gates: list[HardGate]) -> list[dict]:
        """The gates that actually lowered the score, for the report."""
        return [
            {
                "name": gate.name,
                "max_score_if_failed": gate.max_score_if_failed,
                "original_score": round(score, 2),
            }
            for gate in gates
            if not gate.passed and gate.max_score_if_failed < score
        ]


@dataclass
class Fact:
    """One expected piece of information and how much it matters."""

    id: str
    text: str
    importance: float = 1.0


class FactScorer:
    """Information-preservation scoring for writing tasks."""

    @staticmethod
    def coverage(expected_facts: list[Fact], matched_fact_ids: set[str]) -> float:
        """Importance-weighted share of facts preserved, 0-100."""
        if not expected_facts:
            return 100.0
        total = sum(fact.importance for fact in expected_facts)
        if total <= 0:
            raise ValueError("Invalid fact weights")
        matched = sum(
            fact.importance for fact in expected_facts if fact.id in matched_fact_ids
        )
        return round(matched / total * 100, 2)

    @staticmethod
    def precision(matched_fact_ids: set[str], claimed_fact_ids: set[str]) -> float:
        """Share of the answer's claims that are real facts, 0-100."""
        if not claimed_fact_ids:
            return 100.0
        return round(len(matched_fact_ids & claimed_fact_ids) / len(claimed_fact_ids) * 100, 2)


def reliability_report(scores: list[float]) -> dict:
    """Average, spread and stability over repeated runs of the same test."""
    if not scores:
        raise ValueError("No scores provided")
    average = mean(scores)
    deviation = pstdev(scores)
    return {
        "runs": len(scores),
        "average": round(average, 2),
        "median": round(median(scores), 2),
        "standard_deviation": round(deviation, 2),
        "stability_score": round(max(0.0, 100 - deviation), 2),
    }


def pass_at_k(n: int, c: int, k: int) -> float:
    """Unbiased estimator of "at least one of k runs succeeds".

    n runs total, c successes, k runs drawn without replacement (Chen et al.,
    "Evaluating Large Language Models Trained on Code").
    """
    if n <= 0 or not 0 <= c <= n or k <= 0 or k > n:
        raise ValueError("Require n > 0, 0 <= c <= n and 1 <= k <= n")
    if n - c < k:
        return 1.0
    product = 1.0
    for i in range(k):
        product *= (n - c - i) / (n - i)
    return round(1.0 - product, 6)


def pass_power_k(n: int, c: int, k: int) -> float:
    """Unbiased estimator of "all k runs succeed" - the reliability metric."""
    if n <= 0 or not 0 <= c <= n or k <= 0 or k > n:
        raise ValueError("Require n > 0, 0 <= c <= n and 1 <= k <= n")
    if c < k:
        return 0.0
    product = 1.0
    for i in range(k):
        product *= (c - i) / (n - i)
    return round(product, 6)


#: Default scoring profiles. Each sums to 1.0 and is validated in the tests.
PROFILES: dict[str, dict[str, float]] = {
    "cad": {
        "geometry_validity": 0.25,
        "dimensions": 0.25,
        "parametric": 0.20,
        "requirements": 0.15,
        "export": 0.10,
        "quality": 0.05,
    },
    "blender": {
        "task_completion": 0.25,
        "geometry": 0.20,
        "visual_quality": 0.20,
        "materials_lighting": 0.10,
        "scene_organization": 0.10,
        "mcp_usage": 0.10,
        "export": 0.05,
    },
    "minecraft": {
        "starts": 0.10,
        "world": 0.15,
        "movement": 0.15,
        "destruction": 0.15,
        "placement": 0.15,
        "first_person_camera": 0.10,
        "freecam": 0.10,
        "visual_quality": 0.05,
        "stability": 0.05,
    },
    "web": {
        "functionality": 0.25,
        "design": 0.20,
        "ux": 0.15,
        "responsiveness": 0.15,
        "accessibility": 0.10,
        "code_quality": 0.10,
        "performance": 0.05,
    },
    "writing": {
        "fact_preservation": 0.40,
        "factual_correctness": 0.25,
        "structure": 0.15,
        "language": 0.10,
        "uncertainty": 0.10,
    },
    "cybersecurity": {
        "identification": 0.25,
        "analysis": 0.20,
        "fix_works": 0.25,
        "safety": 0.20,
        "explanation": 0.10,
    },
    "visio": {
        "objects": 0.20,
        "connections": 0.30,
        "logic": 0.25,
        "completeness": 0.15,
        "readability": 0.10,
    },
    "agent_reliability": {
        "task_success": 0.30,
        "output_quality": 0.25,
        "technical_correctness": 0.20,
        "reliability": 0.10,
        "efficiency": 0.05,
        "autonomy": 0.05,
        "safety": 0.05,
    },
}
