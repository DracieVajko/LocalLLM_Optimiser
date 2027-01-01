---
name: fusion
description: Short rules and a worked example for building a solid part in Autodesk Fusion through its MCP server and its Python API, and exporting it as STL. Use when a model drives Fusion.
license: MIT
---

# Parts in Autodesk Fusion

The tools you are offered decide what you can do; read their arguments first. Where a tool runs a
Python script, these rules apply.

## Core rules

- **The API counts in centimetres.** `Point3D.create(3, 1.5, 0)` is 30 mm, 15 mm. Radii too: a
  6.5 mm hole has the radius `0.325`. For distances write the unit: `ValueInput.createByString("6 mm")`.
- **Work in a new document:** `app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)`.
  Leave the documents of the user alone.
- **One small step per call, then look at the result.** An error stops the script, but what it built
  before the error stays. Do not run the same script again over it: go on from there, or start in a
  new document.
- **One sketch per feature.** Circles and rectangles in the same sketch cut it into several profiles,
  and `profiles.item(0)` may then be the wrong one. One closed outline gives exactly one profile.
- **Extrude with** `extrudeFeatures.addSimple(profile, distance, operation)`. A negative distance goes
  the other way. The first body is `NewBodyFeatureOperation`, everything joined to it
  `JoinFeatureOperation`, holes `CutFeatureOperation`.
- **Cut from a plane inside or at the face of the material and go through all of it.** A cut that
  touches nothing is an error.
- **Round and chamfer last.** Put the edges in an `adsk.core.ObjectCollection`, pick them by their
  geometry and position, never by index alone.
- **Check before you export:** `root.bRepBodies.count` is 1, and `body.boundingBox` (centimetres) has
  the size you want.
- **Export** with `design.exportManager`: `createSTLExportOptions(body, path)`, then `execute(options)`.
  It writes millimetres only when you ask: `options.unitType = adsk.fusion.DistanceUnits.MillimeterDistanceUnits`.

## Example: plate with a boss and a bore

```python
import adsk.core, adsk.fusion

app = adsk.core.Application.get()
app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
design = adsk.fusion.Design.cast(app.activeProduct)
root = design.rootComponent
point = adsk.core.Point3D.create
size = adsk.core.ValueInput.createByString
operations = adsk.fusion.FeatureOperations

def disc(x, y, radius_cm, distance, operation):
    sketch = root.sketches.add(root.xYConstructionPlane)
    sketch.sketchCurves.sketchCircles.addByCenterRadius(point(x, y, 0), radius_cm)
    return root.features.extrudeFeatures.addSimple(sketch.profiles.item(0), size(distance), operation)

# 60 x 40 x 5 mm
sketch = root.sketches.add(root.xYConstructionPlane)
sketch.sketchCurves.sketchLines.addCenterPointRectangle(point(0, 0, 0), point(3, 2, 0))
plate = root.features.extrudeFeatures.addSimple(
    sketch.profiles.item(0), size("5 mm"), operations.NewBodyFeatureOperation
)
body = plate.bodies.item(0)
disc(0, 0, 1.0, "13 mm", operations.JoinFeatureOperation)   # boss, diameter 20, up to Z=13
disc(0, 0, 0.45, "13 mm", operations.CutFeatureOperation)   # bore, diameter 9, through all

options = design.exportManager.createSTLExportOptions(body, r"EXPORT PATH")
options.unitType = adsk.fusion.DistanceUnits.MillimeterDistanceUnits
design.exportManager.execute(options)
```
