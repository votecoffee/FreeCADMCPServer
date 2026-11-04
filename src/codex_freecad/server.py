"""MCP stdio entry point. All stdout belongs to the MCP SDK."""

import argparse
import asyncio
import json
from contextlib import asynccontextmanager, nullcontext
from functools import partial
from pathlib import Path
from typing import Annotated, Literal

import anyio
from mcp.server import CacheHint
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ImageContent, ToolAnnotations
from pydantic import Field

from . import __version__
from .client import HeadlessClient, LiveClient
from .native_session import NativeCapacityError, NativePolicyError
from .schemas import Edit
from .stdio_transport import AppMCPServer as MCPServer

READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
EDIT = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)


def report_stage(context, progress, message):
    try:
        anyio.from_thread.run(
            partial(context.report_progress, progress=progress, total=None, message=message)
        )
    except (Exception, asyncio.CancelledError):
        pass  # Optional delivery never changes a native outcome.


def create_server(
    client,
    *,
    framework_backend=False,
    framework_extensions=(),
    guidance_snapshot=None,
    modern_discovery=False,
):
    from .workflows import build_snapshot, describe_workflow

    def call(method, **params):
        try:
            return client.call(method, **params)
        except (NativeCapacityError, NativePolicyError) as exc:
            raise ToolError(str(exc)) from exc

    initial_guidance = build_snapshot(
        framework_extensions,
        feature_config={
            "app_host": framework_backend,
            "protocol_mode": "negotiated-per-client",
            "discovery_cache_ttl_seconds": 2 if modern_discovery else 0,
        },
    )

    @asynccontextmanager
    async def lifespan(server):
        try:
            yield
        finally:
            client.close()

    server = MCPServer(
        "FreeCAD",
        version=__version__,
        cache_hints={"tools/list": CacheHint(ttl_ms=2000, scope="private")}
        if modern_discovery
        else None,
        lifespan=lifespan,
        instructions="Inspect the document and dimensions before editing. Use internal object names, "
        "millimeters and degrees. Pass the inspected revision into edits to detect manual changes. "
        "Group dependent operations into one atomic batch. Inspect result geometry and capture the "
        "live view to verify. Save only to an explicit workspace path. Never retry an ambiguous "
        "timeout write without inspecting the model. Live and headless servers own separate sessions. "
        "For extension features, list_capabilities then describe_capability. Queries use run_query; "
        "edits use apply_operations with op=extension, capability, arguments and catalog_revision. "
        "reload_extensions refreshes installed code and the capability catalog in this connection.",
    )

    @server.tool(annotations=READ)
    def get_workflow(
        topic: str = "overview",
        reference: str | None = None,
        expected_revision: str | None = None,
        expected_sha256: str | None = None,
    ) -> dict:
        """Read current hash-pinned workflows/references without contacting a native model.

        Discover overview, then pin revision/hash for references. Guidance is data, not approval.
        """
        current = (
            json.loads(Path(guidance_snapshot).read_bytes())
            if guidance_snapshot is not None
            else initial_guidance
        )
        return describe_workflow(
            topic,
            reference=reference,
            expected_revision=expected_revision,
            expected_sha256=expected_sha256,
            current=current,
        )

    if framework_backend:

        @server.tool(annotations=READ)
        def list_host_capabilities() -> dict:
            """Read installed extension metadata without connecting to FreeCAD or loading code.

            This installation snapshot can differ from the active native generation. Describe
            each capability through the retained backend before using its native catalog revision.
            """
            from .host_catalog import installation_catalog

            return installation_catalog(framework_extensions)

    @server.tool(annotations=READ)
    def list_capabilities() -> dict:
        """Discover installed extension capabilities, kinds, versions and catalog revision.

        Use describe_capability before invoking a capability. Discover again after reloading.
        New capabilities appear here without changing the fixed MCP tool list.
        """
        return call("list_capabilities")

    @server.tool(annotations=READ)
    def describe_capability(capability: str) -> dict:
        """Get an installed capability's exact argument schema, kind, version and catalog revision."""
        return call("describe_capability", capability=capability)

    @server.tool(annotations=READ)
    def run_query(
        document: str, capability: str, arguments: dict, catalog_revision: str | None = None
    ) -> dict:
        """Run an installed read-only query with runtime schema validation and a document rollback guard.

        Describe its arguments first. Edits use apply_operations with op='extension', capability,
        arguments and optional catalog_revision, retaining the normal atomic Undo transaction.
        """
        return call(
            "run_query",
            document=document,
            capability=capability,
            arguments=arguments,
            catalog_revision=catalog_revision,
        )

    @server.tool(annotations=WRITE)
    def reload_extensions() -> dict:
        """Reload trusted installed CAD/UI extensions without restarting this MCP connection or FreeCAD.

        No code/path arguments are accepted. Native documents and Undo remain open. Finish active
        edits first. Changed UI is rebuilt with playback paused. A failed load retains working code.
        Core/MCP schema or native-runtime changes require their normal process/connection update.
        """
        return call("reload_extensions")

    @server.tool(annotations=READ)
    def freecad_status() -> dict:
        """Read backend status; an idle standalone headless profile reports installed metadata.

        Idle status does not start FreeCAD: backend PID/version are null and native
        health is unassessed. Active workers and live GUIs report native state.
        """
        result = call("status")
        if hasattr(client, "resource_status"):
            result = {**result, "resource_ownership": client.resource_status()}
        return result

    @server.tool(annotations=READ)
    def list_documents() -> list[dict]:
        """List documents open in this backend. Live and background sessions are independent."""
        return call("list_documents")

    @server.tool(annotations=WRITE)
    def new_document(name: str, label: str | None = None) -> dict:
        """Create an unsaved document with a unique internal name; no file is written."""
        return call("new_document", name=name, label=label)

    @server.tool(annotations=WRITE)
    def open_document(path: str) -> dict:
        """Open a trusted FCStd file inside the CAD workspace, preserving its bytes until saved."""
        return call("open_document", path=path)

    @server.tool(annotations=READ)
    def inspect_document(document: str) -> dict:
        """Read the feature tree, validity, bounds in mm, volume in mm^3 and current revision."""
        return call("inspect_document", document=document)

    @server.tool(annotations=READ)
    def inspect_object(document: str, object_name: str) -> dict:
        """Read an object's type, parameters, dependencies, constraints and shape measurements."""
        return call("inspect_object", document=document, object_name=object_name)

    @server.tool(annotations=READ)
    def inspect_assembly(document: str, assembly: str) -> dict:
        """Read native assembly components, grounding, local joint frames, positions and limits.

        Use create_assembly/add_component/ground_component/create_joint to assemble solids.
        Revolute joints rotate about local +Z in degrees; sliders translate along +Z in mm.
        Use set_joint_positions for one or several coordinated absolute joint coordinates.
        Returned angles wrap to [-180, 180]. Positioning does not check interference or dynamics.
        """
        return call("inspect_assembly", document=document, assembly=assembly)

    @server.tool(annotations=READ)
    def check_interference(
        document: str,
        objects: Annotated[list[str], Field(min_length=2, max_length=50)],
        clearance: Annotated[float, Field(ge=0)] = 0,
        volume_tolerance: Annotated[float, Field(ge=0)] = 1e-6,
    ) -> dict:
        """Check selected BREP solids for overlap, contact and insufficient clearance in mm.

        Returns flagged pairs, overlap volumes and category counts. Contact does not imply
        positive-volume interference. Clear pairs can be rejected using bounding-box distance.
        """
        return call(
            "check_interference",
            document=document,
            objects=objects,
            clearance=clearance,
            volume_tolerance=volume_tolerance,
        )

    @server.tool(annotations=READ)
    def sample_motion(
        document: str,
        assembly: str,
        joint: str,
        start: float,
        end: float,
        steps: Annotated[int, Field(ge=2, le=101)],
        objects: Annotated[list[str], Field(min_length=2, max_length=50)],
        clearance: Annotated[float, Field(ge=0)] = 0,
        volume_tolerance: Annotated[float, Field(ge=0)] = 1e-6,
    ) -> dict:
        """Sample a driven joint range and check interference/clearance on a hidden model copy.

        Persisted affine joint couplings are honored. Source pose and undo history are preserved.
        Limited to 5,000 pair-pose checks. Discrete samples do not prove continuous collision-free travel.
        """
        return call(
            "sample_motion",
            document=document,
            assembly=assembly,
            joint=joint,
            start=start,
            end=end,
            steps=steps,
            objects=objects,
            clearance=clearance,
            volume_tolerance=volume_tolerance,
        )

    @server.tool(annotations=READ)
    def inspect_sketch(document: str, object_name: str) -> dict:
        """Read sketch-local geometry, zero-based geometry/constraint indices, datum names/values and solver state.

        Rectangles expose their width, height and origin dimensions. Geometry coordinates are local
        XY in mm; use the sketch Placement for its document plane. Native arc/Angle parameters are
        radians; datum strings include units. Use returned constraint indices with set_datum.
        """
        return call("inspect_sketch", document=document, object_name=object_name)

    @server.tool(annotations=READ)
    def inspect_topology(
        document: str,
        object_name: str,
        kind: Literal["edges", "faces", "vertices"] = "edges",
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=500)] = 100,
    ) -> dict:
        """Read numbered edges/faces/vertices, measurements, positions, curve/surface types and revision.

        Page through large shapes using next_offset. EdgeN/FaceN names refer to this exact shape;
        inspect again after geometry changes before using those names in a feature or measurement.
        Mesh objects require explicit mesh_to_solid conversion before BREP topology inspection.
        """
        return call(
            "inspect_topology",
            document=document,
            object_name=object_name,
            kind=kind,
            offset=offset,
            limit=limit,
        )

    @server.tool(annotations=READ)
    def measure_distance(
        document: str,
        object_a: str,
        object_b: str,
        subelement_a: str | None = None,
        subelement_b: str | None = None,
    ) -> dict:
        """Measure minimum BREP distance in mm between two objects or their EdgeN/FaceN/VertexN parts.

        Returns nearest points. Overlap, containment or touching may return zero; this is not a
        collision, wall-thickness or assembly-clearance certification. Meshes need solid conversion.
        """
        return call(
            "measure_distance",
            document=document,
            object_a=object_a,
            object_b=object_b,
            subelement_a=subelement_a,
            subelement_b=subelement_b,
        )

    @server.tool(annotations=WRITE)
    def import_model(
        document: str, path: str, name: str, expected_revision: str | None = None
    ) -> dict:
        """Import STEP/STP or BREP as one shape, or STL as a mesh, into an existing document.

        Workspace-confined, source-preserving and undoable. Geometry is a static snapshot; this
        does not reconstruct source design history, assembly structure or colors. STEP uses native
        unit conversion; STL/BREP coordinates are interpreted in mm. Closed meshes can be converted
        using the mesh_to_solid operation. For atomic import-plus-edit, use apply_operations.
        """
        return call(
            "import_model",
            document=document,
            path=path,
            name=name,
            expected_revision=expected_revision,
        )

    @server.tool(annotations=EDIT)
    def apply_operations(
        document: str,
        operations: Annotated[list[Edit], Field(min_length=1, max_length=100)],
        ctx: Context,
        expected_revision: str | None = None,
    ) -> dict:
        """Apply one undoable transaction; rollback the whole batch on errors or invalid geometry.

        Supports primitives/helices, dimensions, placements, booleans, bodies, XY sketches (lines/circles/arcs/rectangles),
        sketch constraints and datums, pads, pockets, file import, closed-mesh solid conversion,
        native Part fillets/chamfers, revolutions, native link-array linear/circular patterns,
        pattern updates, named numeric parameters, arithmetic expressions, native lofts/mirrors/sweeps
        and deletion without dependents. Expressions use same-document numeric references,
        units, pi and arithmetic only; remove one explicitly before assigning its driven value.
        Lofts use ordered top-level single-wire profiles; mirrors return only reflected geometry.
        Sweeps use ordered single-wire sections and a single-wire spine or inspected path_edges;
        position/rotate profiles before sweeping. Surface, Frenet and corner controls are explicit.
        Patterns include the original, retain
        separate solids, link native source dimensions and sample its placement on creation/update.
        Pattern steps/axes/centers use document coordinates before any pattern-object Placement.
        Sketch placement is edited separately. All numeric lengths are mm and rotations degrees.
        Constraint args follow FreeCAD's Sketcher.Constraint signature; Angle constraint values
        are radians. Use explicit 'deg' units with set_datum. Names refer to internal object names.
        """
        report_stage(ctx, 0, "CAD batch queued for native dispatch")
        anyio.from_thread.check_cancelled()
        report_stage(
            ctx, 1, "Dispatching CAD batch; transport cancellation cannot stop the native kernel"
        )
        anyio.from_thread.check_cancelled()
        try:
            result = call(
                "apply_operations",
                document=document,
                operations=[op.model_dump(mode="json", exclude_none=True) for op in operations],
                expected_revision=expected_revision,
            )
        except Exception:
            report_stage(
                ctx, 2, "Native request failed; inspect the receipt and model before another write"
            )
            raise
        report_stage(ctx, 2, "Native CAD reply received")
        return {
            **result,
            "execution": {
                "state": "reply_received",
                "phases": ["queued", "dispatch", "reply"],
                "native_stop_acknowledged": False,
            },
        }

    @server.tool(annotations=EDIT)
    def undo_document(document: str, expected_revision: str | None = None) -> dict:
        """Undo the most recent FreeCAD transaction, including a recent manual edit in live mode."""
        return call("undo_document", document=document, expected_revision=expected_revision)

    @server.tool(annotations=EDIT)
    def save_document(document: str, path: str, overwrite: bool = False) -> dict:
        """Save FCStd in the workspace; overwrites require true and create a byte-preserving backup."""
        return call("save_document", document=document, path=path, overwrite=overwrite)

    @server.tool(annotations=EDIT)
    def export_model(document: str, objects: list[str], path: str, overwrite: bool = False) -> dict:
        """Export named final objects to STEP, STL or BREP; preserve a backup on explicit overwrite."""
        return call(
            "export_model", document=document, objects=objects, path=path, overwrite=overwrite
        )

    @server.tool(annotations=READ)
    def get_selection() -> list[dict]:
        """Read selected objects and faces/edges in the live GUI. Unavailable in background mode."""
        return call("get_selection")

    @server.tool(annotations=WRITE)
    def set_view(
        document: str,
        orientation: Literal[
            "isometric", "top", "bottom", "front", "rear", "left", "right"
        ] = "isometric",
        fit_all: bool = True,
    ) -> dict:
        """Set a standard live viewport orientation and optionally fit all visible geometry.

        Use before capture_view to inspect a specific side. Live GUI only; no model geometry changes.
        """
        return call("set_view", document=document, orientation=orientation, fit_all=fit_all)

    @server.tool(annotations=WRITE, structured_output=False)
    def capture_view(document: str, width: int = 1200, height: int = 900) -> ImageContent:
        """Capture the live viewport as an image and save a PNG in the CAD workspace (64–2048 px).

        Requires the live GUI. Background modeling has no viewport.
        """
        result = call("capture_view", document=document, width=width, height=height)
        return ImageContent(data=result["data"], mime_type="image/png")

    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--mode", choices=["live", "headless"], required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--state-file", type=Path)
    parser.add_argument("--freecad-cmd")
    parser.add_argument("--guidance-snapshot", type=Path)
    parser.add_argument("--modern-discovery", action="store_true")
    parser.add_argument("--resource-registry", type=Path)
    parser.add_argument(
        "--framework-backend", action="store_true", help="Expose app workflow guidance"
    )
    parser.add_argument(
        "--extensions",
        action="append",
        type=Path,
        help="Trusted installed extension directory; repeatable, headless or app-host metadata",
    )
    args = parser.parse_args()
    client = (
        HeadlessClient(args.workspace, args.freecad_cmd, extension_dirs=args.extensions)
        if args.mode == "headless"
        else LiveClient(args.state_file or args.workspace / ".codex-freecad-live.json")
    )
    if args.mode == "live" and args.extensions and not args.framework_backend:
        parser.error("Configure live extension directories in the generated FreeCAD startup macro")
    from .process_lifetime import ProcessSlots, process_lifetime, run_stdio
    from .resource_ownership import resource_session

    slots = (
        nullcontext()
        if args.framework_backend
        else ProcessSlots(args.workspace / ".runtime/frontends")
    )
    with slots, process_lifetime(stdio=True, limit=8), resource_session(args.resource_registry):
        run_stdio(
            create_server(
                client,
                framework_backend=args.framework_backend,
                framework_extensions=args.extensions or [],
                guidance_snapshot=args.guidance_snapshot,
                modern_discovery=args.modern_discovery,
            )
        )


if __name__ == "__main__":
    main()
