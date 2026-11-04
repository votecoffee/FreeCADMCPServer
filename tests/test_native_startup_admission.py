"""Known pre-spawn failure must not reserve native capacity until disconnect."""

import pytest

from codex_freecad.client import HeadlessClient
from codex_freecad.engine import CadError
from codex_freecad.native_session import NativeClient
from codex_freecad.process_lifetime import ProcessSlots


def test_missing_native_executable_does_not_strand_the_shared_slot(tmp_path):
    backend = HeadlessClient(tmp_path / "models", freecad_cmd=tmp_path / "missing-FreeCADCmd.exe")
    client = NativeClient(backend, backend.workspace, tmp_path / "state", mode="headless")
    try:
        with pytest.raises(CadError):
            client.call("status")
        assert backend.process is None and not backend.readers
        assert ProcessSlots.occupied(client.state / "native-pilot", limit=1) == 0
        assert not client.native_admitted and not client.uncertain
        assert not client.lock.locked() and not backend.lock.locked()
        assert client.review_target("Later.FCStd")["native_opened"] is False
    finally:
        client.close()


@pytest.mark.parametrize("failure", ["changed-executable", "prepare-worker"])
def test_other_proven_pre_spawn_refusals_return_capacity(tmp_path, monkeypatch, failure):
    import codex_freecad.client as transport

    executable = tmp_path / "FreeCADCmd.exe"
    executable.write_bytes(b"synthetic executable, never run")
    backend = HeadlessClient(
        tmp_path / "models",
        freecad_cmd=executable,
        executable_sha256="0" * 64 if failure == "changed-executable" else None,
    )
    if failure == "prepare-worker":

        def refuse(*args):
            raise PermissionError("synthetic bootstrap refusal")

        monkeypatch.setattr(transport, "prepare_worker", refuse)
    client = NativeClient(backend, backend.workspace, tmp_path / "state", mode="headless")
    try:
        with pytest.raises(CadError, match="before process creation"):
            client.call("status")
        assert not client.native_admitted and not client.uncertain
        assert backend.process is None and client.receipt_summary()["records"] == 0
        with ProcessSlots(client.state / "native-pilot", limit=1):
            pass  # A different caller can acquire the exact same shared slot.
    finally:
        client.close()


def test_unassessed_spawn_failure_is_not_reclassified_from_missing_process(tmp_path, monkeypatch):
    import codex_freecad.owned_process as owned
    import codex_freecad.resource_ownership as ownership

    executable = tmp_path / "FreeCADCmd.exe"
    executable.write_bytes(b"synthetic executable, never run")
    backend = HeadlessClient(tmp_path / "models", freecad_cmd=executable)
    monkeypatch.setattr(ownership, "api_owner", lambda *args: (object(), False))

    def uncertain(*args, **kwargs):
        raise OSError("synthetic unassessed spawn outcome")

    monkeypatch.setattr(owned, "spawn_owned", uncertain)
    client = NativeClient(backend, backend.workspace, tmp_path / "state", mode="headless")
    try:
        with pytest.raises(OSError, match="unassessed"):
            client.call("status")
        assert backend.process is None  # Absence is deliberately insufficient.
        assert client.native_admitted
        assert ProcessSlots.occupied(client.state / "native-pilot", limit=1) == 1
        assert not client.lock.locked() and not backend.lock.locked()
    finally:
        client.close()  # Synthetic fixture only; no process creation was attempted.


def test_failed_memory_restore_keeps_admission_and_blocks_further_dispatch(tmp_path, monkeypatch):
    def uncertain():
        raise OSError("synthetic memory policy readback failure")

    monkeypatch.setattr("codex_freecad.process_lifetime.restore_metadata_memory_budget", uncertain)
    backend = HeadlessClient(tmp_path / "models", freecad_cmd=tmp_path / "missing.exe")
    client = NativeClient(backend, backend.workspace, tmp_path / "state", mode="headless")
    try:
        with pytest.raises(OSError, match="readback"):
            client.call("status")
        assert client.memory_policy_uncertain and client.uncertain and client.native_admitted
        assert ProcessSlots.occupied(client.state / "native-pilot", limit=1) == 1
        with pytest.raises(CadError, match="uncertain"):
            client.call("status")
        assert not client.lock.locked() and not backend.lock.locked()
    finally:
        client.close()  # Synthetic pre-spawn fixture only.


@pytest.mark.parametrize(
    "outcome", ["eventual-natural-exit", "still-active", "terminated", "query-failed"]
)
def test_owned_job_drain_waits_for_helpers_without_termination(monkeypatch, outcome):
    import ctypes
    from ctypes import wintypes as W
    from types import SimpleNamespace

    import codex_freecad.owned_process as owned

    class Accounting(ctypes.Structure):
        _fields_ = [
            ("user", ctypes.c_longlong),
            ("kernel", ctypes.c_longlong),
            ("pu", ctypes.c_longlong),
            ("pk", ctypes.c_longlong),
            ("faults", W.DWORD),
            ("total", W.DWORD),
            ("active", W.DWORD),
            ("terminated", W.DWORD),
        ]

    calls = []

    def query(job, kind, output, size, returned):
        assert job == 77 and kind == 1
        calls.append(job)
        if outcome == "query-failed":
            return False
        row = ctypes.cast(output, ctypes.POINTER(Accounting)).contents
        row.total = 2
        row.active = 1 if len(calls) == 1 or outcome == "still-active" else 0
        row.terminated = int(outcome == "terminated")
        return True

    monkeypatch.setattr(owned, "_creation_time", lambda *args: 123)
    api = SimpleNamespace(QueryInformationJobObject=query)
    original = SimpleNamespace(pid=42, _handle=99, poll=lambda: 0)
    process = owned.OwnedProcess(original, api=api, job=77, creation=123)
    if outcome == "eventual-natural-exit":
        process.verify_drained(timeout=0.2)
        assert len(calls) >= 2 and process.identity["verified_drain"]["active"] == 0
        assert process.identity["drain_observations"][0]["active"] == 1
    else:
        with pytest.raises(OSError):
            process.verify_drained(timeout=0)
        assert "verified_drain" not in process.identity
    assert process.job == 77  # Observation never closes/terminates a live job.
