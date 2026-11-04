"""Real OS-pipe lifetime probe, with zero native/application dispatch."""

import contextvars
import gc
import io
import json
import os
import weakref

import anyio
import mcp_types as types
from mcp.shared.message import SessionMessage

SIZE = 4 * 1024**2


class Text(str):
    pass


class ContextPayload:
    def __init__(self):
        self.data = "c" * (8 * 1024**2)


async def exercise(provider):
    incoming_trace = contextvars.ContextVar("freecad_stdio_input_trace", default=None)
    outgoing_context = contextvars.ContextVar("freecad_stdio_output_payload", default=None)
    incoming_trace.set("preserved-input-trace")
    raw_refs = []
    serialized_refs = []
    output_wire_refs = []
    references = {}

    class TrackedInput(io.TextIOWrapper):
        def readline(self, *args):
            value = super().readline(*args)
            if value:
                value = Text(value)
                raw_refs.append(weakref.ref(value))
            return value

    class Encoded(Text):
        def __add__(self, suffix):
            value = Text(super().__add__(suffix))
            output_wire_refs.append(weakref.ref(value))
            return value

    class Message(types.JSONRPCResponse):
        def model_dump_json(self, *args, **kwargs):
            value = Encoded(super().model_dump_json(*args, **kwargs))
            serialized_refs.append(weakref.ref(value))
            return value

    incoming_read, incoming_write = os.pipe()
    outgoing_read, outgoing_write = os.pipe()
    source = TrackedInput(io.FileIO(incoming_read, "rb", closefd=True), encoding="utf-8")
    sink = io.TextIOWrapper(io.FileIO(outgoing_write, "wb", closefd=True), encoding="utf-8")
    capture = io.TextIOWrapper(io.FileIO(outgoing_read, "rb", closefd=True), encoding="utf-8")

    def write(data):
        while data:
            count = os.write(incoming_write, data)
            data = data[count:]

    async def input_frame(read, number, size):
        nonlocal incoming_write
        raw = json.dumps(
            {"jsonrpc": "2.0", "id": number, "method": "probe", "params": {"payload": "q" * size}}
        ) + ("" if number == 2 else "\n")

        def deliver():
            write(raw.encode())
            if number == 2:
                os.close(incoming_write)

        async with anyio.create_task_group() as group:
            group.start_soon(anyio.to_thread.run_sync, deliver)
            item = await read.receive()
            assert read.last_context.get(incoming_trace) == "preserved-input-trace"
            assert item.message.id == number and len(item.message.params["payload"]) == size
            if size:
                references["input_session"] = weakref.ref(item)
                references["input_model"] = weakref.ref(item.message)
        if number == 2:
            incoming_write = None

    async def output_frame(write_stream, number, size):
        item = SessionMessage(Message(jsonrpc="2.0", id=number, result={"payload": "r" * size}))
        if size:
            references["output_session"] = weakref.ref(item)
            references["output_model"] = weakref.ref(item.message)
        token = None
        if size:
            blob = ContextPayload()
            references["output_context_payload"] = weakref.ref(blob)
            token = outgoing_context.set(blob)
        try:
            await write_stream.send(item)
        finally:
            if token is not None:
                outgoing_context.reset(token)

    async def collect_output(number, size):
        text = await anyio.to_thread.run_sync(capture.readline)
        value = json.loads(text)
        assert value["id"] == number and len(value["result"]["payload"]) == size

    async def snapshot_refs():
        await anyio.sleep(0.03)
        gc.collect()
        return {
            **{key: ref() is not None for key, ref in references.items()},
            "input_line": raw_refs[0]() is not None,
            "serialized_output": serialized_refs[0]() is not None,
            "output_wire_line": output_wire_refs[0]() is not None,
        }

    try:
        async with provider(stdin=anyio.wrap_file(source), stdout=anyio.wrap_file(sink)) as (
            read,
            write_stream,
        ):
            await input_frame(read, 1, SIZE)
            async with anyio.create_task_group() as group:
                group.start_soon(output_frame, write_stream, 1, SIZE)
                await collect_output(1, SIZE)
            idle = await snapshot_refs()
            # Malformed input must be delivered as an error without pinning the
            # preceding decoded request/result or disabling the same pipe.
            async with anyio.create_task_group() as group:
                group.start_soon(anyio.to_thread.run_sync, write, b"not-json\n")
                error = await read.receive()
                assert isinstance(error, Exception)
                del error
            after_error = await snapshot_refs()
            await input_frame(read, 2, 0)
            async with anyio.create_task_group() as group:
                group.start_soon(output_frame, write_stream, 2, 0)
                await collect_output(2, 0)
            if incoming_write is not None:
                os.close(incoming_write)
                incoming_write = None
            try:
                await read.receive()
            except anyio.EndOfStream:
                pass
            await write_stream.aclose()
        return {
            "after_delivery_idle": idle,
            "after_parse_error_idle": after_error,
            "same_pipe_second_call_passed": True,
            "malformed_input_forwarded": True,
            "final_unterminated_frame_passed": True,
            "input_context_propagated": True,
            "outgoing_context_payload_bytes": 8 * 1024**2,
            "payload_bytes_each": SIZE,
        }
    finally:
        if incoming_write is not None:
            os.close(incoming_write)
        source.close()
        sink.close()
        capture.close()
