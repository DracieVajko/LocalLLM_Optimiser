"""A 100-point CAD quality score for one measured STL.

``measure_stl`` answers factual questions (watertight? how many components?).
This turns them into a single comparable score with a transparent breakdown,
so a CAD benchmark can report "84/100, lost points for a separate boss and a
0.4 mm size error" instead of only pass/fail.

The criteria and weights are fixed and printed in the detail string:

    watertight        25
    one solid         20
    winding           10
    size accuracy     20  (split over the axes that have a spec value)
    volume range      15
    Z placement       10
"""

from __future__ import annotations

from lm_optimizer.services.stl_check import StlStats

MAX_SCORE = 100


def score_stl(stats: StlStats, spec: dict) -> tuple[int, list[str]]:
    """Score one measured STL against a spec dict.

    Recognised spec keys: ``size`` (list of expected mm per axis), ``tol``,
    ``solids``, ``watertight``, ``min_volume``, ``max_volume``, ``z_min``,
    ``z_max``. Missing keys skip that criterion, and the skipped points are
    redistributed over the remaining ones so the maximum is always 100.
    """
    criteria: list[tuple[str, int, float, str]] = []

    criteria.append(
        (
            "watertight",
            25,
            1.0 if stats.watertight else 0.0,
            "closed manifold mesh" if stats.watertight else "mesh is not watertight",
        )
    )
    expected_solids = spec.get("solids")
    if expected_solids is not None:
        want = int(expected_solids)
        earned = 1.0 if stats.components == want else 0.0
        criteria.append(
            (
                "one solid",
                20,
                earned,
                f"{stats.components} component(s), expected {want}",
            )
        )
    criteria.append(
        (
            "winding",
            10,
            1.0 if stats.winding_consistent else 0.0,
            "consistent normals"
            if stats.winding_consistent
            else "inconsistent triangle orientation",
        )
    )
    expected_size = spec.get("size")
    if expected_size:
        tol = float(spec.get("tol", 0.5))
        per_axis = 20 / len(expected_size)
        for axis, got, want in zip("xyz", stats.size, expected_size):
            error = abs(float(got) - float(want))
            # Full credit inside half the tolerance, none at the tolerance.
            fraction = max(0.0, min(1.0, (tol - error) / (tol / 2))) if tol else 0.0
            criteria.append(
                (
                    f"size {axis}",
                    per_axis,
                    fraction,
                    f"{got:.2f} vs {want} (tol {tol})",
                )
            )
    min_volume = spec.get("min_volume")
    max_volume = spec.get("max_volume")
    if min_volume is not None or max_volume is not None:
        low = float(min_volume) if min_volume is not None else float("-inf")
        high = float(max_volume) if max_volume is not None else float("inf")
        ok = low <= stats.volume <= high
        criteria.append(
            (
                "volume",
                15,
                1.0 if ok else 0.0,
                f"{stats.volume:.1f} mm3"
                + ("" if ok else f" outside {low:g}..{high:g}"),
            )
        )
    z_min_spec = spec.get("z_min")
    z_max_spec = spec.get("z_max")
    if z_min_spec is not None or z_max_spec is not None:
        ok = True
        notes = []
        if z_min_spec is not None and stats.bbox_min[2] < float(z_min_spec):
            ok = False
            notes.append(f"z_min {stats.bbox_min[2]:.2f} < {z_min_spec}")
        if z_max_spec is not None and stats.bbox_max[2] > float(z_max_spec):
            ok = False
            notes.append(f"z_max {stats.bbox_max[2]:.2f} > {z_max_spec}")
        criteria.append(
            (
                "Z placement",
                10,
                1.0 if ok else 0.0,
                "; ".join(notes)
                or f"Z {stats.bbox_min[2]:.2f}..{stats.bbox_max[2]:.2f}",
            )
        )

    available = sum(weight for _name, weight, _f, _note in criteria)
    raw = sum(weight * fraction for _name, weight, fraction, _note in criteria)
    score = int(round(raw / available * MAX_SCORE)) if available else 0
    notes = [
        f"{name} -{weight - round(weight * fraction, 1):g}: {note}"
        for name, weight, fraction, note in criteria
        if fraction < 1.0
    ]
    return score, notes
