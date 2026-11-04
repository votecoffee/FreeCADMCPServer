"""Bounded archival policy on disposable files; no MCP or CAD operations."""

import json
import os
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from codex_freecad import metadata_history as history

pytest.importorskip("universal_tools.resources")


class Ledger:
    def __init__(self):
        self.depth = 0
        self.observed = "absent"
        self.values = []
        self.driver = SimpleNamespace(state=self.state)

    def state(self, identity):
        assert self.depth == 1
        return self.observed

    @contextmanager
    def _locked(self):
        assert self.depth == 0
        self.depth = 1
        try:
            yield
        finally:
            self.depth = 0

    def records(self):
        assert self.depth == 1
        return [SimpleNamespace(model_dump=lambda row=row, **k: row) for row in self.values]


def pair(state, number=1, *, marker=False):
    owner_id = f"{number:032x}"
    identity = {
        "host_id": "a" * 64,
        "pid": 12000 + number,
        "created": str(100 + number),
        "executable": os.path.normcase("C:/fixture/pythonw.exe"),
    }
    native = {
        "profile": "direct-standalone-native",
        "version": "26.1024.101538",
        "owner_id": owner_id,
        "owner": identity,
        "mode": "headless",
        "receipt_generation": f"{number + 10000:032x}",
        "state": "closed",
    }
    if marker:
        native["version"] = "26.1028.1"
        native["metadata_final"] = {
            "policy": 1,
            "native_validated": False,
            "uncertain": False,
            "memory_uncertain": False,
        }
    job = {
        "state": "sampled-job-membership",
        "maximum_processes": 4,
        "unverified_members": [],
        "inventory_capacity": 32,
        "memory": {},
        "attached_gui_policy": "external-detach-only",
        "durable_ledger": "framework-0.20-native-claims",
        "shared_last_owner_cleanup": "blocked-awaiting-complete-client-admission-and-drain-fence",
        "owned_processes": [
            {
                "pid": identity["pid"],
                "identity": identity,
                "creation_filetime": int(identity["created"]),
                "ownership": "owned-process-tree",
            }
        ],
    }
    generation = {
        "schema_version": 1,
        "owner_id": owner_id,
        "owner": identity,
        "lifecycle": "closed",
        "actors": [identity],
        "inventory": "observed-job-membership",
        "observation_policy": history._OBSERVATION,
        "connection_admission": {},
        "observed_at": 1.5,
        "current_job": job,
    }
    for folder, value in [("native-sessions", native), ("process-generations", generation)]:
        path = state / folder / (owner_id + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((json.dumps(value, indent=2) + "\n").encode())
    return native, generation


def fill(state, count=256):
    for folder in ("native-sessions", "process-generations"):
        path = state / folder
        path.mkdir(parents=True, exist_ok=True)
        for index in range(count - len(list(path.glob("*.json")))):
            (path / f"preserve-{index}.json").write_bytes(b'{"invalid":true}\n')


def save(state, native, generation):
    for folder, row in [("native-sessions", native), ("process-generations", generation)]:
        (state / folder / (native["owner_id"] + ".json")).write_bytes(json.dumps(row).encode())


def snapshot(state):
    return {str(p.relative_to(state)): p.read_bytes() for p in state.rglob("*") if p.is_file()}


def retain(state, ledger):
    # The production caller holds this exact lock for checks, moves and publication.
    from codex_freecad.process_lifetime import ProcessSlots

    with ProcessSlots(state / "history-admission", limit=1, timeout=0.2):
        return history.retain_closed_metadata_locked(SimpleNamespace(ledger=ledger), state)


@pytest.mark.parametrize("marker", [False, True])
def test_archive_keeps_exact_files_before_images_ids_acl_and_uncertainty(tmp_path, marker):
    native, _ = pair(tmp_path, marker=marker)
    fill(tmp_path)
    ledger = Ledger()
    paths = [
        tmp_path / f / (native["owner_id"] + ".json")
        for f in ("native-sessions", "process-generations")
    ]
    originals = {str(p): history._read(p, 256 * 1024) for p in paths}
    assert retain(tmp_path, ledger) == 1
    root = tmp_path / "frontend-history-archive"
    index = history._index(root, tmp_path)
    receipt = json.loads((root / index["transactions"][0]["id"] / "receipt.json").read_bytes())
    assert receipt["state"] == "committed" and len(receipt["files"]) == 2
    assert receipt["physical_exit_outcome"] == "unobserved; absent/different is not exit zero"
    assert receipt["native_or_resource_operations"] is False
    for row in receipt["files"]:
        raw, revision = originals[row["original"]]
        assert not Path(row["original"]).exists()
        assert history._read(Path(row["archive"]), len(raw)) == (raw, revision)
        assert Path(row["before_image"]).read_bytes() == raw
        assert row["old_revision"] == row["new_revision"] == revision
    assert index["retained_bytes"] == 2 * sum(len(raw) for raw, _ in originals.values())
    assert len(list((tmp_path / "process-generations").glob("*.json"))) == 255
    assert retain(tmp_path, ledger) == 0


@pytest.mark.parametrize(
    "damage",
    [
        "active",
        "uncertain",
        "live-mode",
        "old-version",
        "marker-null",
        "validated",
        "memory",
        "numeric-false",
        "boolean-policy",
        "unknown-field",
        "actor",
        "inventory",
        "missing-key",
        "job-array",
        "job-unknown",
        "unverified-member",
        "bad-creation",
        "bad-identity",
        "receipt",
        "owner-alive",
        "owner-unknown",
        "ledger-owner-id",
        "ledger-owner",
        "ledger-process",
        "ledger-member",
    ],
)
def test_non_stateless_or_unverifiable_rows_preserved(tmp_path, damage):
    native, generation = pair(tmp_path, marker=True)
    ledger = Ledger()
    if damage in {"active", "uncertain"}:
        native["state"] = damage
    elif damage == "live-mode":
        native["mode"] = "live"
    elif damage == "old-version":
        native.pop("metadata_final")
    elif damage == "marker-null":
        native["metadata_final"] = None
    elif damage == "validated":
        native["metadata_final"]["native_validated"] = True
    elif damage == "memory":
        native["metadata_final"]["memory_uncertain"] = True
    elif damage == "numeric-false":
        native["metadata_final"]["uncertain"] = 0
    elif damage == "boolean-policy":
        native["metadata_final"]["policy"] = True
    elif damage == "unknown-field":
        native["native_effect"] = True
    elif damage == "actor":
        generation["actors"].append({**native["owner"], "pid": 999})
    elif damage == "inventory":
        generation["inventory"] = "uncertain"
    elif damage == "missing-key":
        generation.pop("observation_policy")
    elif damage == "job-array":
        generation["current_job"] = []
    elif damage == "job-unknown":
        generation["current_job"]["unknown_reference"] = "worker"
    elif damage == "unverified-member":
        generation["current_job"]["unverified_members"] = [123]
    elif damage == "bad-creation":
        generation["current_job"]["owned_processes"][0]["creation_filetime"] += 1
    elif damage == "bad-identity":
        native["owner"]["pid"] = True
    elif damage == "receipt":
        (tmp_path / "native-receipts" / native["receipt_generation"]).mkdir(parents=True)
    elif damage.startswith("owner-"):
        ledger.observed = damage.split("-", 1)[1]
    elif damage.startswith("ledger-"):
        value = {
            "owner_id": "f" * 32,
            "owner": {},
            "process": None,
            "members": [],
            "state": "released",
            "app_id": "other-app",
        }
        key = damage.split("-", 1)[1].replace("-", "_")
        if key == "member":
            value["members"] = [native["owner"]]
        else:
            value[key] = native["owner_id"] if key == "owner_id" else native["owner"]
        ledger.values = [value]
    save(tmp_path, native, generation)
    fill(tmp_path)
    before = snapshot(tmp_path)
    with pytest.raises(RuntimeError, match="history full"):
        retain(tmp_path, ledger)
    after = snapshot(tmp_path)
    assert all(after[name] == raw for name, raw in before.items())
    assert not (tmp_path / "frontend-history-archive").exists()


@pytest.mark.parametrize(
    "raw", [b"[]", b'{"owner_id":1,"owner_id":2}', b'{"x":NaN}', b"x" * (16 * 1024 + 1)]
)
def test_invalid_records_are_not_archived(tmp_path, raw):
    native, _ = pair(tmp_path)
    path = tmp_path / "native-sessions" / (native["owner_id"] + ".json")
    path.write_bytes(raw)
    fill(tmp_path)
    with pytest.raises(RuntimeError, match="history full"):
        retain(tmp_path, Ledger())
    assert path.read_bytes() == raw


def test_batch_bound_and_both_original_directory_limits(tmp_path):
    for number in range(1, 19):
        pair(tmp_path, number)
    fill(tmp_path)
    assert retain(tmp_path, Ledger()) == 16
    assert len(list((tmp_path / "process-generations").glob("*.json"))) == 240
    assert len(list((tmp_path / "native-sessions").glob("*.json"))) == 240
    assert (tmp_path / "native-sessions" / f"{17:032x}.json").exists()
    for folder in ("native-sessions", "process-generations"):
        other = tmp_path / folder / "excess"
        other.mkdir()
        fill(other, count=257)
        with pytest.raises(RuntimeError, match="original bound"):
            history._paths(other / folder)


def test_revision_drift_leaves_durable_pending_and_never_retries(tmp_path, monkeypatch):
    native, _ = pair(tmp_path)
    fill(tmp_path)
    original = history._read
    target = tmp_path / "native-sessions" / (native["owner_id"] + ".json")
    reads = 0

    def changed(path, limit):
        nonlocal reads
        if path == target:
            reads += 1
            if reads == 2:
                target.write_bytes(b'{"intervening":"preserve"}')
        return original(path, limit)

    monkeypatch.setattr(history, "_read", changed)
    with pytest.raises((RuntimeError, ValueError), match="revision changed|byte bound"):
        retain(tmp_path, Ledger())
    assert target.read_bytes() == b'{"intervening":"preserve"}'
    before = snapshot(tmp_path)
    with pytest.raises(RuntimeError, match="unresolved"):
        retain(tmp_path, Ledger())
    assert snapshot(tmp_path) == before


def test_move_failure_blocks_even_below_limit_and_keeps_originals(tmp_path, monkeypatch):
    pair(tmp_path)
    fill(tmp_path)
    original = history._move
    count = 0

    def interrupted(source, destination, revision, limit):
        nonlocal count
        count += 1
        if count == 2:
            raise OSError("Synthetic interrupted move")
        return original(source, destination, revision, limit)

    monkeypatch.setattr(history, "_move", interrupted)
    with pytest.raises(OSError, match="interrupted"):
        retain(tmp_path, Ledger())
    before = snapshot(tmp_path)
    assert len(list((tmp_path / "native-sessions").glob("*.json"))) == 255
    with pytest.raises(RuntimeError, match="unresolved"):
        retain(tmp_path, Ledger())
    assert snapshot(tmp_path) == before and count == 2


@pytest.mark.parametrize("bound", ["ARCHIVE_BYTES", "ARCHIVE_TRANSACTIONS"])
def test_archive_capacity_refuses_without_moving_evidence(tmp_path, monkeypatch, bound):
    pair(tmp_path)
    fill(tmp_path)
    before = snapshot(tmp_path)
    monkeypatch.setattr(history, bound, 0)
    with pytest.raises(RuntimeError, match="capacity reached"):
        retain(tmp_path, Ledger())
    after = snapshot(tmp_path)
    assert all(after[name] == raw for name, raw in before.items())
    assert list((tmp_path / "frontend-history-archive").iterdir()) == []


def test_committed_receipt_tamper_refuses_without_overwrite(tmp_path):
    pair(tmp_path)
    fill(tmp_path)
    retain(tmp_path, Ledger())
    root = tmp_path / "frontend-history-archive"
    index = json.loads((root / "index.json").read_bytes())
    receipt = root / index["transactions"][0]["id"] / "receipt.json"
    receipt.write_bytes(b'{"state":"committed","changed":true}')
    before = snapshot(tmp_path)
    with pytest.raises(ValueError, match="receipt changed"):
        retain(tmp_path, Ledger())
    assert snapshot(tmp_path) == before


def test_hardlinked_candidate_is_preserved(tmp_path):
    native, _ = pair(tmp_path)
    target = tmp_path / "native-sessions" / (native["owner_id"] + ".json")
    alias = tmp_path / "foreign-copy.json"
    os.link(target, alias)
    fill(tmp_path)
    with pytest.raises(RuntimeError, match="history full"):
        retain(tmp_path, Ledger())
    assert target.read_bytes() == alias.read_bytes()


def test_retained_handle_rename_never_overwrites_or_converts_security(tmp_path):
    parent = tmp_path / "Unicode Ω😀"
    parent.mkdir()
    path = parent / "source.json"
    path.write_bytes(b'{"original":"preserve"}')
    raw, revision = history._read(path, 1024)
    destination = parent / "foreign.archived"
    destination.write_bytes(b"foreign payload")
    with pytest.raises(OSError):
        history._move(path, destination, revision, len(raw))
    assert history._read(path, 1024) == (raw, revision)
    assert destination.read_bytes() == b"foreign payload"
    with pytest.raises(ValueError, match="parent directory"):
        history._move(path, tmp_path / "other-directory" / "file.archived", revision, len(raw))
    actual = parent / "retained Ω😀.archived"
    history._move(path, actual, revision, len(raw))
    assert history._read(actual, 1024) == (raw, revision)


def test_missing_committed_transaction_is_not_recreated(tmp_path):
    root = tmp_path / "frontend-history-archive"
    history.ensure_private(root)
    (root / "index.json").write_bytes(
        json.dumps(
            {
                "schema_version": 1,
                "state_root": str(tmp_path),
                "native_state_root": str(tmp_path),
                "retained_bytes": 1,
                "transactions": [
                    {"id": "a" * 32, "state": "committed", "receipt_sha256": "0" * 64}
                ],
            }
        ).encode()
    )
    before = snapshot(tmp_path)
    with pytest.raises(ValueError, match="transaction is missing"):
        history._index(root, tmp_path)
    assert snapshot(tmp_path) == before and not (root / ("a" * 32)).exists()


def test_journal_new_storage_preserves_full_legacy_history(tmp_path, monkeypatch):
    from codex_freecad.generation_journal import GenerationJournal

    current = history.prepare_history(tmp_path)
    pair(current)
    fill(current)
    original = snapshot(current)
    ledger = Ledger()
    owner = SimpleNamespace(
        ledger=ledger, owner_id="f" * 32, identity=SimpleNamespace(model_dump=lambda **k: {})
    )
    journal = GenerationJournal(owner, tmp_path)
    monkeypatch.setattr(journal, "sample", lambda: journal.path.write_bytes(b'{"new":"active"}'))
    journal.start()
    journal.close("closed")
    assert journal.path.exists()
    assert len(list(journal.path.parent.glob("*.json"))) == 1
    assert snapshot(current) == original
    assert journal.path.is_relative_to(history.indexed_history_root(tmp_path))


def test_legacy_full_history_does_not_replace_native_state_or_block_current_history(
    tmp_path, monkeypatch
):
    from codex_freecad.generation_journal import GenerationJournal

    pair(tmp_path)
    fill(tmp_path)
    original = snapshot(tmp_path)
    owner = SimpleNamespace(
        ledger=Ledger(), owner_id="f" * 32, identity=SimpleNamespace(model_dump=lambda **k: {})
    )
    journal = GenerationJournal(owner, tmp_path)
    monkeypatch.setattr(journal, "sample", lambda: journal.path.write_bytes(b'{"new":"active"}'))
    journal.start()
    journal.close("closed")
    assert journal.state == tmp_path and journal.history == history.indexed_history_root(tmp_path)
    assert journal.path == history.history_record_path(
        tmp_path, "process-generations", owner.owner_id
    )
    after = snapshot(tmp_path)
    assert all(after[name] == raw for name, raw in original.items())
    assert len(list((tmp_path / "process-generations").glob("*.json"))) == 256
    assert len(list(journal.path.parent.glob("*.json"))) == 1


def test_generation_lookup_preserves_legacy_and_current_and_refuses_ambiguity(tmp_path):
    native, generation = pair(tmp_path)
    owner_id = native["owner_id"]
    assert history.read_generation(tmp_path, owner_id) == generation
    current = history.prepare_history(tmp_path)
    pair(current, 2)
    assert history.read_generation(tmp_path, f"{2:032x}")["owner_id"] == f"{2:032x}"
    pair(current)
    before = snapshot(tmp_path)
    with pytest.raises(RuntimeError, match="Ambiguous"):
        history.read_generation(tmp_path, owner_id)
    assert snapshot(tmp_path) == before


def test_current_retention_still_checks_original_native_receipts(tmp_path):
    current = history.prepare_history(tmp_path)
    native, _ = pair(current, marker=True)
    fill(current)
    receipt = tmp_path / "native-receipts" / native["receipt_generation"] / "unknown.json"
    receipt.parent.mkdir(parents=True)
    receipt.write_bytes(b'{"state":"uncertain"}')
    before = snapshot(tmp_path)
    with pytest.raises(RuntimeError, match="history full"):
        history.retain_closed_metadata_locked(
            SimpleNamespace(ledger=Ledger()), current, receipt_state=tmp_path
        )
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("damage", ["uninitialized", "other-native-state", "boolean-schema"])
def test_current_namespace_is_never_adopted_or_rebound(tmp_path, damage):
    if damage == "uninitialized":
        root = history.history_root(tmp_path)
        history.ensure_private(root)
        (root / "unknown.txt").write_bytes(b"preserve uncertain source")
    else:
        root = history.prepare_history(tmp_path)
        (root / "layout.json").write_bytes(
            json.dumps(
                {
                    "schema_version": True if damage == "boolean-schema" else 1,
                    "native_state_root": str(
                        tmp_path if damage == "boolean-schema" else tmp_path / "other"
                    ),
                }
            ).encode()
        )
    before = snapshot(tmp_path)
    with pytest.raises((RuntimeError, ValueError), match="adoption|binding differs"):
        history.prepare_history(tmp_path)
    assert snapshot(tmp_path) == before
