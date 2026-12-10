"""A repeatable native CAD pipeline, shared by headless verification and GUI capture."""

import json
import math
from pathlib import Path

from codex_freecad.engine import Engine

DOCUMENT = "MountingPlateDemo"
POSITIONS = [[10, 10, 8], [70, 10, 8], [10, 40, 8], [70, 40, 8]]
LABELS = [
    "Create an 80 x 50 x 8 mm blank",
    "Round the four outside corners",
    "Drill clearance holes and a center bore",
    "Add four washers and M6-size bolts",
    "Validate solid geometry and create a BOM",
    "Save native FreeCAD and export STEP",
]


def extension(capability, **arguments):
    return {"op": "extension", "capability": capability, "arguments": arguments}


class Pipeline:
    def __init__(self, workspace, gui=False):
        self.workspace = Path(workspace)
        self.engine = Engine(workspace, gui=gui)
        self.engine.new_document(DOCUMENT, label="Mounting plate | FreeCADMCPServer")
        self.checks = []
        self.objects = []

    def step(self, index):
        engine = self.engine
        if index == 0:
            operations = [
                {"op": "create_box", "name": "Blank", "length": 80, "width": 50, "height": 8}
            ]
        elif index == 1:
            topology = engine.inspect_topology(DOCUMENT, "Blank")
            edges = [
                edge["name"]
                for edge in topology["items"]
                if edge["curve"] == "Line" and math.isclose(edge["length_mm"], 8)
            ]
            assert len(edges) == 4
            operations = [
                {"op": "fillet", "name": "Rounded", "base": "Blank", "edges": edges, "size": 4}
            ]
        elif index == 2:
            operations = [
                extension(
                    "holes.drill",
                    name="Mounts",
                    base="Rounded",
                    diameter=6.5,
                    positions=POSITIONS,
                    style="counterbore",
                    recess_diameter=10.5,
                    recess_depth=2,
                ),
                extension(
                    "holes.drill",
                    name="Plate",
                    base="Mounts",
                    diameter=22,
                    positions=[[40, 25, 8]],
                ),
            ]
            self.objects = ["Plate"]
        elif index == 3:
            operations = []
            for i, point in enumerate(POSITIONS, 1):
                operations.extend(
                    [
                        extension(
                            "fasteners.washer",
                            name=f"Washer{i}",
                            position=point,
                            outer_diameter=12,
                            bore_diameter=6.5,
                            thickness=1.6,
                        ),
                        extension(
                            "fasteners.bolt",
                            name=f"Bolt{i}",
                            position=[point[0], point[1], 9.6],
                            diameter=6,
                            length=16,
                            head_height=4,
                            across_flats=10,
                        ),
                    ]
                )
                self.objects.extend([f"Washer{i}", f"Bolt{i}"])
        elif index == 4:
            doc = engine.document(DOCUMENT)
            for name in self.objects:
                shape = doc.getObject(name).Shape
                assert shape.isValid() and len(shape.Solids) == 1 and shape.Volume > 0
            self.checks.append("Nine valid positive-volume solids")
            operations = [
                extension(
                    "bom.set_metadata",
                    object="Plate",
                    part_number="DEMO-PLATE",
                    material="Aluminium",
                    density_kg_m3=2700,
                ),
                extension("bom.create_sheet", name="PartsList", objects=self.objects),
            ]
        elif index == 5:
            bom = engine.run_query(DOCUMENT, "bom.inspect", {"objects": self.objects})
            (self.workspace / "MountingPlate-BOM.json").write_text(
                json.dumps(bom, indent=2) + "\n", encoding="utf-8"
            )
            engine.save_document(DOCUMENT, "MountingPlate.FCStd")
            engine.export_model(DOCUMENT, self.objects, "MountingPlate.step")
            self.checks.append("Native model, STEP and BOM written")
            return
        else:
            raise ValueError("Unknown pipeline stage")
        engine.apply_operations(DOCUMENT, operations)
        if engine.gui:
            doc = engine.document(DOCUMENT)
            for obj in doc.Objects:
                if hasattr(obj.ViewObject, "ShapeColor"):
                    obj.ViewObject.ShapeColor = (
                        (0.95, 0.48, 0.16)
                        if obj.Name.startswith("Bolt")
                        else (0.66, 0.71, 0.77)
                        if obj.Name.startswith("Washer")
                        else (0.18, 0.48, 0.75)
                    )
                    obj.ViewObject.LineColor = (0.09, 0.13, 0.18)


def verify(workspace):
    import FreeCAD as App
    import Part

    pipeline = Pipeline(workspace)
    for stage in range(len(LABELS)):
        pipeline.step(stage)
    App.closeDocument(DOCUMENT)
    doc = App.openDocument(str(Path(workspace) / "MountingPlate.FCStd"))
    assert all(doc.getObject(name).Shape.isValid() for name in pipeline.objects)
    exported = Part.Shape()
    exported.read(str(Path(workspace) / "MountingPlate.step"))
    assert exported.isValid() and len(exported.Solids) == 9
    App.closeDocument(doc.Name)
    (Path(workspace) / "verified.json").write_text(
        json.dumps({"checks": pipeline.checks + ["Saved native model and STEP reopened"]}, indent=2)
    )


def capture(workspace):
    """Operator-invoked only: capture this isolated FreeCAD window for 22 seconds."""
    import time
    import traceback

    import FreeCAD as App
    import FreeCADGui as Gui
    from PySide import QtCore, QtGui

    try:
        from PySide import QtWidgets
    except ImportError:
        QtWidgets = QtGui

    workspace = Path(workspace)
    frames = workspace / "frames"
    frames.mkdir()
    window = Gui.getMainWindow()
    window.resize(1440, 920)
    Gui.activateWorkbench("PartWorkbench")
    for dock in window.findChildren(QtWidgets.QDockWidget):
        dock.hide()
    dock = QtWidgets.QDockWidget("FreeCADMCPServer", window)
    body = QtWidgets.QWidget()
    layout = QtWidgets.QVBoxLayout(body)
    title = QtWidgets.QLabel("CAD from a conversation")
    title.setStyleSheet("font-size: 21px; font-weight: bold; padding: 16px 6px;")
    layout.addWidget(title)
    subtitle = QtWidgets.QLabel("Shared modeling engine\nMCP / Python / live / headless")
    subtitle.setStyleSheet("color: #55718b; padding: 0px 6px 20px;")
    layout.addWidget(subtitle)
    labels = []
    for i, text in enumerate(LABELS, 1):
        label = QtWidgets.QLabel(f"{i:02d}   {text}")
        label.setWordWrap(True)
        label.setMinimumHeight(65)
        label.setStyleSheet("padding: 10px; color: #73808e;")
        layout.addWidget(label)
        labels.append(label)
    layout.addStretch()
    note = QtWidgets.QLabel("Actual FreeCAD operations\nGeometry checked before export")
    note.setStyleSheet("padding: 12px; color: #55718b;")
    layout.addWidget(note)
    dock.setWidget(body)
    dock.setMinimumWidth(365)
    window.addDockWidget(QtCore.Qt.LeftDockWidgetArea, dock)
    pipeline = Pipeline(workspace, gui=True)
    view = Gui.activeDocument().activeView()
    view.setCameraType("Orthographic")
    view.viewAxonometric()
    state = {"stage": 0, "start": time.monotonic(), "frames": [], "finished": False}
    times = [0, 3, 6, 9, 12, 16]
    timer = QtCore.QTimer(window)

    def close():
        for name in list(App.listDocuments()):
            App.closeDocument(name)
        window.close()

    def tick():
        try:
            elapsed = time.monotonic() - state["start"]
            stage = state["stage"]
            if stage < len(times) and elapsed >= times[stage]:
                pipeline.step(stage)
                for i, label in enumerate(labels):
                    label.setStyleSheet(
                        "padding: 10px; border-radius: 5px; "
                        + (
                            "background: #e5eff8; color: #174e7f; font-weight: bold;"
                            if i == stage
                            else "color: #35846b;"
                            if i < stage
                            else "color: #73808e;"
                        )
                    )
                view.fitAll()
                state["stage"] += 1
                window.setWindowTitle("FreeCADMCPServer | " + LABELS[stage])
                return  # Let Qt paint the completed model before capturing it.
            if elapsed >= 22 and state["stage"] == len(times):
                timer.stop()
                window.grab().save(str(workspace / "application.png"))
                (workspace / "capture.json").write_text(
                    json.dumps(
                        {
                            "frames": state["frames"],
                            "checks": pipeline.checks,
                            "source": "isolated native FreeCAD window; operator launched",
                        },
                        indent=2,
                    ),
                    encoding="utf-8",
                )
                state["finished"] = True
                QtCore.QTimer.singleShot(500, close)
                return
            name = f"frame-{len(state['frames']):04d}.png"
            window.grab().save(str(frames / name))
            state["frames"].append({"file": name, "seconds": elapsed})
        except Exception:
            timer.stop()
            (workspace / "error.txt").write_text(traceback.format_exc(), encoding="utf-8")
            QtCore.QTimer.singleShot(500, close)

    timer.timeout.connect(tick)
    timer.start(125)
    # Keep Python-owned Qt objects alive for the whole recording.
    window._readme_demo = (pipeline, timer, dock, state)
