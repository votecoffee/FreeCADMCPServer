"""Bounded native dispatch, inspected targets and durable non-replayable receipts."""

import hashlib
import json
import threading
import uuid
from pathlib import Path

from . import __package_version__
from .client import NativeStartupRefused
from .engine import CadError, Workspace
from .process_lifetime import ProcessSlots

READS = frozenset(
    {
        "status",
        "list_documents",
        "inspect_document",
        "inspect_object",
        "inspect_assembly",
        "inspect_sketch",
        "inspect_topology",
        "measure_distance",
        "check_interference",
        "sample_motion",
        "get_selection",
        "capture_view",
        "list_capabilities",
        "describe_capability",
        "run_query",
    }
)
WRITES = frozenset(
    {
        "new_document",
        "open_document",
        "import_model",
        "apply_operations",
        "undo_document",
        "save_document",
        "export_model",
        "set_view",
        "reload_extensions",
    }
)
IDLE_METADATA = frozenset({"status", "list_documents", "list_capabilities", "describe_capability"})
SUFFIXES = {".fcstd", ".step", ".stp", ".stl", ".brep"}


class NativeCapacityError(CadError):
    """Known pre-dispatch native admission refusal; safe to report to an MCP caller."""


class NativePolicyError(CadError):
    """Known pre-dispatch refusal; contains no unexpected backend exception details."""


def digest(path):
    if not path.exists():
        return "absent"
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class NativeClient:
    def __init__(self, client, workspace, state, *, mode, binding_check=None):
        self.client, self.mode = client, mode
        self.workspace = Workspace(workspace)
        self.state = Path(state)
        self.lock = threading.Lock()
        self.closed = False
        self.uncertain = False
        self.validated = False
        self.ever_validated = False
        self.binding_check = binding_check
        # Use the same shared-state slot as earlier releases, but acquire it only
        # before native dispatch. A metadata-only chat owns no native capacity.
        self.native_slot = ProcessSlots(self.state / "native-pilot", limit=1)
        self.native_admitted = False
        self.memory_policy_uncertain = False
        self.targets, self.revisions = {}, {}
        self.saved_documents = {}
        self.release_uncertain = False
        # Every connection has its own receipt generation; old uncertainty remains.
        self.generation = uuid.uuid4().hex
        self.journal = self.state / "native-receipts" / self.generation

    def receipt_summary(self):
        """Bounded journal evidence only; never open native work or infer health."""
        base = self.state / "native-receipts"
        total, unresolved = 0, 0
        try:
            if not base.exists():
                return {"state": "clear", "records": 0, "unresolved": 0}
            if (
                base.is_symlink()
                or getattr(base.stat(follow_symlinks=False), "st_file_attributes", 0) & 0x400
            ):
                raise ValueError("Linked receipt history")
            folders = 0
            for folder in base.iterdir():
                folders += 1
                if (
                    folders > 256
                    or not folder.is_dir()
                    or folder.is_symlink()
                    or getattr(folder.stat(follow_symlinks=False), "st_file_attributes", 0) & 0x400
                ):
                    raise ValueError("Receipt history bound or directory differs")
                for path in folder.glob("*.json"):
                    total += 1
                    if (
                        total > 256
                        or path.is_symlink()
                        or getattr(path.stat(follow_symlinks=False), "st_file_attributes", 0)
                        & 0x400
                    ):
                        raise ValueError("Receipt record bound or identity differs")
                    with path.open("rb") as stream:
                        raw = stream.read(256 * 1024 + 1)
                    if len(raw) > 256 * 1024:
                        raise ValueError("Receipt bytes exceed bound")
                    status = json.loads(raw)["state"]
                    if status not in {"dispatched", "uncertain", "reply-received"}:
                        raise ValueError("Unknown receipt state")
                    unresolved += status != "reply-received"
            return {
                "state": "blocked" if unresolved else "clear",
                "records": total,
                "unresolved": unresolved,
            }
        except (OSError, ValueError, KeyError, TypeError):
            return {"state": "unknown", "records": total, "unresolved": None}

    def review_target(self, path):
        if not self.lock.acquire(blocking=False):
            raise NativePolicyError("Native request capacity reached")
        try:
            if self.closed:
                raise NativePolicyError("Native session is closed")
            target = self._reviewed_path(path)
            observed = digest(target)
            self.targets[str(target)] = observed
            return {"path": str(target), "sha256": observed, "native_opened": False}
        finally:
            self.lock.release()

    def _reviewed_path(self, path):
        try:
            return self.workspace.path(path, SUFFIXES)
        except CadError as exc:
            raise NativePolicyError(str(exc)) from exc

    def _guards(self, method, params):
        if method in {"apply_operations", "import_model", "undo_document"}:
            if not params.get("expected_revision"):
                raise NativePolicyError(
                    "Inspect the document and pass expected_revision before editing"
                )
        if method in {"open_document", "save_document", "export_model"}:
            target = self._reviewed_path(params["path"])
            expected = self.targets.get(str(target))
            if expected is None or digest(target) != expected:
                raise NativePolicyError(
                    "Review this exact native target before opening, saving or exporting"
                )
            if method == "open_document":
                if expected == "absent":
                    raise NativePolicyError("FCStd source does not exist")
                params["expected_sha256"] = expected
            else:
                document = params["document"]
                revision = self.revisions.get(document)
                current = self.client.call("inspect_document", document=document)
                if not revision or revision != current["revision"]:
                    raise NativePolicyError(
                        "Inspect the current document before saving or exporting"
                    )
                params["expected_target_sha256"] = expected

    def call(self, method, **params):
        if method not in READS | WRITES:
            raise CadError("Unsupported native dispatch method")
        if not self.lock.acquire(blocking=False):
            raise NativePolicyError("Native request capacity reached; wait for the active request")
        receipt = None
        admitted_here = False
        try:
            if self.release_uncertain:
                raise NativePolicyError(
                    "Native release is uncertain; preserve the owning connection"
                )
            if self.memory_policy_uncertain:
                raise NativePolicyError(
                    "Native memory admission is uncertain; close this connection without replay"
                )
            if self.closed or (self.uncertain and method in WRITES):
                raise NativePolicyError(
                    "Native session closed or uncertain; preserve receipts and inspect"
                )
            if self.binding_check is not None:
                self.binding_check()
            if self.mode == "headless" and not self.native_admitted and method in IDLE_METADATA:
                describe_idle = getattr(self.client, "idle_metadata", None)
                if describe_idle is not None:
                    metadata = describe_idle(method, **params)
                    if metadata is not NotImplemented:
                        return metadata
            if method in WRITES:
                summary = self.receipt_summary()
                if summary["state"] == "blocked":
                    raise NativePolicyError(
                        "Unresolved native receipt; inspect original work without replay"
                    )
                if summary["state"] != "clear":
                    raise NativePolicyError(
                        "Native receipt history is invalid or unassessed; preserve and inspect before writing"
                    )
            if not self.validated:
                if not self.native_admitted:
                    try:
                        self.native_slot.__enter__()
                    except RuntimeError as exc:
                        raise NativeCapacityError(
                            "FreeCAD native capacity is busy in another connection; "
                            "save its work and close that owning connection before retrying"
                        ) from exc
                    from .process_lifetime import admit_native_memory

                    self.native_admitted = admitted_here = True
                    try:
                        admit_native_memory()
                    except BaseException:
                        self.memory_policy_uncertain = self.uncertain = True
                        raise
                status = self.client.call("status")
                if (
                    status.get("plugin_package_version") != __package_version__
                    or status.get("mode") != self.mode
                ):
                    raise CadError("Native backend differs from this reviewed package/mode")
                self.validated = self.ever_validated = True
            self._guards(method, params)
            if method in WRITES:
                from universal_tools.resources import durable_json

                self.journal.mkdir(parents=True, exist_ok=True)
                if len(list((self.state / "native-receipts").glob("*/*.json"))) >= 256:
                    raise NativePolicyError(
                        "Native receipt history full; preserve it before a new session"
                    )
                raw = json.dumps(params, sort_keys=True, ensure_ascii=True).encode()
                receipt = {
                    "request_id": uuid.uuid4().hex,
                    "method": method,
                    "arguments_sha256": hashlib.sha256(raw).hexdigest(),
                    "state": "dispatched",
                    "replay_allowed": False,
                    "target": params.get("path"),
                    "expected_revision": params.get("expected_revision"),
                    "expected_target_sha256": params.get(
                        "expected_target_sha256", params.get("expected_sha256")
                    ),
                }
                path = self.journal / (receipt["request_id"] + ".json")
                durable_json(path, receipt)
            result = self.client.call(method, **params)
            inspected = result.get("document") if isinstance(result, dict) else None
            if isinstance(inspected, dict) and inspected.get("revision"):
                self.revisions[inspected["name"]] = inspected["revision"]
            if isinstance(result, dict) and result.get("revision"):
                document = result.get("name") or params.get("document")
                if document:
                    self.revisions[document] = result["revision"]
            if receipt is not None:
                receipt = {**receipt, "state": "reply-received"}
                durable_json(path, receipt)
                if method in {"save_document", "export_model"}:
                    target = self.workspace.path(params["path"], SUFFIXES)
                    self.targets[str(target)] = digest(target)
                if method == "save_document" and isinstance(result, dict):
                    saved = result.get("saved_document")
                    if saved:
                        self.saved_documents[saved["name"]] = {
                            "snapshot": saved,
                            "sha256": self.targets[str(target)],
                        }
                if isinstance(result, dict):
                    result = {**result, "native_receipt": receipt}
            return result
        except BaseException as exc:
            if (
                isinstance(exc, NativeStartupRefused)
                and admitted_here
                and not self.validated
                and not self.memory_policy_uncertain
                and receipt is None
            ):
                # Positive adapter evidence, not PID absence or an exception string.
                # The adapter proved no process creation or mutation was reached.
                try:
                    from .process_lifetime import restore_metadata_memory_budget

                    restore_metadata_memory_budget()
                    self.native_slot.__exit__(None, None, None)
                except BaseException:
                    self.memory_policy_uncertain = self.uncertain = True
                    raise
                self.native_admitted = False
                raise NativePolicyError(
                    "Native startup refused before process creation; native capacity returned. "
                    "Review the executable/configuration before another attempt"
                ) from exc
            if receipt is not None:
                self.uncertain = True
                # Even a failed persistence after a native reply is uncertain.
                # A retained dispatched record also blocks inference of success.
                durable_json(path, {**receipt, "state": "uncertain"})
            raise
        finally:
            self.lock.release()

    def release(self):
        """Release owned idle RAM without disconnecting metadata or discarding work."""
        if not self.lock.acquire(blocking=False):
            raise NativePolicyError("Native operation still active; release refused")
        try:
            if (
                self.closed
                or self.release_uncertain
                or self.uncertain
                or self.memory_policy_uncertain
            ):
                raise NativePolicyError(
                    "Native session is closed or uncertain; preserve original work"
                )
            if self.receipt_summary()["state"] != "clear":
                raise NativePolicyError("Native receipts unresolved; release refused")
            if not self.native_admitted:
                return {"released": True, "native_started": False}
            if self.mode == "headless":
                for snapshot in self.client.call("release_snapshot"):
                    saved = self.saved_documents.get(snapshot["name"])
                    if (
                        not saved
                        or saved["snapshot"] != snapshot
                        or not snapshot["file"]
                        or digest(self._reviewed_path(snapshot["file"])) != saved["sha256"]
                    ):
                        raise NativePolicyError("Save every current document before native release")
            try:
                if self.mode == "headless":
                    self.client.release()
                else:
                    self.client.close()  # Attached GUI is detach-only; documents remain open.
                from .process_lifetime import restore_metadata_memory_budget

                restore_metadata_memory_budget()
                self.native_slot.__exit__(None, None, None)
            except BaseException:
                self.release_uncertain = True
                raise
            self.native_admitted = self.validated = False
            self.saved_documents.clear()
            self.revisions.clear()
            return {
                "released": True,
                "mode": self.mode,
                "metadata_usable": True,
                "resource": self.client.resource_status(),
            }
        finally:
            self.lock.release()

    def close(self):
        # SDK closes its lifespan after in-flight calls. Refuse a racing teardown
        # rather than acknowledge cancellation or drop a native operation.
        if not self.lock.acquire(blocking=False):
            raise CadError("Native operation still active; teardown is not acknowledged")
        try:
            if self.release_uncertain:
                raise NativePolicyError(
                    "Native drain uncertain; retain original ownership and receipts"
                )
            if not self.closed:
                self.client.close()
                # Never release capacity until owned-backend cleanup succeeds.
                self.native_slot.__exit__(None, None, None)
                self.native_admitted = False
                self.closed = True
        finally:
            self.lock.release()

    def resource_status(self):
        return {
            **self.client.resource_status(),
            "receipt_generation": self.generation,
            "uncertain": self.uncertain,
            "admission": "one active request; no waiting queue",
            "native_admitted": self.native_admitted,
            "memory_policy_uncertain": self.memory_policy_uncertain,
            "release_uncertain": self.release_uncertain,
        }
