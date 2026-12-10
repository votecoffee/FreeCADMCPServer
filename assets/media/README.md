# Native CAD demonstration media

`planetary-gearbox.png` is an actual FreeCAD viewport rendering of the example planetary
gearbox. It is a model preview; it does not include FreeCAD's menus or CAD dock.
The original RGB pixels are preserved; ancillary metadata is removed for publication.

`pipeline.gif` is a **22-second edited native viewport demonstration**: build the gearbox,
inspect an exploded view, drive its revolute joints, then save native geometry and export
STEP. Its motion section uses every frame from an existing FreeCAD joint-pose sequence,
at its original frame timing, replayed twice. Stage cards and still-frame holds were
added for readability. Timing represents presentation pacing, not modeling performance.

Geometry comes from [`planetary_gearbox.py`](../../examples/planetary_gearbox.py) and
[`movable_planetary.py`](../../examples/movable_planetary.py). The original motion generator
sets real assembly joint positions and renders each pose with FreeCAD's `saveImage`.
These are engineering demo models; sampled kinematics do not establish contact dynamics,
strength or continuous collision-free travel. See [example documentation](../../docs/EXAMPLES.md).

[`provenance.json`](provenance.json) records source and output SHA-256 hashes. Regenerate
the presentation from the original demo output files with Pillow:

```powershell
py -3.13 scripts/create_readme_media.py --input C:/demo-outputs --font C:/Windows/Fonts/segoeui.ttf --bold-font C:/Windows/Fonts/segoeuib.ttf
```

For a fresh application-window recording of the six-stage mounting-plate pipeline, run
[`Capture-Demo.cmd`](../../Capture-Demo.cmd) yourself. That separate operator-run workflow
captures the real isolated window and produces a screenshot, GIF and native/STEP/BOM
outputs. See [capture instructions](../../docs/WINDOWS_RELEASE.md#record-the-readme-demo).
