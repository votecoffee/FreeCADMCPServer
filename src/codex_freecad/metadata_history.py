"""Retain stateless discovery history without inferring exits or native outcomes."""

import hashlib
import json
import os
import re
import stat
import uuid
from contextlib import ExitStack, contextmanager
from pathlib import Path

from .private_directories import _open_directory, ensure_private

HISTORY_LIMIT = 256
ARCHIVE_BATCH = 16
ARCHIVE_TRANSACTIONS = 256
ARCHIVE_BYTES = 64 * 1024 * 1024  # Original payload plus byte-identical before-images.
_TOKEN = re.compile(r"[0-9a-f]{32}\Z")
_HASH = re.compile(r"[0-9a-f]{64}\Z")
# These releases journal every private worker before resume and retain all claims.
_LEGACY_FINAL = {"26.1024.101538", "26.1026.150856"}
_NATIVE_KEYS = {"profile", "version", "owner", "owner_id", "mode", "receipt_generation", "state"}
_GENERATION_KEYS = {
    "schema_version",
    "owner_id",
    "owner",
    "lifecycle",
    "actors",
    "inventory",
    "observation_policy",
    "connection_admission",
    "observed_at",
    "current_job",
}
_OBSERVATION = "retained job members; bounded samples, not a kernel event history"
_JOB_KEYS = {
    "state",
    "owned_processes",
    "unverified_members",
    "maximum_processes",
    "inventory_capacity",
    "attached_gui_policy",
    "durable_ledger",
    "shared_last_owner_cleanup",
    "memory",
}


def metadata_retention_contract():
    """Opt in only new source-contract generations; never adopt historical UNKNOWN rows."""
    from . import __version__

    return {"policy": 1, "version": __version__}


def _contract(generation):
    value = generation.get("metadata_retention")
    return (
        isinstance(value, dict)
        and type(value.get("policy")) is int
        and value == metadata_retention_contract()
    )


def _suppress_access(handle):
    """Suppress this retained handle's access updates; never reset an existing timestamp."""
    import ctypes as c
    from ctypes import wintypes as w

    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.SetFileTime.argtypes = [w.HANDLE, c.c_void_p, c.c_void_p, c.c_void_p]
    kernel.SetFileTime.restype = w.BOOL
    never = c.c_uint64(0xFFFFFFFFFFFFFFFF)
    if not kernel.SetFileTime(int(handle), None, c.byref(never), None):
        raise c.WinError(c.get_last_error())


@contextmanager
def _reading(path):
    import msvcrt

    import win32con
    import win32file

    handle = win32file.CreateFile(
        str(path),
        win32con.GENERIC_READ | win32con.READ_CONTROL | 0x100,  # FILE_WRITE_ATTRIBUTES
        win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE | win32con.FILE_SHARE_DELETE,
        None,
        win32con.OPEN_EXISTING,
        win32file.FILE_FLAG_OPEN_REPARSE_POINT,
        None,
    )
    try:
        _suppress_access(handle)
        descriptor = msvcrt.open_osfhandle(int(handle), os.O_RDONLY | os.O_BINARY)
    except BaseException:
        handle.Close()
        raise
    handle.Detach()
    with os.fdopen(descriptor, "rb") as stream:
        yield stream


def history_root(state):
    """One fixed compatibility namespace; never substitute the native state root."""
    return Path(state) / "frontend-history-v1"


def prepare_history(state):
    root = history_root(state)
    ensure_private(root)
    marker = root / "layout.json"
    expected = {"schema_version": 1, "native_state_root": str(Path(state).absolute())}
    if os.path.lexists(marker):
        _verify_layout(root, state)
    else:
        if any(root.iterdir()):
            raise RuntimeError("Uninitialized frontend history exists; preserve without adoption")
        from universal_tools.resources import durable_json

        durable_json(marker, expected)  # Caller holds the original history-admission lock.
    return root


def _verify_layout(root, state):
    value = _json(_read(root / "layout.json", 4096)[0])
    if type(value.get("schema_version")) is not int or value != {
        "schema_version": 1,
        "native_state_root": str(Path(state).absolute()),
    }:
        raise ValueError("Frontend history native-state binding differs; preserve without repair")


def indexed_history_root(state):
    """Durable owner-addressed storage, separate from bounded live admission."""
    return Path(state) / "frontend-history-v2"


def history_record_path(state, kind, owner_id):
    if not isinstance(owner_id, str) or not _TOKEN.fullmatch(owner_id):
        raise ValueError("Invalid recovery generation identity")
    if kind not in {"process-generations", "native-sessions"}:
        raise ValueError("Invalid frontend history record kind")
    return indexed_history_root(state) / kind / owner_id[:2] / (owner_id + ".json")


def _indexed_layout(state):
    return {
        "schema_version": 2,
        "native_state_root": str(Path(state).absolute()),
        "addressing": "owner-id-prefix-2",
    }


def _verify_indexed_layout(root, state):
    value = _json(_read(root / "layout.json", 4096)[0])
    if type(value.get("schema_version")) is not int or value != _indexed_layout(state):
        raise ValueError("Indexed history native-state binding differs; preserve without repair")


def prepare_indexed_history(state):
    """Validate old barriers, then add storage without moving or reclassifying history.

    The caller holds the original history-admission lock. Native receipts, ledger
    identity, live/kernel slots and their limits remain at the original state root.
    """
    legacy = prepare_history(state)
    for source in (Path(state), legacy):
        archive = source / "frontend-history-archive"
        if os.path.lexists(archive):
            ensure_private(archive)
            _index(archive, source, Path(state))  # Unresolved archive barriers still refuse.
    root = indexed_history_root(state)
    ensure_private(root)
    marker = root / "layout.json"
    if os.path.lexists(marker):
        _verify_indexed_layout(root, state)
    else:
        if any(root.iterdir()):
            raise RuntimeError("Uninitialized indexed history exists; preserve without adoption")
        from universal_tools.resources import durable_json

        durable_json(marker, _indexed_layout(state))
    return root


def _record_locations(state, kind, owner_id, pins):
    indexed = history_record_path(state, kind, owner_id)
    matches = []
    for root in (Path(state), history_root(state), indexed_history_root(state)):
        if not os.path.lexists(root):
            continue
        if root == history_root(state):
            _verify_layout(root, state)
        elif root == indexed_history_root(state):
            _verify_indexed_layout(root, state)
        folder = indexed.parent if root == indexed_history_root(state) else root / kind
        if not os.path.lexists(folder):
            continue
        pin = _open_directory(folder, create=False)
        pins.callback(pin.close)
        pin.read()
        path = folder / (owner_id + ".json")
        if os.path.lexists(path):
            matches.append(path)
    if len(matches) > 1:
        raise RuntimeError("Ambiguous recovery generation; preserve all original records")
    return matches


def reserve_history_record(state, kind, owner_id):
    """Choose a new owner address under the caller's original history lock."""
    path = history_record_path(state, kind, owner_id)
    prepare_indexed_history(state)
    with ExitStack() as pins:
        if _record_locations(state, kind, owner_id, pins):
            raise RuntimeError("Frontend history owner already exists; preserve original evidence")
    ensure_private(path.parent)
    return path


def read_generation(state, owner_id):
    """Exact lookup through both legacy layouts and the indexed owner address."""
    with ExitStack() as pins:
        matches = _record_locations(state, "process-generations", owner_id, pins)
        return _json(_read(matches[0], 256 * 1024)[0]) if matches else None


def _json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate history key")
            result[key] = value
        return result

    def invalid(value):
        raise ValueError("Non-finite history value")

    value = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)
    if not isinstance(value, dict):
        raise ValueError("History record must be an object")
    return value


def _security(stream):
    import msvcrt

    import win32security

    flags = win32security.OWNER_SECURITY_INFORMATION | win32security.DACL_SECURITY_INFORMATION
    descriptor = win32security.GetSecurityInfo(
        msvcrt.get_osfhandle(stream.fileno()), win32security.SE_FILE_OBJECT, flags
    )
    return win32security.ConvertSecurityDescriptorToStringSecurityDescriptor(
        descriptor, win32security.SDDL_REVISION_1, flags
    )


def _stamp(value):
    return value.st_dev, value.st_ino, value.st_mtime_ns, value.st_size


def _read(path, limit):
    attributes = path.lstat()
    if (
        not stat.S_ISREG(attributes.st_mode)
        or getattr(attributes, "st_file_attributes", 0) & 0x400
        or attributes.st_nlink != 1
    ):
        raise ValueError("History record must be an ordinary single-link file")
    with _reading(path) as stream:
        if _stamp(os.fstat(stream.fileno())) != _stamp(attributes):
            raise ValueError("History file identity changed before reading")
        security = _security(stream)
        raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("History record exceeds its byte bound")
        if _stamp(os.fstat(stream.fileno())) != _stamp(attributes) or _security(stream) != security:
            raise ValueError("History record changed during inspection")
    if _stamp(path.lstat()) != _stamp(attributes):
        raise ValueError("History path changed during inspection")
    return raw, {
        "sha256": hashlib.sha256(raw).hexdigest(),
        "volume": attributes.st_dev,
        "file_id": attributes.st_ino,
        "mtime_ns": attributes.st_mtime_ns,
        "bytes": attributes.st_size,
        "security": security,
    }


def _move(path, destination, revision, limit):
    """Same-directory retained-handle rename preserves inherited ACL flags exactly."""
    if path.parent != destination.parent:
        raise ValueError("Metadata retention must preserve the original parent directory")
    import ctypes as c
    import msvcrt
    from ctypes import wintypes as w

    import win32con
    import win32file

    handle = win32file.CreateFile(
        str(path),
        win32con.GENERIC_READ | win32con.DELETE | win32con.READ_CONTROL | 0x100,
        win32con.FILE_SHARE_READ,
        None,
        win32con.OPEN_EXISTING,
        win32file.FILE_FLAG_OPEN_REPARSE_POINT,
        None,
    )
    try:
        _suppress_access(handle)
        descriptor = msvcrt.open_osfhandle(int(handle), os.O_RDONLY | os.O_BINARY)
    except BaseException:
        handle.Close()
        raise
    handle.Detach()  # The Python descriptor now owns exactly this handle.
    with os.fdopen(descriptor, "rb") as stream:
        current = os.fstat(stream.fileno())
        if (
            _stamp(current)
            != (revision["volume"], revision["file_id"], revision["mtime_ns"], revision["bytes"])
            or current.st_nlink != 1
            or getattr(current, "st_file_attributes", 0) & 0x400
            or _security(stream) != revision["security"]
            or hashlib.sha256(stream.read(limit + 1)).hexdigest() != revision["sha256"]
        ):
            raise RuntimeError("Metadata archive retained file revision changed")
        name = str(destination.absolute())
        encoded_name = name.encode("utf-16-le")

        class Rename(c.Structure):
            _fields_ = [
                ("replace", w.DWORD),
                ("root", w.HANDLE),
                ("length", w.DWORD),
                ("name", w.WCHAR * (len(encoded_name) // 2 + 1)),
            ]

        info = Rename(0, None, len(encoded_name), name)
        kernel = c.WinDLL("kernel32", use_last_error=True)
        kernel.SetFileInformationByHandle.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD]
        kernel.SetFileInformationByHandle.restype = w.BOOL
        if not kernel.SetFileInformationByHandle(
            msvcrt.get_osfhandle(stream.fileno()), 3, c.byref(info), c.sizeof(info)
        ):
            raise c.WinError(c.get_last_error())
        if (
            _stamp(os.fstat(stream.fileno())) != _stamp(current)
            or _security(stream) != revision["security"]
        ):
            raise RuntimeError("Metadata archive retained file changed during rename")


def _paths(folder):
    if not os.path.lexists(folder):
        return []
    result = []
    for index, path in enumerate(folder.iterdir()):
        if index >= HISTORY_LIMIT + ARCHIVE_BATCH * ARCHIVE_TRANSACTIONS:
            raise RuntimeError("History directory exceeds its inspection bound")
        if path.suffix == ".json":
            result.append(path)
            if len(result) > HISTORY_LIMIT:
                raise RuntimeError("History exceeds its original bound; preserve for inspection")
    return sorted(result, key=lambda path: path.name)


def _eligible(native, generation, records, driver, state, *, owner=None, compatible=False):
    from universal_tools.resources import ProcessIdentity

    if (
        not _NATIVE_KEYS <= set(native) <= (_NATIVE_KEYS | {"metadata_final"})
        or set(generation)
        != (
            _GENERATION_KEYS | {"metadata_retention"} if _contract(generation) else _GENERATION_KEYS
        )
        or not isinstance(native["version"], str)
        or len(native["version"]) > 64
    ):
        return False
    owner_id, identity = native.get("owner_id"), native.get("owner")
    if not isinstance(owner_id, str) or not _TOKEN.fullmatch(owner_id):
        return False
    if ProcessIdentity.model_validate(identity, strict=True).model_dump(mode="json") != identity:
        return False
    departed = native.get("state") == "active"
    lifecycle = "active" if departed else "closed"
    if (
        native.get("profile") != "direct-standalone-native"
        or native.get("mode") != "headless"
        or native.get("state") != lifecycle
        or type(generation["schema_version"]) is not int
        or generation["schema_version"] != 1
        or generation["owner_id"] != owner_id
        or generation["owner"] != identity
        or generation["lifecycle"] != lifecycle
        or generation["inventory"] != "observed-job-membership"
        or generation["observation_policy"] != _OBSERVATION
        or generation["actors"] != [identity]
        or not isinstance(generation["connection_admission"], dict)
        or type(generation["observed_at"]) not in (int, float)
    ):
        return False
    if departed:
        if owner is None or not _departed_contract(native, generation, owner, state, compatible):
            return False
    elif "metadata_final" in native:
        final = native["metadata_final"]
        if (
            not isinstance(final, dict)
            or set(final) != {"policy", "native_validated", "uncertain", "memory_uncertain"}
            or type(final["policy"]) is not int
            or final["policy"] != 1
            or any(final[key] is not False for key in final if key != "policy")
        ):
            return False
    elif native.get("version") not in _LEGACY_FINAL:
        return False
    job = generation["current_job"]
    if not isinstance(job, dict) or set(job) != _JOB_KEYS:
        return False
    members = job.get("owned_processes")
    if (
        type(job.get("maximum_processes")) is not int
        or job["maximum_processes"] != 4
        or job.get("unverified_members") != []
        or job.get("state") != "sampled-job-membership"
        or not isinstance(members, list)
        or len(members) != 1
        or not isinstance(members[0], dict)
        or set(members[0]) != {"pid", "creation_filetime", "ownership", "identity"}
        or members[0].get("identity") != identity
        or type(members[0].get("pid")) is not int
        or members[0].get("pid") != identity["pid"]
        or type(members[0].get("creation_filetime")) is not int
        or members[0]["creation_filetime"] != int(identity["created"])
        or members[0].get("ownership") != "owned-process-tree"
    ):
        return False
    receipt = native.get("receipt_generation")
    if not isinstance(receipt, str) or not _TOKEN.fullmatch(receipt):
        return False
    if os.path.lexists(state / "native-receipts" / receipt):
        return False
    # Include terminal and other-app references. Archival cannot break any resource lookup.
    for record in records:
        value = record.model_dump(mode="json")
        if (
            value["owner_id"] == owner_id
            or value["owner"] == identity
            or value.get("process") == identity
            or identity in value.get("members", [])
        ):
            return False
    return driver.state(identity) in {"absent", "different"}  # Never an exit-code receipt.


def _departed_contract(native, generation, owner, state, compatible=False):
    """Durable launch intent and monotonic actors, not a last-sample exit inference."""
    from .process_lifetime import metadata_slot_memory
    from .windows_identity import same_image

    if (
        set(native) != _NATIVE_KEYS
        or not (
            (
                _contract(generation)
                and native["version"] == metadata_retention_contract()["version"]
            )
            or (
                compatible
                and native["version"] == "26.1028.090626"
                and set(generation) == _GENERATION_KEYS
            )
        )
        or generation["observed_at"] < 0
        or native["owner"]["host_id"] != owner.identity.host_id
        or not same_image(native["owner"]["executable"], owner.identity.executable)
        or any(
            os.path.lexists(state / name / (native["owner_id"] + ".json"))
            for name in ("native-sessions", "process-generations")
        )
    ):
        return False
    admission, job = generation["connection_admission"], generation["current_job"]
    if not isinstance(job, dict) or set(job) != _JOB_KEYS:
        return False
    memory = job["memory"]
    slot = admission.get("slot")
    if type(slot) is not int or not 0 <= slot < 48:
        return False
    limit = metadata_slot_memory(slot)
    return (
        admission.get("state") == "admitted"
        and admission.get("pool") == str(state / "metadata-frontdoors-v2")
        and type(admission.get("metadata_limit")) is int
        and admission["metadata_limit"] == 48
        and type(admission.get("native_limit")) is int
        and admission["native_limit"] == 1
        and type(admission.get("metadata_memory_limit_bytes")) is int
        and admission["metadata_memory_limit_bytes"] == limit
        and type(job["inventory_capacity"]) is int
        and job["inventory_capacity"] == 32
        and job["attached_gui_policy"] == "external-detach-only"
        and job["durable_ledger"] == "framework-0.20-native-claims"
        and job["shared_last_owner_cleanup"]
        == "blocked-awaiting-complete-client-admission-and-drain-fence"
        and isinstance(memory, dict)
        and set(memory) == {"state", "limit_bytes", "peak_commit_bytes"}
        and memory["state"] == "metadata-budget"
        and type(memory["limit_bytes"]) is int
        and memory["limit_bytes"] == limit
        and type(memory["peak_commit_bytes"]) is int
        and 0 <= memory["peak_commit_bytes"] <= limit
    )


def _references(ledger):
    """Complete original reference table under the publication/ledger locks, including partials."""
    from universal_tools.management import Registration
    from universal_tools.resources import MAX_RESOURCES, ResourceRecord

    guards, inventory = {}, {}
    for folder, limit, model in (
        (ledger.directory, MAX_RESOURCES, ResourceRecord),
        (ledger.directory.parent / "instances", 4096, Registration),
    ):
        paths = sorted(folder.iterdir()) if folder.exists() else []
        paths = [p for p in paths if not (folder == ledger.directory and p.name == "ledger.lock")]
        if len(paths) > limit or any(
            p.suffix != ".json" or (model is ResourceRecord and not _TOKEN.fullmatch(p.stem))
            for p in paths
        ):
            raise ValueError("Incomplete resource/reference inventory; preserve without archival")
        inventory[str(folder)] = [p.name for p in paths]
        for path in paths:
            raw, revision = _read(path, 32768)
            record = model.model_validate(_json(raw), strict=True)
            if model is ResourceRecord and record.resource_id != path.stem:
                raise ValueError("Resource identity differs; preserve without archival")
            guards[str(path)] = revision
    return inventory, guards


def _private_frontend(guards, state):
    from .private_directories import _current_sid

    expected = {(0, 19, 0x1F01FF, sid) for sid in (_current_sid(), "S-1-5-18")}
    for path in (state, state / "native-sessions", state / "process-generations"):
        baseline, valid = guards[path][1]
        owner, protected, entries = baseline[1]
        if not valid and not (owner == _current_sid() and not protected and entries == expected):
            raise PermissionError(
                "Departed metadata requires original private frontend directories"
            )


def _bootstrap(state, receipt_state, ledger):
    """Explicit one-time, revision-bound compatibility; never automatically adopt old rows."""
    path = state / "retention-bootstrap-v1.json"
    if state != history_root(receipt_state) or not os.path.lexists(path):
        return {}, None
    raw, revision = _read(path, 128 * 1024)
    import win32security

    from .private_directories import _current_sid

    descriptor = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        revision["security"], win32security.SDDL_REVISION_1
    )
    acl = descriptor.GetSecurityDescriptorDacl()
    entries = [] if acl is None else [acl.GetAce(i) for i in range(acl.GetAceCount())]
    if (
        win32security.ConvertSidToStringSid(descriptor.GetSecurityDescriptorOwner())
        != _current_sid()
        or len(entries) != 2
        or any(
            len(ace) != 3 or ace[0][0] != 0 or ace[0][1] not in {0, 3, 16, 19} or ace[1] != 0x1F01FF
            for ace in entries
        )
        or {win32security.ConvertSidToStringSid(ace[2]) for ace in entries}
        != {_current_sid(), "S-1-5-18"}
    ):
        raise PermissionError(
            "Historical metadata bootstrap requires owner/system-only permissions"
        )
    value = _json(raw)
    pairs, protected = value.get("pairs"), value.get("protected_owners")
    if (
        set(value)
        != {
            "schema_version",
            "native_state_root",
            "registry_root",
            "source_commit",
            "legacy_display_version",
            "pairs",
            "protected_owners",
        }
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or value["native_state_root"] != str(receipt_state)
        or value["registry_root"] != str(ledger.directory.parent)
        or value["source_commit"] != "b6b577b8f45ba57ce8a17b1202375a7c0f183a19"
        or value["legacy_display_version"] != "26.1028.090626"
        or not isinstance(pairs, dict)
        or not 1 <= len(pairs) <= HISTORY_LIMIT
        or not isinstance(protected, list)
        or len(protected) > HISTORY_LIMIT
        or any(not isinstance(p, str) or not _TOKEN.fullmatch(p) for p in protected)
        or len(set(protected)) != len(protected)
        or set(protected).intersection(pairs)
        or any(
            not _TOKEN.fullmatch(key)
            or not isinstance(row, dict)
            or set(row) != {"native_sha256", "generation_sha256"}
            or any(not isinstance(h, str) or not _HASH.fullmatch(h) for h in row.values())
            for key, row in pairs.items()
        )
    ):
        raise ValueError("Historical metadata bootstrap differs; preserve without adoption")
    return pairs, (path, revision)


def _index(root, state, receipt_state=None):
    value = _json(_read(root / "index.json", 128 * 1024)[0])
    entries = value.get("transactions")
    if (
        set(value)
        != {"schema_version", "state_root", "native_state_root", "transactions", "retained_bytes"}
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or value["state_root"] != str(state.absolute())
        or value["native_state_root"] != str(Path(receipt_state or state).absolute())
        or not isinstance(entries, list)
        or len(entries) > ARCHIVE_TRANSACTIONS
        or type(value["retained_bytes"]) is not int
        or not 0 <= value["retained_bytes"] <= ARCHIVE_BYTES
        or any(
            not isinstance(row, dict) or not _TOKEN.fullmatch(str(row.get("id", "")))
            for row in entries
        )
        or len({row["id"] for row in entries}) != len(entries)
    ):
        raise ValueError("Metadata archive index is invalid; preserve without repair")
    if any(row.get("state") != "committed" for row in entries):
        raise RuntimeError("Metadata archive is unresolved; preserve it without retry")
    for row in entries:
        if set(row) != {"id", "state", "receipt_sha256"} or not _HASH.fullmatch(
            str(row["receipt_sha256"])
        ):
            raise ValueError("Metadata archive receipt index is invalid")
        transaction = root / row["id"]
        if not os.path.lexists(transaction):
            raise ValueError("Metadata archive transaction is missing; preserve without repair")
        ensure_private(transaction)
        raw, revision = _read(transaction / "receipt.json", 128 * 1024)
        if revision["sha256"] != row["receipt_sha256"] or _json(raw).get("state") != "committed":
            raise ValueError("Metadata archive receipt changed; preserve without retry")
    return value


def retain_closed_metadata_locked(owner, state, *, receipt_state=None):
    """Caller holds history-admission; retain original directory identities during archival."""
    state = Path(state).absolute()
    receipt_state = Path(receipt_state or state).absolute()
    if receipt_state != state and state != history_root(receipt_state):
        raise ValueError("History namespace differs from its original native state binding")
    from .process_lifetime import ProcessSlots

    with ExitStack() as pins:
        guards = {}
        ledger_directory = getattr(owner.ledger, "directory", None)
        for path in [
            state,
            receipt_state,
            *(state / name for name in ("native-sessions", "process-generations")),
            receipt_state / "native-receipts",
            receipt_state / "history-admission",
            receipt_state / "recovery-admission",
            *(
                [ledger_directory.parent, ledger_directory, ledger_directory.parent / "instances"]
                if ledger_directory is not None
                else []
            ),
        ]:
            if os.path.lexists(path):
                pin = _open_directory(path, create=False)
                pins.callback(pin.close)
                guards[path] = (pin, pin.read())  # Ordinary ancestors retain their existing policy.
        recovery_held = False
        recovery_lock = receipt_state / "recovery-admission" / "frontend-0.lock"
        if state == history_root(receipt_state) and os.path.lexists(recovery_lock):
            attributes = recovery_lock.lstat()
            if (
                not stat.S_ISREG(attributes.st_mode)
                or attributes.st_size < 1
                or attributes.st_nlink != 1
                or getattr(attributes, "st_file_attributes", 0) & 0x400
            ):
                raise ValueError("Recovery admission requires its original nonzero ordinary lock")
            pins.enter_context(
                ProcessSlots(receipt_state / "recovery-admission", limit=1, timeout=5)
            )
            recovery_held = True
        try:
            return _retain(owner, state, receipt_state, guards=guards, recovery_held=recovery_held)
        finally:
            if any(pin.read() != baseline for pin, baseline in guards.values()):
                raise PermissionError("Metadata directory identity or owner/permissions changed")


def _retain(owner, state, receipt_state, *, guards=None, recovery_held=False):
    from universal_tools.resources import durable_json

    root = state / "frontend-history-archive"
    index = None
    if os.path.lexists(root):
        ensure_private(root)
        index = _index(root, state, receipt_state)  # Pending blocks even below the limit.
    native_paths, generation_paths = (
        _paths(state / "native-sessions"),
        _paths(state / "process-generations"),
    )
    if max(len(native_paths), len(generation_paths)) < HISTORY_LIMIT:
        return 0
    with owner.ledger._locked():
        records = owner.ledger.records()  # Original lock; no release/reclassification.
        approved, bootstrap_guard = _bootstrap(state, receipt_state, owner.ledger)
        candidates = []
        departed = False
        for native_path in native_paths:
            if not _TOKEN.fullmatch(native_path.stem):
                continue
            generation_path = state / "process-generations" / native_path.name
            try:
                native_raw, native_revision = _read(native_path, 16 * 1024)
                generation_raw, generation_revision = _read(generation_path, 256 * 1024)
                native, generation = _json(native_raw), _json(generation_raw)
                compatible = approved.get(native_path.stem) == {
                    "native_sha256": native_revision["sha256"],
                    "generation_sha256": generation_revision["sha256"],
                }
                if native.get("owner_id") != native_path.stem or not _eligible(
                    native,
                    generation,
                    records,
                    owner.ledger.driver,
                    receipt_state,
                    owner=owner if state == history_root(receipt_state) else None,
                    compatible=compatible,
                ):
                    continue
                departed = departed or native["state"] == "active"
                candidates.append(
                    (
                        native_path,
                        native_raw,
                        native_revision,
                        generation_path,
                        generation_raw,
                        generation_revision,
                    )
                )
            except (OSError, ValueError, KeyError, TypeError):
                continue  # Invalid/unverifiable rows stay in their original locations.
            if len(candidates) == ARCHIVE_BATCH:
                break
        if not candidates:
            raise RuntimeError(
                "Process generation history full; no source-final stateless metadata is eligible for archival"
            )
        references = None
        if departed:
            if not guards or not recovery_held or not hasattr(owner.ledger, "directory"):
                raise RuntimeError(
                    "Departed metadata requires original directory and ledger guards"
                )
            _private_frontend(guards, state)
            references = _references(owner.ledger)
            if [r.model_dump(mode="json") for r in owner.ledger.records()] != [
                r.model_dump(mode="json") for r in records
            ]:
                raise RuntimeError("Metadata resource references changed; preserve without retry")
        if index is None:
            ensure_private(root)
            if any(root.iterdir()):
                raise RuntimeError("Unindexed metadata archive exists; preserve without adoption")
            index = {
                "schema_version": 1,
                "state_root": str(state),
                "native_state_root": str(receipt_state),
                "transactions": [],
                "retained_bytes": 0,
            }
        size = 2 * sum(len(row[1]) + len(row[4]) for row in candidates)
        if (
            len(index["transactions"]) >= ARCHIVE_TRANSACTIONS
            or index["retained_bytes"] + size > ARCHIVE_BYTES
        ):
            raise RuntimeError("Metadata archive capacity reached; retain original evidence")
        identifier = uuid.uuid4().hex
        transaction = root / identifier
        if os.path.lexists(transaction):
            raise ValueError("Metadata archive identity collision")
        entry = {"id": identifier, "state": "pending"}
        if references is not None and _references(owner.ledger) != references:
            raise RuntimeError("Metadata references changed; preserve without retry")
        if bootstrap_guard and _read(bootstrap_guard[0], 128 * 1024)[1] != bootstrap_guard[1]:
            raise RuntimeError("Metadata bootstrap changed; preserve without retry")
        index["transactions"].append(entry)
        durable_json(root / "index.json", index)  # Intent precedes namespace/data changes.
        ensure_private(transaction)
        ensure_private(transaction / "before-images")
        receipt = {
            "schema_version": 1,
            "state": "pending",
            "files": [],
            "physical_exit_outcome": "unobserved; absent/different is not exit zero",
            "native_or_resource_operations": False,
        }
        for candidate in candidates:
            if references is not None and bootstrap_guard:
                if _read(bootstrap_guard[0], 128 * 1024)[1] != bootstrap_guard[1]:
                    raise RuntimeError("Metadata bootstrap changed; preserve without retry")
            for path, raw, revision in (candidate[:3], candidate[3:]):
                # A cross-directory Windows rename converts inherited security flags.
                # Retain the original file beside its source under a non-JSON suffix;
                # the private transaction maps it and holds a byte-identical before-image.
                destination = path.with_name(path.stem + "." + identifier + ".archived")
                before = transaction / "before-images" / (path.parent.name + "-" + path.name)
                if _read(path, len(raw))[1] != revision or os.path.lexists(destination):
                    raise RuntimeError("Metadata archive revision changed; preserve without retry")
                if guards and any(pin.read() != baseline for pin, baseline in guards.values()):
                    raise PermissionError("Metadata directories changed; preserve without retry")
                with before.open("xb") as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                row = {
                    "original": str(path),
                    "archive": str(destination),
                    "before_image": str(before),
                    "old_revision": revision,
                    "state": "intent",
                }
                receipt["files"].append(row)
                durable_json(transaction / "receipt.json", receipt)
                _move(path, destination, revision, len(raw))  # Atomic, same-volume, no overwrite.
                if _read(destination, len(raw))[1] != revision or before.read_bytes() != raw:
                    raise RuntimeError("Metadata archive readback differs; preserve without retry")
                row.update(state="archived", new_revision=revision)
                durable_json(transaction / "receipt.json", receipt)
        if references is not None and _references(owner.ledger) != references:
            raise RuntimeError("Metadata references changed; preserve without retry")
        if bootstrap_guard and _read(bootstrap_guard[0], 128 * 1024)[1] != bootstrap_guard[1]:
            raise RuntimeError("Metadata bootstrap changed; preserve without retry")
        if guards and any(pin.read() != baseline for pin, baseline in guards.values()):
            raise PermissionError("Metadata directories changed; preserve without retry")
        receipt["state"] = "committed"
        durable_json(transaction / "receipt.json", receipt)
        entry.update(
            state="committed",
            receipt_sha256=_read(transaction / "receipt.json", 128 * 1024)[1]["sha256"],
        )
        index["retained_bytes"] += size
        durable_json(root / "index.json", index)
        return len(candidates)
