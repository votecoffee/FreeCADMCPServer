"""No-handle job refusal before process creation must return native admission."""

from types import SimpleNamespace

import pytest

import codex_freecad.owned_process as owned
import codex_freecad.resource_ownership as resources
from codex_freecad import __package_version__
from codex_freecad.client import HeadlessClient
from codex_freecad.engine import CadError
from codex_freecad.native_session import NativeClient
from codex_freecad.process_lifetime import ProcessSlots


@pytest.mark.parametrize("root_job_present", [True, False])
def test_no_job_handle_refusal_returns_capacity_before_native_claim(
    monkeypatch, tmp_path, root_job_present, record_property
):
    events = []

    class Claim:
        def __init__(self, owner):
            events.append("durable-native-reservation")

    api = SimpleNamespace(CreateJobObjectW=lambda *args: 0)
    monkeypatch.setattr(owned, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(owned, "_kernel", lambda: api)
    monkeypatch.setattr(owned, "_jobs", [1] if root_job_present else [])
    monkeypatch.setattr(
        owned, "subprocess", SimpleNamespace(Popen=lambda *a, **k: pytest.fail("Process created"))
    )
    monkeypatch.setattr(resources, "NativeClaim", Claim)
    backend = HeadlessClient(tmp_path / "models")
    monkeypatch.setattr(backend, "_prepare_start", lambda: ("never-run", tmp_path, None, {}, {}))
    client = NativeClient(backend, backend.workspace, tmp_path / "state", mode="headless")

    class UsefulBackend:
        def call(self, method, **params):
            events.append(method)
            if method == "status":
                return {"plugin_package_version": __package_version__, "mode": "headless"}
            assert method == "inspect_document"
            return {"name": "Synthetic", "revision": "inspected"}

        def close(self):
            pass

    peer = NativeClient(UsefulBackend(), backend.workspace, client.state, mode="headless")
    try:
        with pytest.raises((CadError, OSError)):
            client.call("status")
        occupied = ProcessSlots.occupied(client.state / "native-pilot", limit=1)
        record_property("native_slots_after_refusal", occupied)
        record_property("launch_events", events.copy())
        assert occupied == 0
        assert not client.native_admitted and not client.uncertain
        assert not client.lock.locked() and not backend.lock.locked()
        assert events == []  # No reservation, process creation or native request occurred.
        assert client.receipt_summary()["records"] == 0
        assert peer.call("inspect_document", document="Synthetic")["revision"] == "inspected"
        record_property("subsequent_useful_peer_inspection", True)
        assert events == ["status", "inspect_document"]
        assert ProcessSlots.occupied(client.state / "native-pilot", limit=1) == 1
    finally:
        client.close()
        peer.close()
    assert ProcessSlots.occupied(client.state / "native-pilot", limit=1) == 0


@pytest.mark.parametrize("failure", ["reservation", "popen"])
def test_unassessed_reservation_or_process_creation_keeps_admission(monkeypatch, tmp_path, failure):
    events = []

    class Claim:
        def __init__(self, owner):
            events.append("reserved")
            if failure == "reservation":
                raise OSError("Unassessed reservation publication")

        def failed(self, reason):
            events.append("barrier-retained")

    def popen(*args, **kwargs):
        events.append("creation-attempted")
        raise OSError("Unassessed process creation")

    api = SimpleNamespace(CloseHandle=lambda handle: events.append(("close", handle)) or True)
    monkeypatch.setattr(owned, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(owned, "_kernel", lambda: api)
    monkeypatch.setattr(owned, "_jobs", [1])
    monkeypatch.setattr(owned, "_make_job", lambda *args: 99)
    monkeypatch.setattr(owned, "subprocess", SimpleNamespace(Popen=popen))
    monkeypatch.setattr(resources, "NativeClaim", Claim)
    backend = HeadlessClient(tmp_path / "models")
    monkeypatch.setattr(backend, "_prepare_start", lambda: ("never-run", tmp_path, None, {}, {}))
    client = NativeClient(backend, backend.workspace, tmp_path / "state", mode="headless")
    try:
        with pytest.raises(OSError, match="Unassessed"):
            client.call("status")
        assert client.native_admitted
        assert ProcessSlots.occupied(client.state / "native-pilot", limit=1) == 1
        assert events[-1] == ("close", 99)
        if failure == "popen":
            assert events == ["reserved", "creation-attempted", "barrier-retained", ("close", 99)]
        else:
            assert events == ["reserved", ("close", 99)]
        assert not client.lock.locked() and not backend.lock.locked()
    finally:
        client.close()  # Synthetic fixture only; no original resource exists to reconcile.


def test_job_configuration_cleanup_error_is_not_a_proven_no_handle_refusal(monkeypatch, tmp_path):
    events = []
    api = SimpleNamespace(
        CreateJobObjectW=lambda *args: 99,
        SetInformationJobObject=lambda *args: False,
        CloseHandle=lambda handle: events.append(("unverified-close", handle)) or False,
    )
    monkeypatch.setattr(owned, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(owned, "_kernel", lambda: api)
    monkeypatch.setattr(owned, "_jobs", [1])
    # Even without a process, an unverified allocated-handle failure is not reclassified.
    monkeypatch.setattr(resources, "NativeClaim", lambda owner: None)
    backend = HeadlessClient(tmp_path / "models")
    monkeypatch.setattr(backend, "_prepare_start", lambda: ("never-run", tmp_path, None, {}, {}))
    client = NativeClient(backend, backend.workspace, tmp_path / "state", mode="headless")
    try:
        with pytest.raises(OSError, match="configure"):
            client.call("status")
        assert events == [("unverified-close", 99)]
        assert client.native_admitted
        assert ProcessSlots.occupied(client.state / "native-pilot", limit=1) == 1
        assert not client.lock.locked() and not backend.lock.locked()
    finally:
        client.close()  # Synthetic fixture only; no real job or native worker exists.
