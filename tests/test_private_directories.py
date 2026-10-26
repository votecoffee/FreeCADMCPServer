"""Actual handle/policy races on disposable Windows directories; no MCP or CAD."""

import os
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

private_directory = pytest.importorskip("universal_tools.management").private_directory
private_directories = pytest.importorskip("codex_freecad.private_directories")
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows managed metadata handles")


@pytest.fixture
def no_repairs(monkeypatch):
    import win32security

    def forbidden(*args):
        pytest.fail("Existing object permissions must not be rewritten")

    monkeypatch.setattr(win32security, "SetNamedSecurityInfo", forbidden)
    monkeypatch.setattr(win32security, "SetSecurityInfo", forbidden)


def test_existing_private_directory_is_validated_without_acl_rewrites(tmp_path, no_repairs):
    # Build the fixture without using an ACL writer hidden by no_repairs.
    pin = private_directories._create_private(tmp_path / "private")
    pin.close()
    path = tmp_path / "private"
    payload = path / "original.txt"
    payload.write_bytes(b"Preserved test evidence")
    before = private_directories._read(path)
    private_directories.ensure_private(path)
    private_directories.ensure_private(path)
    assert private_directories._read(path) == before
    assert payload.read_bytes() == b"Preserved test evidence"


def test_retained_directory_cannot_be_replaced_after_pin(tmp_path):
    path, retained = tmp_path / "private", tmp_path / "retained"
    private_directories.ensure_private(path)
    before = private_directories._read(path)
    with pytest.raises(OSError) as error:
        path.rename(retained)
    assert error.value.winerror == 32
    private_directories.ensure_private(path)
    assert private_directories._read(path) == before
    assert not retained.exists()


def change_dacl(path):
    import ntsecuritycon
    import win32security

    descriptor = win32security.GetNamedSecurityInfo(
        str(path), win32security.SE_FILE_OBJECT, win32security.DACL_SECURITY_INFORMATION
    )
    acl = descriptor.GetSecurityDescriptorDacl()
    acl.AddAccessAllowedAceEx(
        win32security.ACL_REVISION_DS,
        0,
        ntsecuritycon.FILE_GENERIC_READ,
        win32security.CreateWellKnownSid(win32security.WinWorldSid),
    )
    win32security.SetNamedSecurityInfo(
        str(path),
        win32security.SE_FILE_OBJECT,
        win32security.DACL_SECURITY_INFORMATION | win32security.PROTECTED_DACL_SECURITY_INFORMATION,
        None,
        None,
        acl,
        None,
    )


def test_permission_drift_is_refused_without_automatic_repair(tmp_path, monkeypatch):
    path = tmp_path / "private"
    private_directories.ensure_private(path)
    change_dacl(path)
    before = private_directories._read(path)
    assert not before[1]
    monkeypatch.setattr(private_directories, "_create_private", lambda p: pytest.fail("Repinned"))
    with pytest.raises(PermissionError, match="identity or permissions"):
        private_directories.ensure_private(path)
    assert private_directories._read(path) == before


def test_existing_foreign_dacl_is_not_repaired_on_first_use(tmp_path, no_repairs):
    path = tmp_path / "untrusted"
    path.mkdir()
    payload = path / "evidence.txt"
    payload.write_bytes(b"Foreign evidence")
    before = private_directories._read(path)
    assert not before[1]
    with pytest.raises(PermissionError, match="Foreign metadata directory"):
        private_directories.ensure_private(path)
    assert private_directories._read(path) == before
    assert payload.read_bytes() == b"Foreign evidence"
    assert path not in private_directories._pins


@pytest.mark.parametrize("already_pinned", [False, True])
def test_foreign_owner_is_refused_without_takeover(
    tmp_path, monkeypatch, no_repairs, already_pinned
):
    import win32security

    path = tmp_path / "foreign-owner-view"
    created = private_directories._create_private(path)
    created.close()
    if already_pinned:
        private_directories.ensure_private(path)
    getter = win32security.GetSecurityInfo

    class ForeignOwner:
        def __init__(self, descriptor):
            self.descriptor = descriptor

        def GetSecurityDescriptorOwner(self):
            return win32security.CreateWellKnownSid(win32security.WinWorldSid)

        def GetSecurityDescriptorDacl(self):
            return self.descriptor.GetSecurityDescriptorDacl()

        def GetSecurityDescriptorControl(self):
            return self.descriptor.GetSecurityDescriptorControl()

    monkeypatch.setattr(win32security, "GetSecurityInfo", lambda *args: ForeignOwner(getter(*args)))
    message = "identity or permissions" if already_pinned else "Foreign metadata directory"
    with pytest.raises(PermissionError, match=message):
        private_directories.ensure_private(path)
    assert (path in private_directories._pins) == already_pinned


@pytest.mark.parametrize("equally_private", [False, True])
def test_faithful_create_to_first_pin_swap_is_prevented(
    tmp_path, monkeypatch, equally_private, no_repairs
):
    target, retained, foreign = (tmp_path / name for name in ("target", "retained", "foreign"))
    if equally_private:
        created = private_directories._create_private(foreign)
        created.close()
    else:
        foreign.mkdir()
    payload = foreign / "evidence.txt"
    payload.write_bytes(b"Preexisting replacement evidence")
    foreign_before = private_directories._read(foreign)
    create, attempts = private_directories._create_private, []

    def swap_after_create(path):
        pin = create(path)  # Original handle is already retained at native creation completion.
        original_identity = pin.nodes[-1][1]
        with pytest.raises(OSError) as error:
            path.rename(retained)
        assert error.value.winerror == 32
        attempts.append(original_identity)
        return pin

    monkeypatch.setattr(private_directories, "_create_private", swap_after_create)
    private_directories.ensure_private(target)
    assert len(attempts) == 1
    assert private_directories._read(target)[0][0] == attempts[0]
    assert attempts[0] != foreign_before[0][0]
    assert not retained.exists()
    assert private_directories._read(foreign) == foreign_before
    assert payload.read_bytes() == b"Preexisting replacement evidence"


def test_parent_swap_is_prevented_before_child_open(tmp_path, monkeypatch):
    parent, foreign = tmp_path / "parent", tmp_path / "foreign"
    parent.mkdir()
    foreign.mkdir()
    payload = foreign / "evidence.txt"
    payload.write_bytes(b"Foreign parent")
    foreign_before = private_directories._read(foreign)
    opened, attempts = private_directories.open_child, []

    def swap_before_child(handle, name, **kwargs):
        if name == "leaf" and not attempts:
            with pytest.raises(OSError) as error:
                parent.rename(tmp_path / "retained-parent")
            assert error.value.winerror == 32
            attempts.append(True)
        return opened(handle, name, **kwargs)

    monkeypatch.setattr(private_directories, "open_child", swap_before_child)
    private_directories.ensure_private(parent / "leaf")
    assert attempts == [True]
    assert not (foreign / "leaf").exists()
    assert payload.read_bytes() == b"Foreign parent"
    assert private_directories._read(foreign) == foreign_before


@pytest.mark.parametrize("ancestor", [False, True])
def test_preexisting_reparse_is_refused_before_creation(tmp_path, ancestor, no_repairs):
    foreign, link = tmp_path / "foreign", tmp_path / "link"
    foreign.mkdir()
    payload = foreign / "evidence.txt"
    payload.write_bytes(b"Foreign junction target")
    before = private_directories._read(foreign)
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(foreign)],
        capture_output=True,
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    assert result.returncode == 0, result.stderr
    with pytest.raises(ValueError, match="ordinary directory"):
        private_directories.ensure_private(link / "leaf" if ancestor else link)
    assert not (foreign / "leaf").exists()
    assert payload.read_bytes() == b"Foreign junction target"
    assert private_directories._read(foreign) == before


@pytest.mark.parametrize("ancestor", [False, True])
def test_handle_identity_drift_refuses_without_repin(tmp_path, monkeypatch, ancestor):
    path = tmp_path / "parent" / "private"
    private_directories.ensure_private(path)
    pin = private_directories._pins[path]
    selected = pin.nodes[-2 if ancestor else -1][0]
    original = private_directories._identity
    monkeypatch.setattr(
        private_directories,
        "_identity",
        lambda handle: (0, 1) if handle is selected else original(handle),
    )
    with pytest.raises(PermissionError, match="identity or permissions"):
        private_directories.ensure_private(path)
    assert private_directories._pins[path] is pin


def test_closed_creation_handle_is_not_replaced_by_a_fresh_path_read(tmp_path, monkeypatch):
    path, foreign = tmp_path / "target", tmp_path / "equally-private"
    created = private_directories._create_private(foreign)
    created.close()
    before = private_directories._read(foreign)
    create = private_directories._create_private

    def closed_then_swapped(path):
        pin = create(path)
        pin.close()  # Fault injection: a lost original handle must fail closed.
        path.rename(tmp_path / "retained")
        foreign.rename(path)
        return pin

    monkeypatch.setattr(private_directories, "_create_private", closed_then_swapped)
    with pytest.raises(PermissionError, match="pin is closed"):
        private_directories.ensure_private(path)
    assert private_directories._read(path) == before
    assert path not in private_directories._pins


def test_foreign_concurrent_parent_winner_is_not_mutated(tmp_path, monkeypatch, no_repairs):
    parent = tmp_path / "new-parent"
    opened, injected = private_directories.open_child, []

    def foreign_winner(handle, name, **kwargs):
        if name == parent.name and kwargs["create"] and not injected:
            parent.mkdir()  # A foreign-policy winner between FILE_OPEN and FILE_OPEN_IF.
            (parent / "evidence.txt").write_bytes(b"Preserve concurrent foreign winner")
            injected.append(private_directories._read(parent))
        return opened(handle, name, **kwargs)

    monkeypatch.setattr(private_directories, "open_child", foreign_winner)
    with pytest.raises(PermissionError, match="Foreign metadata directory"):
        private_directories.ensure_private(parent / "must-not-create")
    assert len(injected) == 1 and not injected[0][1]
    assert not (parent / "must-not-create").exists()
    assert private_directories._read(parent) == injected[0]
    assert (parent / "evidence.txt").read_bytes() == b"Preserve concurrent foreign winner"


def set_fixture_junction(path, destination):
    """Change only this test's newly created empty directory, without touching its target."""
    import struct

    import win32con
    import win32file

    assert path.parent == destination.parent
    substitute = ("\\??\\" + str(destination)).encode("utf-16le")
    printed = str(destination).encode("utf-16le")
    paths = substitute + b"\0\0" + printed + b"\0\0"
    data = (
        struct.pack(
            "<IHHHHHH",
            0xA0000003,
            8 + len(paths),
            0,
            0,
            len(substitute),
            len(substitute) + 2,
            len(printed),
        )
        + paths
    )
    handle = win32file.CreateFile(
        str(path),
        win32con.GENERIC_WRITE,
        win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE | win32con.FILE_SHARE_DELETE,
        None,
        win32con.OPEN_EXISTING,
        win32file.FILE_FLAG_BACKUP_SEMANTICS | win32file.FILE_FLAG_OPEN_REPARSE_POINT,
        None,
    )
    try:
        win32file.DeviceIoControl(handle, 0x900A4, data, None)
    finally:
        handle.Close()


@pytest.mark.parametrize("first_pin", [False, True])
def test_actual_reparse_drift_refuses_without_touching_target(tmp_path, monkeypatch, first_pin):
    path, foreign = tmp_path / "private", tmp_path / "foreign"
    foreign.mkdir()
    payload = foreign / "evidence.txt"
    payload.write_bytes(b"Foreign reparse target")
    before = private_directories._read(foreign)
    if first_pin:
        create = private_directories._create_private

        def reparse_after_create(path):
            pin = create(path)
            set_fixture_junction(path, foreign)
            return pin

        monkeypatch.setattr(private_directories, "_create_private", reparse_after_create)
    else:
        private_directories.ensure_private(path)
        set_fixture_junction(path, foreign)
    with pytest.raises(ValueError, match="ordinary directory"):
        private_directories.ensure_private(path)
    assert private_directories._read(foreign) == before
    assert payload.read_bytes() == b"Foreign reparse target"


def test_actual_ancestor_reparse_before_descent_does_not_create_foreign_child(
    tmp_path, monkeypatch
):
    parent, foreign = tmp_path / "parent", tmp_path / "foreign"
    foreign.mkdir()
    payload = foreign / "evidence.txt"
    payload.write_bytes(b"Foreign ancestor target")
    before = private_directories._read(foreign)
    opened = private_directories.open_child

    def reparse_after_parent_open(handle, name, **kwargs):
        result = opened(handle, name, **kwargs)
        if name == parent.name and result[1]:
            set_fixture_junction(parent, foreign)
        return result

    monkeypatch.setattr(private_directories, "open_child", reparse_after_parent_open)
    with pytest.raises(ValueError, match="ordinary directory"):
        private_directories.ensure_private(parent / "must-not-create")
    assert not (foreign / "must-not-create").exists()
    assert private_directories._read(foreign) == before
    assert payload.read_bytes() == b"Foreign ancestor target"


def test_pinned_directory_preserves_atomic_child_file_replace(tmp_path):
    import win32api

    path = tmp_path / "private"
    private_directories.ensure_private(path)
    destination = path / "ledger.json"
    for value in (b"first", b"second"):
        temporary = path / "temporary"
        temporary.write_bytes(value)
        temporary.replace(destination)
        assert destination.read_bytes() == value
    for handle, _, _ in private_directories._pins[path].nodes:
        assert not win32api.GetHandleInformation(handle) & 1


@pytest.mark.parametrize("ancestor", [False, True])
def test_reparse_attribute_drift_refuses_without_repin(tmp_path, ancestor, monkeypatch):
    import win32file

    path = tmp_path / "parent" / "private"
    private_directories.ensure_private(path)
    pin = private_directories._pins[path]
    selected = pin.nodes[-2 if ancestor else -1][0]
    original = win32file.GetFileInformationByHandle

    def changed(handle):
        values = list(original(handle))
        if handle is selected:
            values[0] |= 0x400
        return tuple(values)

    monkeypatch.setattr(win32file, "GetFileInformationByHandle", changed)
    with pytest.raises(ValueError, match="ordinary directory"):
        private_directories.ensure_private(path)
    assert private_directories._pins[path] is pin


def test_concurrent_creation_pins_one_winner_without_acl_repair(tmp_path, monkeypatch, no_repairs):
    path = tmp_path / "café 工具 🚀"
    opened = private_directories.open_child
    barrier, guard, completions = threading.Barrier(8), threading.Lock(), []

    def observe(parent, name, **kwargs):
        if name == path.name and not kwargs["create"]:
            barrier.wait(10)
        handle, created = opened(parent, name, **kwargs)
        if name == path.name:
            with guard:
                completions.append((created, private_directories._identity(handle)))
        return handle, created

    monkeypatch.setattr(private_directories, "open_child", observe)

    def create(_):
        pin = private_directories._create_private(path)
        try:
            stamp, valid = pin.read()
            assert valid
            return stamp
        finally:
            pin.close()

    with ThreadPoolExecutor(max_workers=8) as pool:
        stamps = list(pool.map(create, range(8)))
    assert len(set(stamps)) == 1
    assert len(completions) == 8 and sum(row[0] for row in completions) == 1


@pytest.mark.parametrize(
    "name", ["..", "a/b", "a\\b", "a:stream", "leaf.", "leaf ", "NUL", "COM¹.txt"]
)
def test_native_names_cannot_alias_publication_paths(name):
    from codex_freecad.private_directory_handle import ordinary_name

    with pytest.raises(ValueError, match="ordinary"):
        ordinary_name(name)
