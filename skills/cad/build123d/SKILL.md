---
name: build123d
description: Short rules and worked examples for writing one plain build123d script (model.py) that leaves a finished solid in `part`. Use when a model writes a CAD script without any tools; for work with the text-to-cad server use the cad skill.
license: MIT
---

# build123d scripts

Units are millimetres, +Z is up. Leave the finished solid in a variable named `part`.

## Core rules

- **Algebra mode is the simplest.** Make solids, place them with `Pos(x, y, z) * shape`, join
  with `+`, cut with `-`, intersect with `&`. Do not mix it with `with BuildPart()` blocks.
- **Primitives are centred on the origin**, in Z too: `Box(80, 50, 6)` reaches from Z=-3 to Z=3.
  Say where the bottom is: `Box(80, 50, 6, align=(Align.CENTER, Align.CENTER, Align.MIN))`.
- **Cylinder takes a radius**, not a diameter: a 6.5 mm hole is `Cylinder(6.5 / 2, height)`.
- **Cutters are longer than the material** and stick out on both sides. Faces that only touch
  leave thin skins.
- **Parts that should be one solid must overlap or share a face.** Check `len(part.solids()) == 1`.
- **Rotation is in degrees:** `Rot(0, 90, 0) * shape` turns about Y. `Pos(...) * Rot(...) * shape`
  turns first and moves second.
- **Round and chamfer last, from the newest solid.** Select edges again after each operation, and
  keep the result: `part = fillet(edges, radius)`. Edges of an older solid give back the older solid.
- **Select edges by what they are,** never by index: `part.edges().filter_by(Axis.Z)` (vertical),
  `part.edges().filter_by(GeomType.CIRCLE)`, `part.faces().sort_by(Axis.Z)[-1].edges()` (top face).
- **A fillet or chamfer fails** when it is larger than the neighbouring face allows. Make it smaller
  or round the 2D outline before extruding.
- **Sketch, then extrude:** `extrude(RectangleRounded(80, 50, 3), 6)` goes from Z=0 up to Z=6.
  Move a sketch with `Pos(0, 0, 6) * sketch`; `Plane.XZ * sketch` stands it up.
- **Text** is a sketch: `Text("ABC", font_size=10)`, centred. Extrude it, then join or cut it. Let
  raised text sink a little into the plate so that it becomes one solid.
- **A cut can remove everything without an error.** Check the volume and the size at the end.

## Example: plate with holes, a boss and a bore

```python
from build123d import *

length, width, thickness = 60, 40, 5
hole_d, boss_d, boss_h, bore_d = 5, 20, 8, 9

part = extrude(RectangleRounded(length, width, 4), thickness)
part += Pos(0, 0, thickness) * Cylinder(
    boss_d / 2, boss_h, align=(Align.CENTER, Align.CENTER, Align.MIN)
)
for x in (-22, 22):
    for y in (-12, 12):
        part -= Pos(x, y, 0) * Cylinder(hole_d / 2, 50)
part -= Cylinder(bore_d / 2, 100)

top_edge = part.edges().filter_by(GeomType.CIRCLE).sort_by(Axis.Z)[-2:]
part = chamfer(top_edge, 0.5)

box = part.bounding_box()
print(box.size, len(part.solids()), part.is_valid, round(part.volume))
export_stl(part, "part.stl")
```

## Example: hollow socket with a rounded shape and raised text

```python
from build123d import *

outer_d, wall, height = 40, 3, 60

base = (Align.CENTER, Align.CENTER, Align.MIN)
part = Cylinder(outer_d / 2, height, align=base)
part = fillet(part.faces().sort_by(Axis.Z)[-1].edges(), 6)
part -= Pos(0, 0, -1) * Cylinder(outer_d / 2 - wall, height - wall + 1, align=base)

flange = Box(70, 50, 4, align=base) - Pos(0, 0, -1) * Cylinder(outer_d / 2 - wall, 10, align=base)
part += flange
label = Pos(0, -22, 3.8) * extrude(Text("A1", font_size=5), 1)
part += label

print(part.bounding_box().size, len(part.solids()), part.is_valid)
export_stl(part, "part.stl")
```
