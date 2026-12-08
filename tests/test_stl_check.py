"""STL measurement: watertight is not the same as one valid solid."""

from lm_optimizer.services.stl_check import measure_stl

# Outward-wound unit cube from (0,0,0) to (1,1,1).
_FACES = [
    ((0, 0, 0), (0, 1, 0), (1, 1, 0)),
    ((0, 0, 0), (1, 1, 0), (1, 0, 0)),
    ((0, 0, 1), (1, 0, 1), (1, 1, 1)),
    ((0, 0, 1), (1, 1, 1), (0, 1, 1)),
    ((0, 0, 0), (1, 0, 0), (1, 0, 1)),
    ((0, 0, 0), (1, 0, 1), (0, 0, 1)),
    ((0, 1, 0), (0, 1, 1), (1, 1, 1)),
    ((0, 1, 0), (1, 1, 1), (1, 1, 0)),
    ((0, 0, 0), (0, 0, 1), (0, 1, 1)),
    ((0, 0, 0), (0, 1, 1), (0, 1, 0)),
    ((1, 0, 0), (1, 1, 0), (1, 1, 1)),
    ((1, 0, 0), (1, 1, 1), (1, 0, 1)),
]


def _triangles(offset=(0.0, 0.0, 0.0), skip=(), scale=1.0):
    out = []
    for index, tri in enumerate(_FACES):
        if index in skip:
            continue
        out.append(
            tuple(
                tuple((v[i] + offset[i]) * scale for i in range(3)) for v in tri
            )
        )
    return out


def _write(path, triangles):
    lines = ["solid test"]
    for tri in triangles:
        lines += ["  facet normal 0 0 0", "    outer loop"]
        lines += [f"      vertex {v[0]} {v[1]} {v[2]}" for v in tri]
        lines += ["    endloop", "  endfacet"]
    lines.append("endsolid test")
    path.write_text("\n".join(lines), encoding="ascii")
    return path


def test_cube_is_one_watertight_solid(tmp_path):
    stats = measure_stl(_write(tmp_path / "cube.stl", _triangles()))
    assert stats.triangles == 12
    assert stats.components == 1
    assert stats.watertight is True
    assert stats.winding_consistent is True
    assert stats.is_volume is True
    assert round(stats.volume, 6) == 1.0
    assert stats.size == (1.0, 1.0, 1.0)


def test_two_disjoint_cubes_are_two_components(tmp_path):
    triangles = _triangles() + _triangles(offset=(3.0, 0.0, 0.0))
    stats = measure_stl(_write(tmp_path / "two.stl", triangles))
    assert stats.components == 2
    # Watertight alone would call this fine; the component count is the point.
    assert stats.watertight is True
    assert round(stats.volume, 6) == 2.0


def test_open_cube_is_not_watertight(tmp_path):
    stats = measure_stl(_write(tmp_path / "open.stl", _triangles(skip=(0,))))
    assert stats.watertight is False
    assert stats.is_volume is False


def test_scaled_cube_volume(tmp_path):
    stats = measure_stl(_write(tmp_path / "big.stl", _triangles(scale=2.0)))
    assert round(stats.volume, 6) == 8.0
    assert stats.size == (2.0, 2.0, 2.0)
