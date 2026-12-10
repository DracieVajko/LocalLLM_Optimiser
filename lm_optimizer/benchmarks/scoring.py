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


# --- Aggregation across epochs and models ------------------------------------
# The functions below answer questions a single run cannot: how precise is a
# score, is A really better than B on the same items, and which test items
# carry information at all.

_REDUCERS = ("mean", "median", "min")


def _finite(scores) -> list[float]:
    return [float(x) for x in scores if x is not None]


def reduce_scores(scores, how: str = "median") -> float | None:
    """Collapse repeated epoch scores into one number.

    ``median`` (default), ``mean``, ``min`` (worst case) or ``pass^k`` - the
    share of epochs that were fully correct, which is the reliability view:
    a model that solves a task 2 of 3 times is not a 0.67-reliable agent.
    """
    values = _finite(scores)
    if not values:
        return None
    if how == "mean":
        return sum(values) / len(values)
    if how == "median":
        ordered = sorted(values)
        mid = len(ordered) // 2
        return (
            ordered[mid]
            if len(ordered) % 2
            else (ordered[mid - 1] + ordered[mid]) / 2
        )
    if how == "min":
        return min(values)
    if how.startswith("pass^"):
        k = int(how[5:])
        return 1.0 if len(values) >= k and all(v >= 0.999 for v in values[:k]) else 0.0
    raise ValueError(how)


def summarize_epochs(
    scores, how: str = "median", boot: int = 2000, seed: int = 0
) -> dict:
    """Score, spread and a bootstrap 95 % interval for repeated runs.

    With fewer than three runs the interval is None: two points do not carry
    an honest 95 % confidence interval.
    """
    import random
    import statistics as st

    values = _finite(scores)
    out = {
        "n": len(values),
        "score": reduce_scores(values, how),
        "mean": st.fmean(values) if values else None,
        "sd": st.pstdev(values) if len(values) > 1 else 0.0,
        "ci95": None,
    }
    if len(values) >= 3:
        rng = random.Random(seed)
        resampled = sorted(
            reduce_scores([rng.choice(values) for _ in values], how)
            for _ in range(boot)
        )
        out["ci95"] = (resampled[int(0.025 * boot)], resampled[int(0.975 * boot) - 1])
    return out


def paired_diff(a, b, boot: int = 2000, seed: int = 0) -> dict:
    """Per-item paired difference a-b with its bootstrap interval.

    Paired is the right comparison for two models on the same tests: it
    removes the item difficulty that a plain average comparison hides.
    """
    import random
    import statistics as st

    pairs = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    if not pairs:
        return {"mean_diff": None, "ci95": None, "significant": False, "n": 0}
    diffs = [float(x) - float(y) for x, y in pairs]
    rng = random.Random(seed)
    means = sorted(
        st.fmean([rng.choice(diffs) for _ in diffs]) for _ in range(boot)
    )
    lo, hi = means[int(0.025 * boot)], means[int(0.975 * boot) - 1]
    return {
        "mean_diff": round(st.fmean(diffs), 4),
        "ci95": (round(lo, 4), round(hi, 4)),
        "significant": not (lo <= 0 <= hi),
        "n": len(diffs),
    }


def _corr(xs: list[float], ys: list[float]) -> float | None:
    import statistics as st

    if len(xs) < 3 or st.pstdev(xs) == 0 or st.pstdev(ys) == 0:
        return None
    mx, my = st.fmean(xs), st.fmean(ys)
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / len(xs)
    return cov / (st.pstdev(xs) * st.pstdev(ys))


def item_stats(matrix: dict[str, dict[str, float]]) -> dict[str, dict]:
    """Per-item difficulty and discrimination.

    ``matrix`` is {model: {item: score 0..1}}. ``disc`` correlates the item's
    score with the model's mean score on the OTHER items - a low value means
    the item does not separate good models from weak ones. ``status`` is one
    of saturated (everyone solves it), dead (nobody does), noisy (low
    discrimination), good, or too_few_models.
    """
    import statistics as st

    models = list(matrix)
    items = sorted({item for scores in matrix.values() for item in scores})
    out: dict[str, dict] = {}
    for item in items:
        pairs = [
            (model, matrix[model][item])
            for model in models
            if item in matrix[model] and matrix[model][item] is not None
        ]
        if len(pairs) < 3:
            out[item] = {"status": "too_few_models", "n": len(pairs)}
            continue
        values = [value for _model, value in pairs]
        mu = st.fmean(values)
        sd = st.pstdev(values)
        rest = [
            st.fmean(
                [
                    matrix[model][other]
                    for other in items
                    if other != item and matrix[model].get(other) is not None
                ]
                or [0]
            )
            for model, _value in pairs
        ]
        disc = _corr(values, rest)
        if mu >= 0.95 and sd < 0.1:
            status = "saturated"
        elif mu <= 0.05 and sd < 0.1:
            status = "dead"
        elif disc is not None and disc < 0.1:
            status = "noisy"
        else:
            status = "good"
        out[item] = {
            "mean": round(mu, 3),
            "sd": round(sd, 3),
            "disc": None if disc is None else round(disc, 3),
            "status": status,
            "n": len(pairs),
        }
    return out


def keep_items(matrix: dict[str, dict[str, float]]) -> list[str]:
    """Items worth keeping: informative, or not yet judged (too few models)."""
    stats = item_stats(matrix)
    return [
        item
        for item, row in stats.items()
        if row["status"] in ("good", "too_few_models")
    ]


def rank_stability(
    matrix: dict[str, dict[str, float]],
    drop_frac: float = 0.2,
    trials: int = 200,
    seed: int = 0,
) -> float:
    """Agreement of the model ranking when a random share of items is dropped.

    1.0 means the ranking never changes; a low value means the leaderboard is
    an artifact of which tests happened to be included.
    """
    import random
    import statistics as st

    rng = random.Random(seed)
    models = list(matrix)
    items = sorted({item for scores in matrix.values() for item in scores})

    def rank(subset: list[str]) -> dict[str, float]:
        return {
            model: st.fmean([matrix[model][i] for i in subset if i in matrix[model]] or [0])
            for model in models
        }

    base = rank(items)
    pairs = [
        (a, b)
        for index, a in enumerate(models)
        for b in models[index + 1 :]
        if base[a] != base[b]
    ]
    if not pairs:
        return 1.0
    agree = total = 0
    for _ in range(trials):
        subset = rng.sample(items, max(1, int(len(items) * (1 - drop_frac))))
        current = rank(subset)
        for a, b in pairs:
            total += 1
            agree += (current[a] - current[b]) * (base[a] - base[b]) > 0
    return agree / total
