"""Disposable Windows child: actual SDK FD claim authority and restoration."""

# ruff: noqa: E402 -- dependency imports follow explicit isolated runtime setup.

import argparse
import ctypes
import json
import msvcrt
import os
import sys
from ctypes import wintypes as W
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--runtime", type=Path, required=True)
parser.add_argument("--source", type=Path)
args = parser.parse_args()
sys.path[:0] = ([str(args.source)] if args.source else []) + [
    str(args.runtime),
    str(args.runtime / "win32"),
    str(args.runtime / "win32/lib"),
]
import anyio
import mcp.server.stdio as sdk
import mcp_types as types
from mcp.shared.message import SessionMessage

from codex_freecad.offline_interpreter import inherited_stdio
from codex_freecad.stdio_transport import stdio_server

inherited_stdio()


async def exercise():
    async with stdio_server() as (read, write):
        assert set(sdk._claims) == {0, 1}
        assert all(sdk._claims[fd].private_fd > 2 for fd in (0, 1))
        assert os.read(0, 1) == b""
        refused = False
        try:
            async with sdk.stdio_server():
                raise AssertionError("Second transport incorrectly acquired descriptors")
        except RuntimeError as exc:
            assert "already claimed" in str(exc)
            refused = True
        request = await read.receive()
        assert request.message.method == "probe"
        os.write(1, b"APP_FD1_DIVERSION_CONTROL\n")
        await write.send(
            SessionMessage(
                types.JSONRPCResponse(
                    jsonrpc="2.0",
                    id=request.message.id,
                    result={"claimed": True, "duplicate_refused": refused, "unicode": "T\u00e9st"},
                )
            )
        )
        try:
            await read.receive()
        except anyio.EndOfStream:
            pass
        await write.aclose()
    assert not sdk._claims


anyio.run(exercise)

k = ctypes.WinDLL("kernel32", use_last_error=True)
k.GetStdHandle.argtypes, k.GetStdHandle.restype = [W.DWORD], W.HANDLE
k.GetFileType.argtypes, k.GetFileType.restype = [W.HANDLE], W.DWORD
for fd, identifier in ((0, -10), (1, -11)):
    assert k.GetStdHandle(W.DWORD(identifier).value) == msvcrt.get_osfhandle(fd)
    assert k.GetFileType(msvcrt.get_osfhandle(fd)) == 3
os.write(1, (json.dumps({"restored": True, "claims_empty": not sdk._claims}) + "\n").encode())
