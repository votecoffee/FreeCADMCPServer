"""The app's custom suspended launch must share admission with owner shutdown."""

import atexit
import threading

import pytest
from test_owned_process import setup_spawn

import codex_freecad.owned_process as owned
import codex_freecad.resource_ownership as resources
from codex_freecad.client import HeadlessClient


@pytest.mark.parametrize("close_path", ["session", "api-owner"])
def test_custom_native_resume_is_serialized_before_owner_shutdown(
    monkeypatch, tmp_path, close_path
):
    events, _, _ = setup_spawn(monkeypatch)
    bound, resume_allowed, close_started, close_finished = (threading.Event() for _ in range(4))

    class Owner:
        def close(self):
            events.append("owner-close-admission")
            raise ValueError("native recovery barrier retained")

    owner = Owner()
    monkeypatch.setattr(resources, "_owner", owner)
    monkeypatch.setattr(resources, "_references", [])
    original_bind = resources.NativeClaim.bind

    def bind(claim, process):
        original_bind(claim, process)
        bound.set()
        assert resume_allowed.wait(2)

    monkeypatch.setattr(resources.NativeClaim, "bind", bind)
    backend = HeadlessClient(tmp_path)
    backend.resource_owner, backend.owns_resource_owner = owner, True
    launches, errors = [], []

    def launch():
        try:
            launches.append(
                owned.spawn_owned(["synthetic-suspended-process"], resource_owner=owner)
            )
        except BaseException as exc:
            errors.append(exc)

    def close():
        close_started.set()
        try:
            if close_path == "session":
                resources.close_session()
            else:
                backend.close()
        except ValueError as exc:
            assert "barrier" in str(exc)
        finally:
            close_finished.set()

    launcher, closer = threading.Thread(target=launch), threading.Thread(target=close)
    launcher.start()
    assert bound.wait(2)
    closer.start()
    assert close_started.wait(2)
    try:
        closed_before_resume = close_finished.wait(0.1)
    finally:
        resume_allowed.set()
        launcher.join(2)
        closer.join(2)
        backend.owns_resource_owner = False  # Synthetic fixture cleanup only.
        atexit.unregister(backend.close)
        for process in launches:
            process.close_owned_tree()
    assert not errors and not launcher.is_alive() and not closer.is_alive()
    assert not closed_before_resume
    assert events.index("resume") < events.index("owner-close-admission")
