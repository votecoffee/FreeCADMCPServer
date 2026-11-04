"""One bounded lifecycle fixture: idle discovery, changing catalog, active continuity."""

import json

import pytest

from codex_freecad import __package_version__
from codex_freecad.client import HeadlessClient
from codex_freecad.engine import CadError
from codex_freecad.extension_runtime import Registry as NativeRegistry
from codex_freecad.native_session import NativeCapacityError, NativeClient
from codex_freecad.process_lifetime import ProcessSlots


def test_idle_metadata_does_not_acquire_native_and_active_catalog_stays_native(
    tmp_path, monkeypatch
):
    import codex_freecad.extension_runtime as extensions

    root = tmp_path / "builtin"
    folder = root / "demo"
    folder.mkdir(parents=True)
    manifest = {
        "id": "demo",
        "version": "1.0.0",
        "api_version": 1,
        "description": "Fixture",
        "ui": False,
        "capabilities": {
            "answer": {
                "kind": "query",
                "description": "First schema",
                "handler": "answer",
                "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
            }
        },
    }
    target = folder / "manifest.json"
    target.write_text(json.dumps(manifest), encoding="utf-8")
    (folder / "__init__.py").write_text(
        "def answer(engine, doc, args):\n    return {}\n", encoding="utf-8"
    )
    active = NativeRegistry(builtin=root)
    monkeypatch.setattr(
        extensions, "Registry", lambda *args, **kwargs: NativeRegistry(builtin=root)
    )
    backend = HeadlessClient(tmp_path / "models", extension_dirs=[])
    calls = []

    def native(method, **params):
        calls.append(method)
        if method == "status":
            return {
                "plugin_package_version": __package_version__,
                "mode": "headless",
                "backend_pid": 123,
                "documents": [{"name": "Existing"}],
            }
        if method == "describe_capability":
            return active.describe(params["capability"])
        if method == "inspect_document":
            return {"name": "Existing", "revision": "native-revision"}
        raise AssertionError(method)

    monkeypatch.setattr(backend, "call", native)
    client = NativeClient(backend, backend.workspace, tmp_path / "state", mode="headless")
    try:
        # Another connection owns native capacity; metadata must remain usable.
        with ProcessSlots(client.state / "native-pilot", limit=1):
            described = client.call("describe_capability", capability="demo.answer")
            assert described["description"] == "First schema"
            assert (
                client.call("list_capabilities")["catalog_revision"]
                == described["catalog_revision"]
            )
            status = client.call("status")
            assert status["backend_pid"] is None and status["freecad_version"] is None
            assert status["native_health"] == "not-assessed"
            assert client.call("list_documents") == []
        assert client.release() == {"released": True, "native_started": False}
        assert calls == [] and not client.native_admitted and not client.ever_validated
        assert ProcessSlots.occupied(client.state / "native-pilot", limit=1) == 0
        manifest["capabilities"]["answer"]["description"] = "Changed installed schema"
        target.write_text(json.dumps(manifest), encoding="utf-8")
        changed = client.call("describe_capability", capability="demo.answer")
        assert changed["catalog_revision"] != described["catalog_revision"]
        assert changed["description"] == "Changed installed schema"
        assert not calls and not client.native_admitted
        target.write_text("invalid json", encoding="utf-8")
        with pytest.raises(CadError):
            client.call("list_capabilities")
        assert not calls and not client.native_admitted and not client.lock.locked()
        target.write_text(json.dumps(manifest), encoding="utf-8")
        # A genuine native request owns the session; later discovery must use its
        # active catalog, even when installed files changed before a reload.
        client.call("inspect_document", document="Existing")
        native_description = client.call("describe_capability", capability="demo.answer")
        assert native_description["catalog_revision"] == described["catalog_revision"]
        assert client.call("status")["backend_pid"] == 123
        assert client.native_admitted and client.ever_validated
        assert ProcessSlots.occupied(client.state / "native-pilot", limit=1) == 1
    finally:
        client.close()
        active.active.close()
    assert ProcessSlots.occupied(client.state / "native-pilot", limit=1) == 0

    external = HeadlessClient(tmp_path / "external-models", extension_dirs=[root])
    extra = NativeClient(external, external.workspace, tmp_path / "external-state", mode="headless")
    try:
        with ProcessSlots(extra.state / "native-pilot", limit=1):
            with pytest.raises(NativeCapacityError):
                extra.call("describe_capability", capability="demo.answer")
        assert not extra.native_admitted  # External code stays in its native interpreter.
    finally:
        extra.close()
