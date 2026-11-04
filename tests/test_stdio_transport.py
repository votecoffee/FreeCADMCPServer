"""Narrow real-pipe checks for the app-owned outer MCP provider."""

import asyncio
import importlib.util
import json
from pathlib import Path

from mcp.server.stdio import stdio_server as sdk_provider

from codex_freecad.stdio_transport import stdio_server


def probe(provider):
    path = Path(__file__).with_name("fixtures") / "stdio_idle_payload.py"
    spec = importlib.util.spec_from_file_location("freecad_stdio_payload_fixture", path)
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    return asyncio.run(fixture.exercise(provider))


def test_exact_sdk_control_demonstrates_last_frames_held_while_pipe_stays_usable(record_property):
    result = probe(sdk_provider)
    assert all(
        value for key, value in result["after_delivery_idle"].items() if key != "output_wire_line"
    )
    record_property("idle_payload_result", json.dumps(result))
    assert result["same_pipe_second_call_passed"] and result["final_unterminated_frame_passed"]


def test_app_provider_reclaims_frames_on_success_and_parse_error_before_next_request(
    record_property,
):
    result = probe(stdio_server)
    record_property("idle_payload_result", json.dumps(result))
    assert result["input_context_propagated"]
    assert result["outgoing_context_payload_bytes"] == 8 * 1024**2
    assert not any(result["after_delivery_idle"].values())
    assert not any(result["after_parse_error_idle"].values())
    assert result["same_pipe_second_call_passed"] and result["malformed_input_forwarded"]
    assert result["final_unterminated_frame_passed"]


def test_output_sender_context_is_released_when_flush_fails():
    import contextvars
    import gc
    import weakref

    import mcp_types as types
    from mcp.shared.message import SessionMessage

    class Payload:
        def __init__(self):
            self.data = "x" * (8 * 1024**2)

    class EmptyInput:
        async def readline(self):
            return ""

    class FailedOutput:
        async def write(self, text):
            pass

        async def flush(self):
            raise OSError("expected isolated flush failure")

    async def exercise():
        sender = contextvars.ContextVar("output_failure_payload", default=None)
        references = []

        async def send(stream):
            payload = Payload()
            references.append(weakref.ref(payload))
            token = sender.set(payload)
            try:
                await stream.send(
                    SessionMessage(types.JSONRPCResponse(jsonrpc="2.0", id=1, result={}))
                )
            finally:
                sender.reset(token)

        try:
            async with stdio_server(stdin=EmptyInput(), stdout=FailedOutput()) as (_, write):
                await send(write)
        except* OSError as errors:
            assert all("flush failure" in str(error) for error in errors.exceptions)
        gc.collect()
        assert references and references[0]() is None

    asyncio.run(exercise())
