"""Focused saved-state and graceful release contracts; no user/native session."""

from pathlib import Path

import pytest

from codex_freecad import __package_version__
from codex_freecad.native_session import NativeClient, NativePolicyError, digest
from codex_freecad.process_lifetime import ProcessSlots


class Backend:
    def __init__(self):
        self.snapshots = []
        self.released = 0
        self.calls = []
        self.revision = "saved"
        self.fail_release = False

    def call(self, method, **params):
        self.calls.append(method)
        if method == "status":
            return {"plugin_package_version": __package_version__, "mode": "headless"}
        if method == "release_snapshot":
            return self.snapshots
        if method == "inspect_document":
            return {"name": "Demo", "revision": self.revision}
        if method == "save_document":
            target = Path(params["path"])
            target.write_bytes(b"synthetic saved document")
            snapshot = {
                "name": "Demo",
                "label": "Demo",
                "file": str(target),
                "revision": self.revision,
            }
            self.snapshots = [snapshot]
            return {"saved_document": snapshot}
        return {}

    def release(self):
        if self.fail_release:
            raise OSError("synthetic unresolved member")
        self.released += 1

    def resource_status(self):
        return {"verified_drain": {"active": 0}}

    def close(self):
        pass


@pytest.fixture
def client(tmp_path):
    c = NativeClient(Backend(), tmp_path / "models", tmp_path / "state", mode="headless")
    yield c
    # Fixture-only teardown of synthetic locks; never reconcile an unknown native worker.
    c.release_uncertain = False
    c.close()


def save(c):
    c.call("inspect_document", document="Demo")
    target = c.workspace.root / "demo.FCStd"
    c.review_target(target)
    c.call("save_document", document="Demo", path=str(target))
    return target


def test_no_start_and_empty_worker_release_then_reuse(client):
    assert client.release()["native_started"] is False
    assert not client.client.calls
    client.call("status")
    assert client.release()["metadata_usable"]
    assert not client.native_admitted and not client.closed
    assert client.ever_validated  # Releasing a worker never relabels the generation metadata-only.
    assert ProcessSlots.occupied(client.state / "native-pilot", limit=1) == 0
    client.call("status")
    assert client.native_admitted


@pytest.mark.parametrize("change", ["unsaved", "revision", "file", "label"])
def test_dirty_or_changed_documents_keep_worker_and_capacity(client, change):
    target = save(client)
    if change == "unsaved":
        client.saved_documents.clear()
    elif change == "revision":
        client.client.snapshots = [{**client.client.snapshots[0], "revision": "manual edit"}]
    elif change == "label":
        client.client.snapshots = [{**client.client.snapshots[0], "label": "new label"}]
    else:
        target.write_bytes(b"external change")
    with pytest.raises(NativePolicyError, match="Save every"):
        client.release()
    assert client.native_admitted and client.client.released == 0


def test_acknowledged_save_allows_release_and_preserves_bytes(client):
    target = save(client)
    before = digest(target)
    result = client.release()
    assert result["released"] and digest(target) == before
    assert client.client.released == 1
    assert client.receipt_summary()["state"] == "clear"


def test_busy_uncertain_or_failed_drain_cannot_release_admission(client):
    with client.lock:
        with pytest.raises(NativePolicyError, match="active"):
            client.release()
    client.call("status")
    client.uncertain = True
    with pytest.raises(NativePolicyError, match="uncertain"):
        client.release()
    client.uncertain = False
    client.client.fail_release = True
    with pytest.raises(OSError, match="unresolved member"):
        client.release()
    assert client.native_admitted and client.release_uncertain
    with pytest.raises(NativePolicyError, match="uncertain"):
        client.call("status")
    with pytest.raises(NativePolicyError, match="uncertain"):
        client.close()


def test_live_release_only_detaches(client):
    client.mode = "live"
    client.native_slot.__enter__()
    client.native_admitted = True
    client.release()
    assert client.client.released == 0
    assert "release_snapshot" not in client.client.calls


@pytest.mark.parametrize("failure", [None, "timeout", "membership", "readers"])
def test_transport_release_never_escalates_or_drops_unverified_handles(tmp_path, failure):
    import io
    import subprocess

    from codex_freecad.client import HeadlessClient
    from codex_freecad.engine import CadError

    class Process:
        def __init__(self):
            self.stdin, self.stdout, self.stderr = io.StringIO(), io.StringIO(), io.StringIO()
            self.identity = {"resource_id": "synthetic-original"}
            self.closed = False

        def wait(self, timeout):
            if failure == "timeout":
                raise subprocess.TimeoutExpired("synthetic", timeout)
            return 0

        def verify_drained(self):
            if failure == "membership":
                raise OSError("unverified helper")

        def close_owned_tree(self):
            self.closed = True

    class Reader:
        def join(self, timeout):
            pass

        def is_alive(self):
            return failure == "readers"

    c = HeadlessClient(tmp_path)
    process = Process()
    c.process = process
    c.readers = [(Reader(), process.stdout)]
    try:
        if failure:
            with pytest.raises((OSError, subprocess.TimeoutExpired, CadError)):
                c.release()
            assert c.process is process and c.failed and not process.closed
        else:
            c.release()
            assert c.process is None and not c.failed and process.closed
    finally:
        c.process = None  # Synthetic fixture teardown only; no real worker.


def test_restore_uses_the_frontends_original_memory_reservation(monkeypatch):
    from codex_freecad import process_lifetime as p

    calls = []
    monkeypatch.setattr(p, "_metadata_memory", True)
    monkeypatch.setattr(p, "_metadata_memory_limit", 96 * 1024**2)
    monkeypatch.setattr(p, "_set_metadata_memory", calls.append)
    p.admit_native_memory()
    p.restore_metadata_memory_budget()
    assert calls == [None, 96 * 1024**2] and p._metadata_memory
