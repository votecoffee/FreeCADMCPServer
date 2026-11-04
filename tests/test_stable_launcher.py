"""Publication integrity checks; synthetic bytes, no native executable or host config."""

import hashlib
from pathlib import Path

import pytest

from codex_freecad import stable_install as install
from codex_freecad.stable_launcher import PINS, selection, sha256


def candidate(root, version):
    for name in ("cwd", "launcher/snapshots", "launcher/backups"):
        (root / name).mkdir(parents=True, exist_ok=True)
    entry = root / "runtimes" / version / "entry.py"
    payload = entry.parent / "runtime"
    payload.mkdir(parents=True)
    (payload / "fixture.py").write_bytes(b"# Never executed\n")
    entry.write_bytes(b"raise RuntimeError('Unit fixture must never execute')\n")
    closure = entry.parent / "closure.json"
    closure.write_bytes(
        install.encoded({"runtime": str(payload), "files": install.inventory(payload)})
    )
    (root / "Start-Mcp.py").write_bytes(
        Path(install.__file__).with_name("stable_launcher.py").read_bytes()
    )
    manifest = {
        "schema_version": 1,
        "application_id": "freecad-mcp-server",
        "package_version": version,
        "profile": "direct-standalone-offline",
        "pins": PINS,
        "entry": entry.relative_to(root).as_posix(),
        "runtime": payload.relative_to(root).as_posix(),
        "args": [],
        "files": {p.relative_to(root).as_posix(): sha256(p) for p in (entry, closure)},
        "stable_entry_sha256": sha256(root / "Start-Mcp.py"),
    }
    raw = install.encoded(manifest)
    snapshot = hashlib.sha256(raw).hexdigest()
    folder = root / "launcher/snapshots" / snapshot
    folder.mkdir()
    (folder / "manifest.json").write_bytes(raw)
    return snapshot, manifest


def test_atomic_update_keeps_prior_selection_and_retained_payloads(tmp_path):
    root = tmp_path / "Installed CAD Î© with spaces"
    first, old = candidate(root, "26.1023.1")
    install.select(root, first, expected_selection="absent")
    previous = (root / "launcher/current.json").read_bytes()
    expected = hashlib.sha256(previous).hexdigest()
    second, new = candidate(root, "26.1023.2")
    assert selection(root)["snapshot"] == first  # Preparation alone never selects.
    install.select(root, second, expected_selection=expected)
    assert selection(root)["snapshot"] == second
    assert (root / "launcher/backups" / (expected + ".json")).read_bytes() == previous
    assert (root / old["entry"]).exists() and (root / new["entry"]).exists()
    with pytest.raises(ValueError, match="concurrently"):
        install.select(root, first, expected_selection=expected)
    assert selection(root)["snapshot"] == second


@pytest.mark.parametrize("part", ["entry", "runtime", "snapshot"])
def test_tampered_candidate_refuses_before_replacing_valid_selection(tmp_path, part):
    first, _ = candidate(tmp_path, "26.1023.1")
    install.select(tmp_path, first, expected_selection="absent")
    previous = (tmp_path / "launcher/current.json").read_bytes()
    second, manifest = candidate(tmp_path, "26.1023.2")
    path = (
        tmp_path / manifest["entry"]
        if part == "entry"
        else tmp_path / manifest["runtime"] / "fixture.py"
        if part == "runtime"
        else tmp_path / "launcher/snapshots" / second / "manifest.json"
    )
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="changed"):
        install.select(tmp_path, second, expected_selection=hashlib.sha256(previous).hexdigest())
    assert (tmp_path / "launcher/current.json").read_bytes() == previous
    assert selection(tmp_path)["snapshot"] == first


def test_interrupted_publication_retains_exact_old_pointer(tmp_path, monkeypatch):
    first, _ = candidate(tmp_path, "26.1023.1")
    install.select(tmp_path, first, expected_selection="absent")
    previous = (tmp_path / "launcher/current.json").read_bytes()
    second, _ = candidate(tmp_path, "26.1023.2")

    def refuse(*args):
        raise OSError("Synthetic interrupted replacement")

    monkeypatch.setattr(install.os, "replace", refuse)
    with pytest.raises(OSError, match="interrupted"):
        install.select(tmp_path, second, expected_selection=hashlib.sha256(previous).hexdigest())
    assert (tmp_path / "launcher/current.json").read_bytes() == previous
    assert selection(tmp_path)["snapshot"] == first


@pytest.mark.parametrize(
    "pointer", [b"{}", b'{"schema_version":true,"snapshot":"x"}', b"invalid json"]
)
def test_malformed_or_missing_selection_never_chooses_another_directory(tmp_path, pointer):
    candidate(tmp_path, "26.1023.1")
    with pytest.raises(FileNotFoundError):
        selection(tmp_path)
    (tmp_path / "launcher/current.json").write_bytes(pointer)
    with pytest.raises((ValueError, KeyError, TypeError)):
        selection(tmp_path)


def test_extra_bytecode_or_payload_files_refuse_selection(tmp_path):
    snapshot, manifest = candidate(tmp_path, "26.1023.1")
    (tmp_path / manifest["runtime"] / "unexpected.pyc").write_bytes(b"unreviewed")
    with pytest.raises(ValueError, match="bytecode"):
        install.select(tmp_path, snapshot, expected_selection="absent")
    assert not (tmp_path / "launcher/current.json").exists()


def test_windows_dll_path_limit_is_checked_before_publication(tmp_path):
    install.require_windows_dll_paths(tmp_path, ["package/native.pyd"])
    deep = tmp_path / ("x" * 200)
    with pytest.raises(ValueError, match="shorter installation root"):
        install.require_windows_dll_paths(deep, ["package/native.pyd"])


def legacy_candidate(root, *, crlf=False, entry_version="v1"):
    from codex_freecad.stable_launcher import PREVIOUS_PINS

    _, manifest = candidate(root, "26.1103.112505")
    old = (
        Path(__file__)
        .with_name("fixtures")
        .joinpath(f"stable_entry_{entry_version}.py.txt")
        .read_bytes()
        .replace(b"\r\n", b"\n")
    )
    if crlf:
        old = old.replace(b"\n", b"\r\n")
    (root / "Start-Mcp.py").write_bytes(old)
    pins = (
        PREVIOUS_PINS
        if entry_version == "v1"
        else {"mcp": "2.3.0", "universal-codex-tools": "26.1103.174507"}
    )
    manifest.update(pins=pins, stable_entry_sha256=hashlib.sha256(old).hexdigest())
    raw = install.encoded(manifest)
    revision = hashlib.sha256(raw).hexdigest()
    folder = root / "launcher/snapshots" / revision
    folder.mkdir()
    (folder / "manifest.json").write_bytes(raw)
    install.select(root, revision, expected_selection="absent")
    return old, revision, selection(root)["selection_sha256"]


@pytest.mark.parametrize("crlf", [False, True])
@pytest.mark.parametrize("entry_version", ["v1", "v2"])
def test_reviewed_launcher_upgrade_preserves_selection_and_rollback_payload(
    tmp_path, crlf, entry_version
):
    old, revision, expected = legacy_candidate(tmp_path, crlf=crlf, entry_version=entry_version)
    before_pointer = (tmp_path / "launcher/current.json").read_bytes()
    receipt = install.upgrade_launcher(tmp_path, expected_selection=expected)
    assert receipt["changed"] and Path(receipt["backup"]).read_bytes() == old
    assert (tmp_path / "launcher/current.json").read_bytes() == before_pointer
    assert selection(tmp_path)["snapshot"] == revision
    assert install.upgrade_launcher(tmp_path, expected_selection=expected) == {"changed": False}
    next_revision, _ = candidate(tmp_path, "26.1103.180000")
    install.select(tmp_path, next_revision, expected_selection=expected)
    # Explicit rollback still validates the retained old closure through the new entry.
    install.select(tmp_path, revision, expected_selection=selection(tmp_path)["selection_sha256"])
    assert selection(tmp_path)["snapshot"] == revision


@pytest.mark.parametrize("entry_version", ["v1", "v2"])
def test_previous_entry_is_only_accepted_with_its_reviewed_pin_pair(tmp_path, entry_version):
    _, revision, expected = legacy_candidate(tmp_path, entry_version=entry_version)
    original = (tmp_path / "launcher/current.json").read_bytes()
    manifest = selection(tmp_path)["manifest"]
    wrong = "26.1103.174507" if entry_version == "v1" else "0.20.0"
    manifest["pins"] = {"mcp": "2.3.0", "universal-codex-tools": wrong}
    raw = install.encoded(manifest)
    bad_revision = hashlib.sha256(raw).hexdigest()
    folder = tmp_path / "launcher/snapshots" / bad_revision
    folder.mkdir()
    (folder / "manifest.json").write_bytes(raw)
    with pytest.raises(ValueError, match="reviewed pins"):
        install.select(tmp_path, bad_revision, expected_selection=expected)
    assert (tmp_path / "launcher/current.json").read_bytes() == original
    assert selection(tmp_path)["snapshot"] == revision


def test_launcher_upgrade_rejects_stale_or_changed_entry_before_writing(tmp_path):
    old, _, expected = legacy_candidate(tmp_path)
    with pytest.raises(ValueError, match="Selection changed"):
        install.upgrade_launcher(tmp_path, expected_selection="0" * 64)
    assert (tmp_path / "Start-Mcp.py").read_bytes() == old
    (tmp_path / "Start-Mcp.py").write_bytes(old + b"# changed\n")
    with pytest.raises(ValueError, match="Stable entry"):
        install.upgrade_launcher(tmp_path, expected_selection=expected)
    assert (tmp_path / "Start-Mcp.py").read_bytes() == old + b"# changed\n"


def test_interrupted_launcher_upgrade_keeps_original_entry_and_pointer(tmp_path, monkeypatch):
    old, revision, expected = legacy_candidate(tmp_path)

    def refuse(*args):
        raise OSError("synthetic entry replacement interruption")

    monkeypatch.setattr(install.os, "replace", refuse)
    with pytest.raises(OSError, match="interruption"):
        install.upgrade_launcher(tmp_path, expected_selection=expected)
    assert (tmp_path / "Start-Mcp.py").read_bytes() == old
    assert selection(tmp_path)["snapshot"] == revision
