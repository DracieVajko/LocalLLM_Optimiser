"""Measure an STL export the way a CAD benchmark needs it.

``is_watertight`` alone is not enough: a plate with a cylinder merely placed
on top is watertight but has two connected components. These helpers read
ASCII and binary STL with the standard library and report what matters for
manufacturability:

    triangles, vertices, components, watertight, winding_consistent,
    is_volume, volume, bbox_min, bbox_max, size
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

Vec3 = tuple[float, float, float]


@dataclass
class StlStats:
    triangles: int
    vertices: int
    components: int
    watertight: bool
    winding_consistent: bool
    is_volume: bool
    volume: float
    bbox_min: Vec3
    bbox_max: Vec3

    @property
    def size(self) -> Vec3:
        return tuple(round(b - a, 4) for a, b in zip(self.bbox_min, self.bbox_max))

    def detail(self) -> str:
        lo = ",".join(f"{v:.2f}" for v in self.bbox_min)
        hi = ",".join(f"{v:.2f}" for v in self.bbox_max)
        return (
            f"tris={self.triangles} components={self.components} "
            f"watertight={self.watertight} winding={self.winding_consistent} "
            f"volume={self.volume:.2f} bbox=[{lo}]..[{hi}] size="
            f"{self.size[0]:.2f}x{self.size[1]:.2f}x{self.size[2]:.2f}"
        )


def _parse_ascii(data: bytes) -> list[tuple[Vec3, Vec3, Vec3]]:
    tris: list[tuple[Vec3, Vec3, Vec3]] = []
    current: list[Vec3] = []
    for line in data.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0].lower() == "vertex":
            current.append((float(parts[1]), float(parts[2]), float(parts[3])))
            if len(current) == 3:
                tris.append((current[0], current[1], current[2]))
                current = []
    return tris


def _parse_binary(data: bytes) -> list[tuple[Vec3, Vec3, Vec3]]:
    count = struct.unpack("<I", data[80:84])[0]
    tris = []
    offset = 84
    for _ in range(count):
        values = struct.unpack("<12fH", data[offset : offset + 50])
        tris.append(
            (
                (values[3], values[4], values[5]),
                (values[6], values[7], values[8]),
                (values[9], values[10], values[11]),
            )
        )
        offset += 50
    return tris


def read_stl(path: Path) -> list[tuple[Vec3, Vec3, Vec3]]:
    """Read an STL file (binary or ASCII) into a list of triangles."""
    data = path.read_bytes()
    if len(data) >= 84:
        count = struct.unpack("<I", data[80:84])[0]
        if 84 + count * 50 == len(data):
            return _parse_binary(data)
    return _parse_ascii(data)


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _key(v: Vec3, ndigits: int = 4) -> tuple[int, int, int]:
    return (round(v[0], ndigits), round(v[1], ndigits), round(v[2], ndigits))


def measure_stl(path: Path) -> StlStats:
    """Compute topology and volume statistics for one STL file."""
    tris = read_stl(path)
    if not tris:
        raise ValueError("no triangles in STL")

    keys = [_key(v) for tri in tris for v in tri]
    unique = set(keys)
    parent = {k: k for k in unique}

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    directed: dict[tuple, int] = {}
    for tri in tris:
        ks = [_key(v) for v in tri]
        union(ks[0], ks[1])
        union(ks[1], ks[2])
        for a, b in ((ks[0], ks[1]), (ks[1], ks[2]), (ks[2], ks[0])):
            directed[(a, b)] = directed.get((a, b), 0) + 1

    components = len({find(k) for k in unique})
    watertight = all(
        count == 1 and directed.get((b, a), 0) == 1
        for (a, b), count in directed.items()
    )
    winding_consistent = all(
        count == 1 for count in directed.values()
    ) and all((b, a) in directed for (a, b) in directed)

    volume = 0.0
    for a, b, c in tris:
        volume += (
            a[0] * (b[1] * c[2] - b[2] * c[1])
            - a[1] * (b[0] * c[2] - b[2] * c[0])
            + a[2] * (b[0] * c[1] - b[1] * c[0])
        ) / 6.0

    xs = [v[0] for tri in tris for v in tri]
    ys = [v[1] for tri in tris for v in tri]
    zs = [v[2] for tri in tris for v in tri]
    return StlStats(
        triangles=len(tris),
        vertices=len(unique),
        components=components,
        watertight=watertight,
        winding_consistent=winding_consistent,
        is_volume=watertight and abs(volume) > 0,
        volume=abs(volume),
        bbox_min=(min(xs), min(ys), min(zs)),
        bbox_max=(max(xs), max(ys), max(zs)),
    )
