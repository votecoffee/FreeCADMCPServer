"""Archive closed stateless discovery history; never clean up processes or native work."""

import hashlib
import json
import os
import re
import stat
import uuid
from contextlib import ExitStack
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


def read_generation(state, owner_id):
    """Read the unique original or current generation without moving recovery evidence."""
    if not isinstance(owner_id, str) or not _TOKEN.fullmatch(owner_id):
        raise ValueError("Invalid recovery generation identity")
    matches = []
    with ExitStack() as pins:
        for root in (Path(state), history_root(state)):
            folder = root / "process-generations"
            if not os.path.lexists(folder):
                continue
            if root != Path(state):
                _verify_layout(root, state)
            pin = _open_directory(folder, create=False)
            pins.callback(pin.close)
            pin.read()
            path = folder / (owner_id + ".json")
            if os.path.lexists(path):
                matches.append(path)
        if len(matches) > 1:
            raise RuntimeError("Ambiguous recovery generation; preserve both original records")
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
    with path.open("rb") as stream:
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
        win32con.GENERIC_READ | win32con.DELETE | win32con.READ_CONTROL,
        win32con.FILE_SHARE_READ,
        None,
        win32con.OPEN_EXISTING,
        win32file.FILE_FLAG_OPEN_REPARSE_POINT,
        None,
    )
    try:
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


def _eligible(native, generation, records, driver, state):
    from universal_tools.resources import ProcessIdentity

    if (
        not _NATIVE_KEYS <= set(native) <= (_NATIVE_KEYS | {"metadata_final"})
        or set(generation) != _GENERATION_KEYS
        or not isinstance(native["version"], str)
        or len(native["version"]) > 64
    ):
        return False
    owner_id, identity = native.get("owner_id"), native.get("owner")
    if not isinstance(owner_id, str) or not _TOKEN.fullmatch(owner_id):
        return False
    if ProcessIdentity.model_validate(identity, strict=True).model_dump(mode="json") != identity:
        return False
    if (
        native.get("profile") != "direct-standalone-native"
        or native.get("mode") != "headless"
        or native.get("state") != "closed"
        or type(generation["schema_version"]) is not int
        or generation["schema_version"] != 1
        or generation["owner_id"] != owner_id
        or generation["owner"] != identity
        or generation["lifecycle"] != "closed"
        or generation["inventory"] != "observed-job-membership"
        or generation["observation_policy"] != _OBSERVATION
        or generation["actors"] != [identity]
        or not isinstance(generation["connection_admission"], dict)
        or type(generation["observed_at"]) not in (int, float)
    ):
        return False
    if "metadata_final" in native:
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
    with ExitStack() as pins:
        for path in [
            state,
            receipt_state,
            *(state / name for name in ("native-sessions", "process-generations")),
            receipt_state / "native-receipts",
        ]:
            if os.path.lexists(path):
                pin = _open_directory(path, create=False)
                pins.callback(pin.close)
                pin.read()  # Ordinary retained handles, no ACL repair of existing history.
        return _retain(owner, state, receipt_state)


def _retain(owner, state, receipt_state):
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
        candidates = []
        for native_path in native_paths:
            if not _TOKEN.fullmatch(native_path.stem):
                continue
            generation_path = state / "process-generations" / native_path.name
            try:
                native_raw, native_revision = _read(native_path, 16 * 1024)
                generation_raw, generation_revision = _read(generation_path, 256 * 1024)
                native, generation = _json(native_raw), _json(generation_raw)
                if native.get("owner_id") != native_path.stem or not _eligible(
                    native, generation, records, owner.ledger.driver, receipt_state
                ):
                    continue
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
            for path, raw, revision in (candidate[:3], candidate[3:]):
                # A cross-directory Windows rename converts inherited security flags.
                # Retain the original file beside its source under a non-JSON suffix;
                # the private transaction maps it and holds a byte-identical before-image.
                destination = path.with_name(path.stem + "." + identifier + ".archived")
                before = transaction / "before-images" / (path.parent.name + "-" + path.name)
                if _read(path, len(raw))[1] != revision or os.path.lexists(destination):
                    raise RuntimeError("Metadata archive revision changed; preserve without retry")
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
        receipt["state"] = "committed"
        durable_json(transaction / "receipt.json", receipt)
        entry.update(
            state="committed",
            receipt_sha256=_read(transaction / "receipt.json", 128 * 1024)[1]["sha256"],
        )
        index["retained_bytes"] += size
        durable_json(root / "index.json", index)
        return len(candidates)
