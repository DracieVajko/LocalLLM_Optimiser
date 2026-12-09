"""STL measurement: topology, genus and the radial bore clearance."""

from __future__ import annotations

import math
from pathlib import Path

from lm_optimizer.services.stl_check import bore_clearance, measure_stl


def _stl_text(tris) -> str:
    lines = ["solid test"]
    for tri in tris:
        lines += ["facet normal 0 0 0", "outer loop"]
        lines += [f"vertex {x} {y} {z}" for x, y, z in tri]
        lines += ["endloop", "endfacet"]
    lines.append("endsolid test")
    return "\n".join(lines)


def _write(path: Path, tris) -> Path:
    path.write_text(_stl_text(tris), encoding="utf-8")
    return path


def _quad(a, b, c, d):
    return [(a, b, c), (a, c, d)]


def _tube(outer: float, inner: float, height: float, segments: int = 48):
    def ring(radius, z):
        return [
            (
                radius * math.cos(2 * math.pi * i / segments),
                radius * math.sin(2 * math.pi * i / segments),
                z,
            )
            for i in range(segments)
        ]

    ob, ot = ring(outer, 0.0), ring(outer, height)
    ib, it = ring(inner, 0.0), ring(inner, height)
    tris = []
    for i in range(segments):
        j = (i + 1) % segments
        tris += _quad(ob[i], ob[j], ot[j], ot[i])
        tris += _quad(ib[j], ib[i], it[i], it[j])
        tris += _quad(ot[i], ot[j], it[j], it[i])
        tris += _quad(ob[i], ib[i], ib[j], ob[j])
    return tris


def _box(x0, y0, z0, x1, y1, z1):
    v = [
        (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
        (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
    ]
    faces = [
        (0, 1, 2, 3), (7, 6, 5, 4), (0, 4, 5, 1),
        (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0),
    ]
    tris = []
    for a, b, c, d in faces:
        tris += _quad(v[a], v[b], v[c], v[d])
    return tris


def _tetrahedron():
    a, b, c, d = (0, 0, 0), (20, 0, 0), (0, 20, 0), (0, 0, 20)
    return [(a, c, b), (a, b, d), (a, d, c), (b, c, d)]


def test_tetrahedron_is_one_watertight_solid_of_genus_zero(tmp_path):
    stats = measure_stl(_write(tmp_path / "tetra.stl", _tetrahedron()))
    assert stats.components == 1
    assert stats.watertight is True
    assert stats.genus == 0
    assert stats.euler == 2
    assert "genus=0" in stats.detail()


def test_bore_clearance_measures_the_socket_wall(tmp_path):
    path = _write(tmp_path / "tube.stl", _tube(outer=32.0, inner=26.0, height=120.0))

    measured = bore_clearance(path, [10.0, 30.0, 50.0], azimuths=12)

    assert set(measured) == {10.0, 30.0, 50.0}
    for level in measured.values():
        assert level["inside"] is False  # the axis is in the bore, not in material
        assert abs(float(level["nearest"]) - 26.0) < 0.2
        assert abs(float(level["wall"]) - 6.0) < 0.2


def test_solid_block_has_no_socket(tmp_path):
    path = _write(tmp_path / "block.stl", _box(-20, -20, 0, 20, 20, 100))

    measured = bore_clearance(path, [30.0])

    level = measured[30.0]
    assert level["inside"] is True
    assert abs(float(level["nearest"]) - 20.0) < 0.2


def test_narrow_bore_is_reported_as_too_small(tmp_path):
    path = _write(tmp_path / "narrow.stl", _tube(outer=30.0, inner=20.0, height=120.0))

    measured = bore_clearance(path, [30.0])

    assert float(measured[30.0]["nearest"]) < 25.0


def test_quality_score_is_full_for_a_clean_part(tmp_path):
    from lm_optimizer.services.stl_quality import score_stl

    stats = measure_stl(_write(tmp_path / "tetra.stl", _tetrahedron()))
    score, notes = score_stl(
        stats,
        {
            "size": [20, 20, 20],
            "tol": 0.6,
            "solids": 1,
            "min_volume": 100,
            "max_volume": 10_000,
            "z_min": -0.1,
            "z_max": 20.1,
        },
    )
    assert score == 100, notes


def test_quality_score_explains_its_deductions(tmp_path):
    from lm_optimizer.services.stl_quality import score_stl

    stats = measure_stl(_write(tmp_path / "tetra.stl", _tetrahedron()))
    score, notes = score_stl(
        stats,
        {"size": [40, 40, 40], "tol": 0.6, "solids": 1, "min_volume": 100},
    )
    assert score < 100
    assert any(note.startswith("size x") for note in notes)
    assert any(note.startswith("size z") for note in notes)


def test_quality_score_penalises_extra_components(tmp_path):
    from lm_optimizer.services.stl_quality import score_stl

    tetra = _tetrahedron()
    shifted = [tuple((x + 100, y, z) for x, y, z in tri) for tri in tetra]
    stats = measure_stl(_write(tmp_path / "two.stl", tetra + shifted))
    score, notes = score_stl(stats, {"solids": 1, "watertight": True})
    assert stats.components == 2
    assert score < 100
    assert any(note.startswith("one solid") for note in notes)


def _shovel_files(tris) -> dict[str, str]:
    return {
        "part.stl": _stl_text(tris),
        "model.py": "print('parametric model')",
        "validation.md": "socket bore watertight volume",
    }


def _binary_stl_text(tris) -> str:
    """A binary STL as a latin-1 string: the pipeline's exact round trip."""
    import struct

    data = bytearray(b"binary test".ljust(80, b" "))
    data += struct.pack("<I", len(tris))
    for tri in tris:
        data += struct.pack("<3f", 0.0, 0.0, 0.0)
        for vertex in tri:
            data += struct.pack("<3f", *vertex)
        data += struct.pack("<H", 0)
    return bytes(data).decode("latin-1")


def test_shovel_handle_rejects_a_part_that_floats_above_the_origin():
    """A solid that starts at Z=125 cannot take a shaft at Z=0..50."""
    from lm_optimizer.services.sandbox_lab import SANDBOX_TASKS, score_attempt

    task = SANDBOX_TASKS["cad_shovel_handle"]
    tris = [
        [(x, y, z) for x, y, z in tri]
        for tri in _tube(outer=32.0, inner=26.0, height=120.0)
    ]
    lifted = [tuple((x, y, z + 125.0) for x, y, z in tri) for tri in tris]
    _score, failing, _critical = score_attempt(task, _shovel_files(lifted))
    names = {check.name for check in failing}
    assert "stl_geometry" in names
    detail = next(c.detail for c in failing if c.name == "stl_geometry")
    assert "must start at Z=0" in detail


def test_shovel_handle_rejects_a_bare_socket():
    """The grip above the socket is part of the deliverable."""
    from lm_optimizer.services.sandbox_lab import SANDBOX_TASKS, score_attempt

    task = SANDBOX_TASKS["cad_shovel_handle"]
    # A 120 mm tall socket: fits the shaft, but there is no handle above it.
    _score, failing, _critical = score_attempt(
        task, _shovel_files(_tube(outer=32.0, inner=26.0, height=120.0))
    )
    detail = next(c.detail for c in failing if c.name == "stl_geometry")
    assert "height 120.00 < 140.0" in detail


def test_binary_stl_survives_the_text_pipeline():
    """build123d exports binary STL; the checks must not corrupt it."""
    from lm_optimizer.services.sandbox_lab import SANDBOX_TASKS, score_attempt

    files = {
        "part.stl": _binary_stl_text(_tube(32.0, 26.0, 120.0)),
        "model.py": "print('parametric')",
    }

    _score, failing, _critical = score_attempt(
        SANDBOX_TASKS["cad_shovel_handle"], files, exit_code=0
    )

    names = {check.name for check in failing}
    assert "shaft_bore" not in names
    assert all("no triangles" not in (check.detail or "") for check in failing)


def test_shovel_handle_accepts_a_socket_that_fits_the_shaft():
    from lm_optimizer.services.sandbox_lab import SANDBOX_TASKS, score_attempt

    task = SANDBOX_TASKS["cad_shovel_handle"]
    _score, failing, _critical = score_attempt(
        task, _shovel_files(_tube(outer=32.0, inner=26.0, height=120.0))
    )
    assert "shaft_bore" not in {check.name for check in failing}


def test_shovel_handle_rejects_a_solid_handle():
    from lm_optimizer.services.sandbox_lab import SANDBOX_TASKS, score_attempt

    task = SANDBOX_TASKS["cad_shovel_handle"]
    _score, failing, critical = score_attempt(
        task, _shovel_files(_box(-30, -30, 0, 30, 30, 150))
    )
    assert "shaft_bore" in {check.name for check in failing}
    assert "shaft_bore" in {check.name for check in critical}
