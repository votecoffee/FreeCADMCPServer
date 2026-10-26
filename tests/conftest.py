"""Native tests must never publish resource records into the user's manager registry."""

import sys
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def release_test_metadata_pins(tmp_path):
    """Release only test-owned handles before pytest removes its own temporary tree."""
    yield
    from codex_freecad import private_directories

    with private_directories._mutex:
        for path in list(private_directories._pins):
            if Path(path).is_relative_to(tmp_path):
                private_directories._pins.pop(path).close()


@pytest.fixture(autouse=True)
def isolated_native_resource_owner(request, tmp_path):
    if request.node.get_closest_marker("native") is None:
        yield
        return
    if sys.platform != "win32":
        pytest.skip("Managed native process acceptance currently targets Windows")
    pytest.importorskip("universal_tools.resources")
    from codex_freecad.resource_ownership import resource_session

    with resource_session(tmp_path / "management-registry"):
        yield
