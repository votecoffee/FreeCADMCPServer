"""App-owned MCP 2.3 stdio pumps with completed-frame lifetime boundaries.

Descriptor claims/restoration remain the pinned SDK's single shared authority.
Only the application pumps and server entry are replaced; SDK files are untouched.
"""

import sys
from contextlib import asynccontextmanager

import anyio
import anyio.lowlevel
import mcp_types as types
from mcp.server import MCPServer
from mcp.server.stdio import (
    _claim_fd,
    _open_stdin_diversion,
    _open_stdout_diversion,
    _UnownedTextWrapper,
)
from mcp.shared._context_streams import create_context_streams
from mcp.shared.message import SessionMessage


@asynccontextmanager
async def stdio_server(stdin=None, stdout=None):
    """Keep FD 0/1 ownership and UTF-8 behavior while dropping delivered frames."""
    restore_stdin = restore_stdout = None
    try:
        if not stdin:
            buffer, restore_stdin = _claim_fd(0, sys.stdin, "rb", _open_stdin_diversion)
            stdin = anyio.wrap_file(_UnownedTextWrapper(buffer, encoding="utf-8", errors="replace"))
        if not stdout:
            buffer, restore_stdout = _claim_fd(1, sys.stdout, "wb", _open_stdout_diversion)
            stdout = anyio.wrap_file(_UnownedTextWrapper(buffer, encoding="utf-8"))
        read_writer, read_stream = create_context_streams[SessionMessage | Exception](0)
        write_stream, write_reader = create_context_streams[SessionMessage](0)

        async def stdin_reader():
            try:
                async with read_writer:
                    while True:
                        line = message = session_message = None
                        try:
                            # AsyncFile.__aiter__ retains its yielded line while
                            # awaiting the next read. Use readline directly.
                            line = await stdin.readline()
                            if not line:
                                break
                            try:
                                message = types.jsonrpc_message_adapter.validate_json(
                                    line, by_name=False
                                )
                            except Exception as exc:
                                await read_writer.send(exc)
                                continue
                            session_message = SessionMessage(message)
                            await read_writer.send(session_message)
                        finally:
                            line = message = session_message = None
            except anyio.ClosedResourceError:
                await anyio.lowlevel.checkpoint()

        async def stdout_writer():
            try:
                async with write_reader:
                    while True:
                        session_message = encoded = None
                        try:
                            try:
                                session_message = await write_reader.receive()
                            except anyio.EndOfStream:
                                break
                            encoded = session_message.message.model_dump_json(
                                by_alias=True, exclude_unset=True
                            )
                            await stdout.write(encoded + "\n")
                            await stdout.flush()
                        finally:
                            session_message = encoded = None
                            # This consumer has delivered the sender's work; its
                            # request context must not become idle transport state.
                            write_reader.last_context = None
            except anyio.ClosedResourceError:
                await anyio.lowlevel.checkpoint()

        async with anyio.create_task_group() as group:
            group.start_soon(stdin_reader)
            group.start_soon(stdout_writer)
            yield read_stream, write_stream
    finally:
        if restore_stdout is not None:
            restore_stdout()
        if restore_stdin is not None:
            restore_stdin()


class AppMCPServer(MCPServer):
    """Use application stdio pumps; all SDK dispatch/lifespans stay unchanged."""

    async def run_stdio_async(self) -> None:
        async with stdio_server() as (read_stream, write_stream):
            await self._lowlevel_server.run(
                read_stream,
                write_stream,
                self._lowlevel_server.create_initialization_options(),
            )
