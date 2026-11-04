"""Historical evidence must not consume the live connection admission pool."""

import json
import threading
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from test_metadata_history import Ledger, fill, snapshot

from codex_freecad import generation_journal, native, offline_session, resource_ownership
from codex_freecad import metadata_history as history


def owner():
    return SimpleNamespace(
        owner_id="f" * 32,
        ledger=Ledger(),
        identity=SimpleNamespace(model_dump=lambda **kwargs: {"pid": 123}),
    )


def test_full_unarchivable_generation_history_does_not_block_new_owner(tmp_path, monkeypatch):
    legacy = history.prepare_history(tmp_path)
    fill(legacy)
    original = snapshot(legacy)
    journal = generation_journal.GenerationJournal(owner(), tmp_path)
    monkeypatch.setattr(journal, "sample", lambda: journal.path.write_bytes(b'{"new":"active"}'))
    journal.start()
    journal.close("closed")
    assert journal.path.is_relative_to(tmp_path / "frontend-history-v2")
    assert snapshot(legacy) == original
    assert len(list((legacy / "process-generations").glob("*.json"))) == 256
    assert len(list((legacy / "native-sessions").glob("*.json"))) == 256


def test_full_unarchivable_session_history_does_not_block_new_owner(tmp_path, monkeypatch):
    import codex_freecad.metadata_registry as registry

    legacy = history.prepare_history(tmp_path)
    fill(legacy)
    original = snapshot(legacy)

    @contextmanager
    def no_root(*args, **kwargs):
        yield

    @contextmanager
    def resource(*args, **kwargs):
        yield owner()

    @contextmanager
    def service(*args, **kwargs):
        yield

    monkeypatch.setattr(offline_session, "root_lifetime", no_root)
    monkeypatch.setattr(resource_ownership, "resource_session", resource)
    monkeypatch.setattr(registry, "managed_service", service)
    client = SimpleNamespace(
        mode="headless",
        generation="b" * 32,
        uncertain=False,
        native_admitted=False,
        validated=False,
        memory_policy_uncertain=False,
        lock=threading.Lock(),
        receipt_summary=lambda: {"state": "clear", "unresolved": 0},
        close=lambda: None,
    )
    with native.native_session(client, tmp_path, tmp_path / "registry"):
        pass
    records = list((tmp_path / "frontend-history-v2/native-sessions").rglob("*.json"))
    assert len(records) == 1
    assert json.loads(records[0].read_bytes())["state"] == "closed"
    assert snapshot(legacy) == original


def test_generation_lookup_reads_indexed_and_both_legacy_layouts(tmp_path):
    from test_metadata_history import pair

    first, original = pair(tmp_path, 1)
    legacy = history.prepare_history(tmp_path)
    second, prior = pair(legacy, 2)
    new_owner = "f" * 32
    path = history.reserve_history_record(tmp_path, "process-generations", new_owner)
    current = {"owner_id": new_owner, "inventory": "uncertain"}
    path.write_text(json.dumps(current))
    assert history.read_generation(tmp_path, first["owner_id"]) == original
    assert history.read_generation(tmp_path, second["owner_id"]) == prior
    assert history.read_generation(tmp_path, new_owner) == current
    assert history.read_generation(tmp_path, "e" * 32) is None
    duplicate = legacy / "process-generations" / path.name
    duplicate.write_text(json.dumps(current))
    before = snapshot(tmp_path)
    with pytest.raises(RuntimeError, match="Ambiguous"):
        history.read_generation(tmp_path, new_owner)
    assert snapshot(tmp_path) == before


def test_indexed_shard_does_not_reintroduce_historical_ceiling(tmp_path):
    root = history.prepare_indexed_history(tmp_path)
    folder = root / "process-generations" / "ff"
    history.ensure_private(folder)
    for number in range(256):
        (folder / ("ff" + f"{number:030x}" + ".json")).write_bytes(b'{"inventory":"uncertain"}')
    before = snapshot(root)
    path = history.reserve_history_record(tmp_path, "process-generations", "f" * 32)
    path.write_bytes(b'{"inventory":"active"}')
    assert len(list(folder.glob("*.json"))) == 257
    after = snapshot(root)
    assert all(after[key] == value for key, value in before.items())


@pytest.mark.parametrize("damage", ["uninitialized", "other-native-state", "boolean-schema"])
def test_indexed_layout_is_not_adopted_or_rebound(tmp_path, damage):
    if damage == "uninitialized":
        root = history.indexed_history_root(tmp_path)
        history.ensure_private(root)
        (root / "unknown.json").write_bytes(b"preserve")
    else:
        root = history.prepare_indexed_history(tmp_path)
        value = json.loads((root / "layout.json").read_bytes())
        value["schema_version" if damage == "boolean-schema" else "native_state_root"] = (
            True if damage == "boolean-schema" else str(tmp_path / "other")
        )
        (root / "layout.json").write_text(json.dumps(value))
    before = snapshot(root)
    with pytest.raises((ValueError, RuntimeError), match="adoption|binding differs"):
        history.reserve_history_record(tmp_path, "process-generations", "f" * 32)
    assert snapshot(root) == before


@pytest.mark.parametrize("owner_id", ["../escape", "", "F" * 32, "a" * 31])
def test_indexed_owner_lookup_rejects_invalid_keys_without_writes(tmp_path, owner_id):
    before = snapshot(tmp_path)
    with pytest.raises(ValueError, match="identity"):
        history.reserve_history_record(tmp_path, "process-generations", owner_id)
    assert snapshot(tmp_path) == before


def test_pending_legacy_archive_remains_a_barrier_to_new_storage(tmp_path):
    legacy = history.prepare_history(tmp_path)
    archive = legacy / "frontend-history-archive"
    history.ensure_private(archive)
    (archive / "index.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "state_root": str(legacy),
                "native_state_root": str(tmp_path),
                "retained_bytes": 0,
                "transactions": [{"id": "a" * 32, "state": "pending"}],
            }
        )
    )
    before = snapshot(tmp_path)
    with pytest.raises(RuntimeError, match="archive is unresolved"):
        history.reserve_history_record(tmp_path, "process-generations", "f" * 32)
    assert snapshot(tmp_path) == before


def test_reusing_owner_id_never_overwrites_original_record(tmp_path):
    path = history.reserve_history_record(tmp_path, "process-generations", "f" * 32)
    path.write_bytes(b'{"inventory":"uncertain"}')
    before = snapshot(tmp_path)
    with pytest.raises(RuntimeError, match="already exists"):
        history.reserve_history_record(tmp_path, "process-generations", "f" * 32)
    assert snapshot(tmp_path) == before
