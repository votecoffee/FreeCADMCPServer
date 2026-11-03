"""Automatic stateless retention on production-shaped, disposable paired records."""

import json
import os
import sys
from pathlib import Path

import pytest
from test_metadata_history import fill, pair, save

from codex_freecad import __version__
from codex_freecad import metadata_history as H
from codex_freecad.private_directories import ensure_private
from codex_freecad.process_lifetime import ProcessSlots, metadata_slot_memory

R = pytest.importorskip("universal_tools.resources")


class Driver:
    def __init__(self):
        self.observed = {}

    def state(self, identity):
        return self.observed.get(identity["pid"], "absent")

    def capture(self, pid):
        return {
            "host_id": "a" * 64,
            "pid": pid,
            "created": "10000",
            "executable": os.path.normcase(sys.executable),
        }


@pytest.fixture
def rig(tmp_path):
    from codex_freecad.metadata_registry import AppResourceLedger

    state = tmp_path / "state"
    current = H.prepare_history(state)
    driver = Driver()
    ledger = AppResourceLedger(tmp_path / "registry", driver=driver)
    with ledger._locked():
        pass
    owner = ledger.owner("freecad-mcp-server")
    with ProcessSlots(state / "recovery-admission", limit=1, timeout=0.2):
        pass
    return state, current, driver, ledger, owner


def active(rig, number=1, *, legacy=False):
    state, current, _, _, _ = rig
    native, generation = pair(current, number)
    native.update(state="active", version="26.1028.090626" if legacy else __version__)
    native["owner"]["executable"] = os.path.normcase(sys.executable)
    generation.update(lifecycle="active", owner=native["owner"], actors=[native["owner"]])
    member = generation["current_job"]["owned_processes"][0]
    member["identity"] = native["owner"]
    generation["connection_admission"] = {
        "state": "admitted",
        "slot": 0,
        "pool": str(state / "metadata-frontdoors-v2"),
        "metadata_limit": 48,
        "native_limit": 1,
        "metadata_memory_limit_bytes": metadata_slot_memory(0),
    }
    generation["current_job"]["memory"] = {
        "state": "metadata-budget",
        "limit_bytes": metadata_slot_memory(0),
        "peak_commit_bytes": 72 * 1024 * 1024,
    }
    if not legacy:
        generation["metadata_retention"] = H.metadata_retention_contract()
    save(current, native, generation)
    return native, generation


def retain(rig):
    state, current, _, _, owner = rig
    with ProcessSlots(state / "history-admission", limit=1, timeout=0.2):
        return H.retain_closed_metadata_locked(owner, current, receipt_state=state)


def approve(rig, natives, *, protected=()):
    state, current, _, ledger, _ = rig
    value = {
        "schema_version": 1,
        "native_state_root": str(state),
        "registry_root": str(ledger.directory.parent),
        "source_commit": "b6b577b8f45ba57ce8a17b1202375a7c0f183a19",
        "legacy_display_version": "26.1028.090626",
        "protected_owners": list(protected),
        "pairs": {
            n["owner_id"]: {
                "native_sha256": H._read(
                    current / "native-sessions" / (n["owner_id"] + ".json"), 16384
                )[1]["sha256"],
                "generation_sha256": H._read(
                    current / "process-generations" / (n["owner_id"] + ".json"), 262144
                )[1]["sha256"],
            }
            for n in natives
        },
    }
    R.durable_json(current / "retention-bootstrap-v1.json", value)
    return value


@pytest.mark.parametrize("legacy", [False, True])
def test_departed_active_bytes_archived_while_live_and_unknown_peers_preserved(rig, legacy):
    _, current, driver, _, _ = rig
    native, _ = active(rig, legacy=legacy)
    live, _ = active(rig, 2, legacy=legacy)
    unknown, _ = active(rig, 3, legacy=legacy)
    unapproved, _ = active(rig, 4, legacy=True)
    driver.observed.update({live["owner"]["pid"]: "alive", unknown["owner"]["pid"]: "unknown"})
    if legacy:
        approve(rig, [native, live], protected=[unknown["owner_id"]])
    fill(current)
    kept = {p: H._read(p, 262144) for p in current.glob("*/*.json")}
    assert retain(rig) == 1
    index = H._index(current / "frontend-history-archive", current, rig[0])
    receipt = json.loads(
        (
            current / "frontend-history-archive" / index["transactions"][0]["id"] / "receipt.json"
        ).read_bytes()
    )
    for row in receipt["files"]:
        original = Path(row["original"])
        assert H._read(Path(row["archive"]), 262144) == kept.pop(original)
        assert json.loads(Path(row["archive"]).read_bytes()).get("state", "active") == "active"
    assert all(H._read(path, 262144) == value for path, value in kept.items())
    assert all(
        (current / "native-sessions" / (n["owner_id"] + ".json")).exists()
        for n in [live, unknown, unapproved]
    )
    assert "not exit zero" in receipt["physical_exit_outcome"]
    assert retain(rig) == 0


@pytest.mark.parametrize(
    "damage",
    [
        "unknown",
        "alive",
        "other-image",
        "other-host",
        "uncertain",
        "inventory",
        "extra-actor",
        "native-memory",
        "peak",
        "slot-bool",
        "slot-range",
        "limit",
        "native-limit",
        "memory-limit",
        "pool",
        "bad-marker",
        "unmarked",
        "version",
        "receipt",
        "empty-receipt",
        "legacy-duplicate",
        "unbound",
        "failed",
        "released",
        "foreign-app",
        "partial-resource",
        "partial-registration",
        "missing-pair",
    ],
)
def test_unsafe_or_unverifiable_active_records_never_archived(rig, damage):
    state, current, driver, ledger, owner = rig
    n, g = active(rig)
    if damage in {"unknown", "alive"}:
        driver.observed[n["owner"]["pid"]] = damage
    elif damage == "other-image":
        n["owner"]["executable"] = os.path.normcase(str(current / "missing-pythonw.exe"))
    elif damage == "other-host":
        n["owner"]["host_id"] = "b" * 64
    elif damage == "uncertain":
        g["lifecycle"] = "uncertain"
    elif damage == "inventory":
        g["inventory"] = "uncertain"
    elif damage == "extra-actor":
        g["actors"].append({**n["owner"], "pid": 23456})
    elif damage in {"native-memory", "peak"}:
        g["current_job"]["memory"].update(
            {"state": "original-native-policy"}
            if damage == "native-memory"
            else {"peak_commit_bytes": -1}
        )
    elif damage in {"slot-bool", "slot-range", "limit", "native-limit", "memory-limit", "pool"}:
        key, value = {
            "slot-bool": ("slot", True),
            "slot-range": ("slot", 48),
            "limit": ("metadata_limit", 49),
            "native-limit": ("native_limit", 2),
            "memory-limit": ("metadata_memory_limit_bytes", 1),
            "pool": ("pool", str(state / "other-pool")),
        }[damage]
        g["connection_admission"][key] = value
    elif damage == "bad-marker":
        g["metadata_retention"]["policy"] = True
    elif damage == "unmarked":
        g.pop("metadata_retention")
    elif damage == "version":
        n["version"] = "26.1028.090626"
    elif damage in {"receipt", "empty-receipt"}:
        path = state / "native-receipts" / n["receipt_generation"]
        path.mkdir(parents=True)
        if damage == "receipt":
            (path / "uncertain.json").write_bytes(b'{"state":"uncertain"}')
    elif damage == "legacy-duplicate":
        path = state / "process-generations" / (n["owner_id"] + ".json")
        path.parent.mkdir()
        path.write_bytes(b'{"inventory":"uncertain"}')
    elif damage in {"unbound", "failed", "released", "foreign-app"}:
        claim = owner.begin_launch("not executed")
        value = ledger.get(claim.resource_id).model_dump(mode="json")
        value["owner_id"] = n["owner_id"]
        value["state"] = {"failed": "failed", "released": "released"}.get(damage, value["state"])
        if damage == "foreign-app":
            value["app_id"] = "other-app"
        R.durable_json(ledger._path(claim.resource_id), value)
    elif damage == "partial-resource":
        (ledger.directory / ".unfinished").write_bytes(b"uncertain")
    elif damage == "partial-registration":
        ensure_private(ledger.directory.parent / "instances")
        (ledger.directory.parent / "instances" / ".unfinished").write_bytes(b"uncertain")
    save(current, n, g)
    if damage == "missing-pair":
        (current / "process-generations" / (n["owner_id"] + ".json")).unlink()
    fill(current)
    before = {p: p.read_bytes() for p in current.glob("*/*.json")}
    with pytest.raises((RuntimeError, ValueError), match="history full|Incomplete"):
        retain(rig)
    assert all(p.read_bytes() == raw for p, raw in before.items())
    assert not (current / "frontend-history-archive").exists()


def test_bootstrap_is_exact_once_only_revision_allowlist(rig):
    _, current, _, _, _ = rig
    n, g = active(rig, legacy=True)
    approve(rig, [n])
    g["observed_at"] += 1
    save(current, n, g)
    fill(current)
    with pytest.raises(RuntimeError, match="history full"):
        retain(rig)
    assert not (current / "frontend-history-archive").exists()


def test_partial_departed_move_freezes_without_retry(rig, monkeypatch):
    _, current, _, _, _ = rig
    active(rig)
    fill(current)
    move = H._move
    calls = []

    def fail_second(*args):
        calls.append(args[0])
        if len(calls) == 2:
            raise OSError("synthetic sharing refusal")
        return move(*args)

    monkeypatch.setattr(H, "_move", fail_second)
    with pytest.raises(OSError, match="sharing refusal"):
        retain(rig)
    assert len(calls) == 2 and len(list(current.glob("*/*.archived"))) == 1
    with pytest.raises(RuntimeError, match="unresolved"):
        retain(rig)
    assert len(calls) == 2


@pytest.mark.parametrize(
    "damage", ["source", "boolean-schema", "protected-intersection", "foreign-acl"]
)
def test_bootstrap_rejects_unreviewed_source_protected_or_foreign_permissions(rig, damage):
    import win32security

    _, current, _, _, _ = rig
    n, _ = active(rig, legacy=True)
    value = approve(rig, [n])
    if damage == "source":
        value["source_commit"] = "0" * 40
    elif damage == "boolean-schema":
        value["schema_version"] = True
    elif damage == "protected-intersection":
        value["protected_owners"] = [n["owner_id"]]
    path = current / "retention-bootstrap-v1.json"
    R.durable_json(path, value)
    if damage == "foreign-acl":
        sd = win32security.GetFileSecurity(str(path), win32security.DACL_SECURITY_INFORMATION)
        acl = sd.GetSecurityDescriptorDacl()
        acl.AddAccessAllowedAce(
            win32security.ACL_REVISION, 2, win32security.ConvertStringSidToSid("S-1-1-0")
        )
        sd.SetSecurityDescriptorDacl(1, acl, 0)
        win32security.SetFileSecurity(str(path), win32security.DACL_SECURITY_INFORMATION, sd)
        assert (
            win32security.GetFileSecurity(str(path), win32security.DACL_SECURITY_INFORMATION)
            .GetSecurityDescriptorDacl()
            .GetAceCount()
            == 3
        )
    fill(current)
    with pytest.raises((ValueError, PermissionError), match="bootstrap"):
        retain(rig)
    assert not (current / "frontend-history-archive").exists()


def test_changed_reference_inventory_freezes_pending_below_limit(rig, monkeypatch):
    _, current, _, ledger, _ = rig
    active(rig)
    fill(current)
    move = H._move

    def intervening(*args):
        result = move(*args)
        (ledger.directory / ".unfinished").write_bytes(b"preserve uncertain claim")
        return result

    monkeypatch.setattr(H, "_move", intervening)
    with pytest.raises(ValueError, match="Incomplete"):
        retain(rig)
    assert len(list(current.glob("*/*.archived"))) == 2
    with pytest.raises(RuntimeError, match="unresolved"):
        retain(rig)


def test_real_journal_producer_publishes_exact_current_contract(rig):
    from codex_freecad.generation_journal import GenerationJournal

    state, _, _, _, owner = rig
    journal = GenerationJournal(owner, state)
    assert journal.record["metadata_retention"] == {"policy": 1, "version": __version__}
    assert journal.record["actors"] == [] and journal.record["inventory"] == "pending"


def test_valid_management_registration_is_preserved_with_live_peer(rig):
    from universal_tools.management import ManagedStatus, Registration

    _, _, driver, ledger, _ = rig
    active(rig)
    live, _ = active(rig, 2)
    driver.observed[live["owner"]["pid"]] = "alive"
    folder = ledger.directory.parent / "instances"
    ensure_private(folder)
    registration = Registration(
        app_id="other-app",
        display_name="Synthetic metadata peer",
        instance_id="a" * 32,
        pid=live["owner"]["pid"],
        started_at=1.0,
        endpoint="http://127.0.0.1:12345/v1/management",
        token="a" * 32,
        last_status=ManagedStatus(),
    )
    path = folder / "synthetic-peer.json"
    R.durable_json(path, registration.model_dump(mode="json"))
    before = H._read(path, 32768)
    fill(rig[1])
    assert retain(rig) == 1
    assert H._read(path, 32768) == before


def test_reference_arriving_during_candidate_discovery_refuses_before_intent(rig):
    _, current, driver, ledger, owner = rig
    n, _ = active(rig)
    claim = owner.begin_launch("synthetic unbound intent")
    record = ledger.get(claim.resource_id).model_dump(mode="json")
    fill(current)

    def intervening(identity):
        record["owner_id"] = n["owner_id"]
        R.durable_json(ledger._path(claim.resource_id), record)
        return "absent"

    driver.state = intervening
    with pytest.raises(RuntimeError, match="resource references changed"):
        retain(rig)
    assert not (current / "frontend-history-archive").exists()
    assert ledger.get(claim.resource_id).owner_id == n["owner_id"]
