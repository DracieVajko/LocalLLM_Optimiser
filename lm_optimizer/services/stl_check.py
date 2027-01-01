"""Measure an STL export the way a CAD benchmark needs it.

``is_watertight`` alone is not enough: a plate with a cylinder merely placed
on top is watertight but has two connected components. These helpers read
ASCII and binary STL with the standard library and report what matters for
manufacturability:

    triangles, vertices, components, watertight, winding_consistent,
    is_volume, volume, bbox_min, bbox_max, size, genus

``bore_clearance`` adds a radial measurement for parts that must fit a shaft:
for chosen Z levels it casts rays from the axis and reports the nearest
material hit in each direction, so a bore that is too small is caught
geometrically instead of being taken from the model's own claim.
"""

from __future__ import annotations

import math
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
    #: Euler characteristic V - E + F and the genus derived from it. Only
    #: meaningful for one watertight component; otherwise genus is None.
    euler: int = 0
    genus: int | None = None
    #: Bounding box of every separate body, the largest first.
    bodies: tuple[tuple[Vec3, Vec3], ...] = ()

    def body_list(self, limit: int = 3) -> str:
        """Where the separate bodies are, so that a gap between them can be seen."""
        shown = [
            " ".join(f"{axis} {a:.2f}..{b:.2f}" for axis, a, b in zip("xyz", lo, hi))
            for lo, hi in self.bodies[:limit]
        ]
        more = len(self.bodies) - len(shown)
        return "; ".join(shown) + (f"; and {more} more" if more > 0 else "")

    @property
    def size(self) -> Vec3:
        return tuple(round(b - a, 4) for a, b in zip(self.bbox_min, self.bbox_max))

    def detail(self) -> str:
        lo = ",".join(f"{v:.2f}" for v in self.bbox_min)
        hi = ",".join(f"{v:.2f}" for v in self.bbox_max)
        genus = "" if self.genus is None else f" genus={self.genus}"
        return (
            f"tris={self.triangles} components={self.components} "
            f"watertight={self.watertight} winding={self.winding_consistent} "
            f"volume={self.volume:.2f} bbox=[{lo}]..[{hi}] size="
            f"{self.size[0]:.2f}x{self.size[1]:.2f}x{self.size[2]:.2f}{genus}"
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

    boxes: dict[Vec3, tuple[Vec3, Vec3]] = {}
    for point in unique:
        root = find(point)
        lo, hi = boxes.get(root, (point, point))
        boxes[root] = (tuple(map(min, lo, point)), tuple(map(max, hi, point)))

    def extent(box: tuple[Vec3, Vec3]) -> float:
        side = _sub(box[1], box[0])
        return side[0] * side[1] * side[2]

    bodies = tuple(sorted(boxes.values(), key=extent, reverse=True))
    components = len(bodies)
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
    edges = {tuple(sorted((a, b))) for a, b in directed}
    euler = len(unique) - len(edges) + len(tris)
    genus = (
        max(0, (2 - euler) // 2)
        if watertight and components == 1
        else None
    )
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
        euler=euler,
        genus=genus,
        bodies=bodies,
    )


def _ray_triangle(origin: Vec3, direction: Vec3, tri) -> float | None:
    """Moller-Trumbore: distance along the ray to one triangle, or None."""
    v0, v1, v2 = tri
    edge1 = _sub(v1, v0)
    edge2 = _sub(v2, v0)
    h = _cross(direction, edge2)
    a = edge1[0] * h[0] + edge1[1] * h[1] + edge1[2] * h[2]
    if abs(a) < 1e-9:
        return None
    f = 1.0 / a
    s = _sub(origin, v0)
    u = f * (s[0] * h[0] + s[1] * h[1] + s[2] * h[2])
    if u < 0.0 or u > 1.0:
        return None
    q = _cross(s, edge1)
    v = f * (direction[0] * q[0] + direction[1] * q[1] + direction[2] * q[2])
    if v < 0.0 or u + v > 1.0:
        return None
    t = f * (edge2[0] * q[0] + edge2[1] * q[1] + edge2[2] * q[2])
    return t if t > 1e-6 else None


def bore_clearance(
    path: Path,
    z_values: list[float],
    azimuths: int = 16,
    axis: tuple[float, float] = (0.0, 0.0),
) -> dict[float, dict[str, float | bool | None]]:
    """Radial clearance around the Z axis at several heights.

    For every Z level a ray is cast from ``(axis_x, axis_y, z)`` in
    ``azimuths`` directions in the XY plane, and the nearest triangle hit is
    recorded. ``nearest`` is the smallest hit distance (the tightest wall) and
    ``farthest`` the largest (the thickest wall). ``inside`` is the parity of
    all hits along +X: True means the axis point is inside solid material, so
    there is no socket there at all.

    A bore that must take a 50 mm shaft needs ``inside == False`` and
    ``nearest >= 25`` at every measured level.
    """
    tris = read_stl(path)
    if not tris:
        raise ValueError("no triangles in STL")
    out: dict[float, dict[str, float | bool | None]] = {}
    for z in z_values:
        origin = (axis[0], axis[1], float(z))
        nearest_hits: list[float | None] = []
        walls: list[float] = []
        hits_along_x = 0
        for index in range(azimuths):
            angle = 2.0 * math.pi * index / azimuths
            direction = (math.cos(angle), math.sin(angle), 0.0)
            hits: list[float] = []
            for tri in tris:
                t = _ray_triangle(origin, direction, tri)
                if t is not None:
                    hits.append(t)
            if index == 0:
                hits_along_x = len(hits)
            hits.sort()
            nearest_hits.append(hits[0] if hits else None)
            # Wall thickness needs the exit surface behind the first one.
            if len(hits) >= 2:
                walls.append(hits[1] - hits[0])
        closed = [h for h in nearest_hits if h is not None]
        out[float(z)] = {
            "nearest": min(closed) if closed else None,
            "farthest": max(closed) if closed else None,
            "wall": max(walls) if walls else None,
            "open_directions": len(nearest_hits) - len(closed),
            "inside": hits_along_x % 2 == 1,
        }
    return out
