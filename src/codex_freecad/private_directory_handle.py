"""Create/open through a retained parent, returning the original Windows handle.

NtCreateFile applies the descriptor only to a new object; never ACL-repair a path.
https://learn.microsoft.com/en-us/windows/win32/api/winternl/nf-winternl-ntcreatefile
"""


def ordinary_name(name):
    reserved = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
        prefix + digit for prefix in ("COM", "LPT") for digit in "0123456789¹²³"
    }
    if (
        not isinstance(name, str)
        or not name
        or name.endswith((".", " "))
        or any(ord(char) < 32 or char in '<>:"/\\|?*' for char in name)
        or name.split(".", 1)[0].upper() in reserved
    ):
        raise ValueError("Private metadata name must be one ordinary directory component")
    raw = name.encode("utf-16le")
    if len(raw) > 65532:
        raise ValueError("Private metadata directory name is too long")
    return raw


def open_child(parent, name, *, create, user_sid):
    import ctypes as c
    from ctypes import wintypes as w

    import ntsecuritycon
    import pywintypes
    import win32api
    import win32con
    import win32security

    raw = ordinary_name(name)

    class UnicodeString(c.Structure):
        _fields_ = [("length", w.USHORT), ("maximum", w.USHORT), ("buffer", c.c_void_p)]

    class ObjectAttributes(c.Structure):
        _fields_ = [
            ("length", w.ULONG),
            ("root", w.HANDLE),
            ("name", c.POINTER(UnicodeString)),
            ("attributes", w.ULONG),
            ("security", c.c_void_p),
            ("quality", c.c_void_p),
        ]

    class IoStatus(c.Structure):
        _fields_ = [("status_or_pointer", c.c_void_p), ("information", c.c_size_t)]

    name_buffer = c.create_string_buffer(raw + b"\0\0")
    counted = UnicodeString(len(raw), len(raw) + 2, c.addressof(name_buffer))
    security = None
    if create:
        descriptor = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
            f"O:{user_sid}D:P(A;OICI;FA;;;{user_sid})(A;OICI;FA;;;SY)",
            win32security.SDDL_REVISION_1,
        )
        security = c.create_string_buffer(bytes(descriptor))
    attributes = ObjectAttributes(
        c.sizeof(ObjectAttributes),
        int(parent),
        c.pointer(counted),
        0x40,  # OBJ_CASE_INSENSITIVE; no OBJ_INHERIT.
        c.addressof(security) if security is not None else None,
        None,
    )
    native = c.WinDLL("ntdll", use_last_error=True)
    native.NtCreateFile.argtypes = [
        c.POINTER(w.HANDLE),
        w.ULONG,
        c.POINTER(ObjectAttributes),
        c.POINTER(IoStatus),
        c.c_void_p,
        w.ULONG,
        w.ULONG,
        w.ULONG,
        w.ULONG,
        c.c_void_p,
        w.ULONG,
    ]
    native.NtCreateFile.restype = w.LONG
    native.RtlNtStatusToDosError.argtypes = [w.LONG]
    native.RtlNtStatusToDosError.restype = w.ULONG
    handle, result = w.HANDLE(), IoStatus()
    status = native.NtCreateFile(
        c.byref(handle),
        win32con.READ_CONTROL
        | win32con.SYNCHRONIZE
        | ntsecuritycon.FILE_READ_ATTRIBUTES
        | ntsecuritycon.FILE_LIST_DIRECTORY,
        c.byref(attributes),
        c.byref(result),
        None,
        win32con.FILE_ATTRIBUTE_DIRECTORY,
        # LIST_DIRECTORY participates in share checks. Exclude delete to fence
        # rename; write sharing is required by atomic child-file replacement.
        win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE,
        3 if create else 1,  # FILE_OPEN_IF / FILE_OPEN; never overwrite.
        0x00200021,  # DIRECTORY | OPEN_REPARSE_POINT | SYNCHRONOUS_IO_NONALERT.
        None,
        0,
    )
    if status != 0 or result.information not in {1, 2} or not handle.value:
        if handle.value:
            win32api.CloseHandle(handle.value)
        if status < 0:
            raise c.WinError(native.RtlNtStatusToDosError(status))
        raise OSError("Unexpected private directory create/open completion")
    try:
        return pywintypes.HANDLE(handle.value), result.information == 2
    except BaseException:
        win32api.CloseHandle(handle.value)
        raise
