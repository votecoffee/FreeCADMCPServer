"""Synthetic exited worker with real private pipe handles; never launch native CAD."""

import os
from types import SimpleNamespace

import pytest

import codex_freecad.client as transport
from codex_freecad.native_session import NativeClient
from codex_freecad.process_lifetime import ProcessSlots


@pytest.fixture
def pipe_worker(tmp_path, monkeypatch):
    monkeypatch.setattr(transport, "atexit", SimpleNamespace(register=lambda *args: None))
    events, raw = [], []

    def pipe(mode):
        read, write = os.pipe()
        selected, other = (write, read) if mode == "w" else (read, write)
        os.close(other)
        stream = os.fdopen(selected, mode, encoding="utf-8")
        raw.append(stream)
        return stream

    # A private file accepts the shutdown line; output streams are real EOF pipes.
    # No native process or live job is represented by this fixture's exited worker.
    incoming = (tmp_path / "stdin.txt").open("w", encoding="utf-8")
    raw.append(incoming)
    process = SimpleNamespace(
        stdin=incoming,
        stdout=pipe("r"),
        stderr=pipe("r"),
        identity={"resource_id": "synthetic-exited-worker"},
        poll=lambda: 0,
        wait=lambda **kwargs: 0,
        verify_drained=lambda: events.append("verified-drain"),
        close_owned_tree=lambda: events.append("tree-close"),
    )
    backend = transport.HeadlessClient(tmp_path / "models")
    backend.process = process
    owner = SimpleNamespace(close=lambda: events.append("owner-close"))
    backend.resource_owner, backend.owns_resource_owner = owner, True
    native = NativeClient(backend, backend.workspace, tmp_path / "state", mode="headless")
    native.native_slot.__enter__()
    native.native_admitted = True
    try:
        yield native, process, events
    finally:
        # Fixture-only release of synthetic capacity and raw private file handles.
        native.native_slot.__exit__()
        for stream in raw:
            stream.close()


def error_chain(error):
    seen = []
    while error is not None and error not in seen:
        seen.append(error)
        error = error.__context__
    return seen


class FailedClose:
    """A hashable file wrapper, matching the real transport stream contract."""

    def __init__(self, stream, close):
        self.stream, self.close = stream, close

    def __getattr__(self, name):
        return getattr(self.stream, name)


@pytest.mark.parametrize("failure", ["tree", "stdin", "stdout", "owner"])
def test_cleanup_failure_finishes_independent_pipes_and_retains_capacity(
    pipe_worker, failure, record_property
):
    native, process, events = pipe_worker
    backend = native.client
    original = OSError("Synthetic " + failure + " cleanup failure")

    def fail():
        events.append(failure + "-failure")
        raise original

    if failure == "tree":
        process.close_owned_tree = fail
    elif failure == "owner":
        backend.resource_owner.close = fail
    else:
        stream = getattr(process, failure)
        setattr(process, failure, FailedClose(stream, fail))
    error = None
    try:
        native.close()
    except BaseException as exc:
        error = exc
    observed = {name: getattr(process, name).closed for name in ("stdout", "stderr")}
    occupied = ProcessSlots.occupied(native.state / "native-pilot", limit=1)
    record_property("ready_pipe_state_after_error", observed)
    record_property("native_capacity_after_error", occupied)
    record_property("cleanup_events", events.copy())
    assert error is original
    assert occupied == 1 and native.native_admitted and not native.closed
    assert backend.process is process and backend.failed
    assert process.stderr.closed
    if failure != "stdout":
        assert process.stdout.closed
    assert "owner-close" in events or failure == "owner"
    prior_events = events.copy()
    with pytest.raises(OSError) as again:
        native.close()
    assert again.value is original and events == prior_events  # Observe, never replay cleanup.


def test_verified_release_still_closes_dead_pipes_if_claim_retirement_fails(pipe_worker):
    native, process, events = pipe_worker
    native.client.call = lambda method: []  # Synthetic saved-state inspection only.
    original = OSError("Synthetic native claim retirement failure")

    def fail():
        events.append("tree-failure")
        raise original

    process.close_owned_tree = fail
    with pytest.raises(OSError) as caught:
        native.release()
    assert caught.value is original
    assert events == ["verified-drain", "tree-failure"]
    assert process.stdout.closed and process.stderr.closed
    assert native.release_uncertain and native.native_admitted
    assert native.client.process is process
    assert ProcessSlots.occupied(native.state / "native-pilot", limit=1) == 1


def test_multiple_cleanup_failures_keep_the_original_error_chain(pipe_worker):
    native, process, events = pipe_worker
    original, later = (
        OSError("Synthetic tree failure"),
        RuntimeError("Synthetic stdout close failure"),
    )

    def tree():
        raise original

    def close():
        raise later

    process.close_owned_tree = tree
    process.stdout = FailedClose(process.stdout, close)
    with pytest.raises(RuntimeError) as caught:
        native.close()
    assert original in error_chain(caught.value) and caught.value is later
    assert process.stderr.closed and "owner-close" in events
    assert native.native_admitted and not native.closed


def test_successful_close_returns_capacity_after_all_handles_close(pipe_worker):
    native, process, events = pipe_worker
    native.close()
    assert process.stdin.closed and process.stdout.closed and process.stderr.closed
    assert events == ["tree-close", "owner-close"]
    assert native.closed and not native.native_admitted
    with ProcessSlots(native.state / "native-pilot", limit=1):
        pass


@pytest.mark.parametrize("phase", ["poll", "wait"])
def test_exit_observation_failure_cannot_skip_tree_pipes_or_owner_cleanup(pipe_worker, phase):
    native, process, events = pipe_worker
    original = OSError("Synthetic exit observation failure")

    def fail(*args, **kwargs):
        raise original

    process.poll = fail if phase == "poll" else lambda: None
    if phase == "wait":
        process.wait = fail
        process.terminate = lambda: events.append("existing-owned-terminate-fallback")
    with pytest.raises(OSError) as caught:
        native.close()
    assert caught.value is original
    assert "tree-close" in events and "owner-close" in events
    assert process.stdin.closed and process.stdout.closed and process.stderr.closed
    assert native.native_admitted and not native.closed
