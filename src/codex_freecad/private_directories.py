"""Retain Windows private metadata identities without path-based ACL repair."""

import atexit
import os
import threading
from pathlib import Path

from .private_directory_handle import open_child, ordinary_name

_pins = {}
_mutex = threading.RLock()
_user_sid = None


def _current_sid():
    import win32api
    import win32con
    import win32security

    global _user_sid
    if _user_sid is None:
        token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        try:
            _user_sid = win32security.ConvertSidToStringSid(
                win32security.GetTokenInformation(token, win32security.TokenUser)[0]
            )
        finally:
            token.Close()
    return _user_sid


def _identity(handle):
    import ctypes as c
    from ctypes import wintypes as w

    import win32con
    import win32file

    info = win32file.GetFileInformationByHandle(handle)
    if not info[0] & win32con.FILE_ATTRIBUTE_DIRECTORY or info[0] & 0x400:
        raise ValueError("Private metadata directory must be an ordinary directory")

    class FileId(c.Structure):
        _fields_ = [("volume", c.c_ulonglong), ("identifier", c.c_ubyte * 16)]

    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.GetFileInformationByHandleEx.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD]
    kernel.GetFileInformationByHandleEx.restype = w.BOOL
    identity = FileId()
    if not kernel.GetFileInformationByHandleEx(
        int(handle), 18, c.byref(identity), c.sizeof(identity)
    ):
        raise c.WinError(c.get_last_error())
    index = int.from_bytes(identity.identifier, "little")
    if not index:
        raise ValueError("Private metadata directory identity is unavailable")
    return identity.volume, index


def _policy(handle):
    import ntsecuritycon
    import win32con
    import win32security

    user_sid = _current_sid()
    descriptor = win32security.GetSecurityInfo(
        handle,
        win32security.SE_FILE_OBJECT,
        win32security.DACL_SECURITY_INFORMATION | win32security.OWNER_SECURITY_INFORMATION,
    )
    owner = win32security.ConvertSidToStringSid(descriptor.GetSecurityDescriptorOwner())
    acl = descriptor.GetSecurityDescriptorDacl()
    protected = bool(descriptor.GetSecurityDescriptorControl()[0] & 0x1000)
    entries = []
    if acl is not None:
        for index in range(acl.GetAceCount()):
            ace = acl.GetAce(index)
            if len(ace) != 3:
                entries.append(("unsupported-ace", index))
                continue
            (kind, flags), mask, ace_sid = ace
            entries.append((kind, flags, mask, win32security.ConvertSidToStringSid(ace_sid)))
    flags = win32con.OBJECT_INHERIT_ACE | win32con.CONTAINER_INHERIT_ACE
    expected = {
        (0, flags, ntsecuritycon.FILE_ALL_ACCESS, user_sid),
        (0, flags, ntsecuritycon.FILE_ALL_ACCESS, "S-1-5-18"),
    }
    stamp = owner, protected, frozenset(entries)
    valid = owner == user_sid and protected and len(entries) == 2 and set(entries) == expected
    return stamp, valid


class _Pin:
    def __init__(self):
        self.nodes = []
        self.baseline = None
        self.closed = False

    def append(self, handle, private):
        try:
            identity = _identity(handle)
            self.nodes.append((handle, identity, private))
        except BaseException:
            handle.Close()
            raise

    def read(self):
        if self.closed:
            raise PermissionError("Private metadata directory pin is closed; refusing adoption")
        valid, leaf_policy = True, None
        for handle, identity, private in self.nodes:
            if _identity(handle) != identity:
                raise PermissionError("Private metadata directory identity or permissions changed")
            if private:
                leaf_policy, correct = _policy(handle)
                valid = valid and correct
        for handle, identity, _ in self.nodes:
            if _identity(handle) != identity:
                raise PermissionError(
                    "Private metadata ancestor identity changed during inspection"
                )
        return (self.nodes[-1][1], leaf_policy), valid

    def close(self):
        self.closed = True
        for handle, _, _ in reversed(self.nodes):
            handle.Close()
        self.nodes.clear()


def _open_directory(path, *, create):
    if os.name != "nt":
        raise NotImplementedError("Managed private metadata directories require Windows handles")
    import ntsecuritycon
    import win32con
    import win32file

    path = Path(path).absolute()
    if len(path.drive) != 2 or path.drive[1] != ":" or not path.name:
        raise ValueError("Private metadata requires an ordinary local drive directory")
    for name in path.parts[1:]:
        ordinary_name(name)
    pin = _Pin()
    try:
        anchor = win32file.CreateFile(
            "\\\\?\\" + path.anchor,
            ntsecuritycon.FILE_READ_ATTRIBUTES | ntsecuritycon.FILE_LIST_DIRECTORY,
            win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE,
            None,
            win32con.OPEN_EXISTING,
            win32file.FILE_FLAG_BACKUP_SEMANTICS | win32file.FILE_FLAG_OPEN_REPARSE_POINT,
            None,
        )
        pin.append(anchor, False)
        for index, name in enumerate(path.parts[1:], 1):
            private = index == len(path.parts) - 1
            try:
                handle, _ = open_child(
                    pin.nodes[-1][0], name, create=False, user_sid=_current_sid()
                )
            except FileNotFoundError:
                if not create:
                    raise
                handle, _ = open_child(pin.nodes[-1][0], name, create=True, user_sid=_current_sid())
                private = True  # Verify a concurrent creator's winner too; never repair.
            pin.append(handle, private)
            if private and index < len(path.parts) - 1 and not _policy(handle)[1]:
                # Refuse a foreign concurrent parent winner before creating a child.
                raise PermissionError(
                    "Foreign metadata directory owner or ACL; existing state unchanged"
                )
        return pin
    except BaseException:
        pin.close()
        raise


def _create_private(path):
    return _open_directory(path, create=True)


def _read(path):
    """Read-only inspection without retaining a process-lifetime pin."""
    pin = _open_directory(path, create=False)
    try:
        return pin.read()
    finally:
        pin.close()


def ensure_private(path):
    """Pin original creation/open handles and every ancestor for this process lifetime."""
    path = Path(path).absolute()
    with _mutex:
        pin = _pins.get(path)
        if pin is not None:
            current, valid = pin.read()
            if not valid or current != pin.baseline:
                raise PermissionError("Private metadata directory identity or permissions changed")
            return
        pin = _create_private(path)
        if not isinstance(pin, _Pin):
            raise PermissionError("Private metadata creation did not retain its original handle")
        try:
            current, valid = pin.read()
            if not valid:
                raise PermissionError(
                    "Foreign metadata directory owner or ACL; existing state unchanged"
                )
            pin.baseline = current
            _pins[path] = pin
        except BaseException:
            pin.close()
            raise


def _close_pins():
    with _mutex:
        for pin in _pins.values():
            pin.close()
        _pins.clear()


atexit.register(_close_pins)
