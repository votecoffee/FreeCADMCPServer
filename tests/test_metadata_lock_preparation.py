"""Framework lock preparation through actual app adapters; private files only."""

import errno
import os
import time
from pathlib import Path

import pytest
from universal_tools.instance_lock import InstanceLock
from universal_tools.management import private_directory

from codex_freecad.metadata_registry import AppResourceLedger, _gate
from codex_freecad.resource_ownership import create_owner


@pytest.mark.parametrize("surface", ["publication", "ledger"])
@pytest.mark.parametrize("phase", ["stat", "write", "flush", "seek"])
def test_failed_app_lock_preparation_closes_handle_before_returning(
    tmp_path, monkeypatch, record_property, surface, phase
):
    private_directory(tmp_path)
    if surface == "publication":
        gate = _gate(tmp_path)
        path = tmp_path / "freecad-metadata-publication.lock"

        def operation():
            return gate.operation(time.monotonic() + 5)

    else:
        ledger = AppResourceLedger(tmp_path)
        path = ledger.directory / "ledger.lock"
        operation = ledger._locked
    original_open, original_stat, original_acquire = Path.open, Path.stat, InstanceLock._acquire
    failure = OSError(errno.EIO, "Synthetic app lock preparation failure")
    streams, acquired, bodies = [], [], []

    class PreparedFile:
        def __init__(self, stream):
            self.stream, self.close_calls = stream, 0

        def __getattr__(self, name):
            return getattr(self.stream, name)

        def write(self, data):
            if phase == "write":
                raise failure
            return self.stream.write(data)

        def flush(self):
            if phase == "flush":
                raise failure
            return self.stream.flush()

        def seek(self, offset):
            if phase == "seek":
                raise failure
            return self.stream.seek(offset)

        def close(self):
            self.close_calls += 1
            self.stream.close()

    def opened(target, *args, **kwargs):
        stream = original_open(target, *args, **kwargs)
        if target == path:
            stream = PreparedFile(stream)
            streams.append(stream)
        return stream

    def stat(target, *args, **kwargs):
        if target == path and streams and phase == "stat":
            raise failure
        return original_stat(target, *args, **kwargs)

    def acquire(lock):
        if lock.path == path:
            acquired.append(lock)
        return original_acquire(lock)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(Path, "open", opened)
            patch.setattr(Path, "stat", stat)
            patch.setattr(InstanceLock, "_acquire", acquire)
            with pytest.raises(OSError) as caught, operation():
                bodies.append("must not execute")
            assert caught.value is failure and not acquired and not bodies
            assert len(streams) == 1
            record_property("closed_before_error_returned", streams[0].closed)
            record_property("close_calls", streams[0].close_calls)
            assert streams[0].closed and streams[0].close_calls == 1
        # Retain the original exception/traceback while a useful explicit operation
        # reuses the exact same app admission path and ordinary Windows file.
        moved = path.with_name("released-prepare-error.lock")
        path.rename(moved)
        moved.rename(path)
        with operation():
            bodies.append("useful metadata transaction")
        assert bodies == ["useful metadata transaction"] and caught.value is failure
        record_property("same_app_admission_reused", True)
    finally:
        for stream in streams:
            stream.stream.close()  # Only this test's failed-control file, never a native claim.


def test_current_framework_owner_uses_private_metadata_ledger_without_native_launch(tmp_path):
    private_directory(tmp_path)
    owner = create_owner(tmp_path)
    try:
        assert isinstance(owner.ledger, AppResourceLedger)
        assert owner.identity.pid == os.getpid()
        assert owner.ledger.records() == []
    finally:
        owner.close()
