from __future__ import annotations

import asyncio
import contextvars
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn

from assistant import server
from assistant import client as client_module
import httpx


gate_directory = Path(os.environ["ASSISTANT_T1_GATE_DIR"])
trace_path = Path(os.environ["ASSISTANT_T1_TRACE_FILE"])
gate_directory.mkdir(parents=True, exist_ok=True)
original_connected = server.client.connected
original_java_context = server.java_context
original_client_session = client_module.ClientSession
original_httpx_client = httpx.AsyncClient
active_event = contextvars.ContextVar("assistant_t1_event", default="")
active_session = contextvars.ContextVar("assistant_t1_session", default="")


class TracedClientSession:
    def __init__(self, read_stream: Any, write_stream: Any):
        self.delegate = original_client_session(read_stream, write_stream)
        self.event_id = active_event.get()
        self.session_id = active_session.get()

    async def __aenter__(self):
        await self.delegate.__aenter__()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, traceback: Any) -> Any:
        return await self.delegate.__aexit__(exc_type, exc, traceback)

    async def initialize(self):
        try:
            value = await self.delegate.initialize()
            record("initialize", self.event_id, self.session_id, True)
            return value
        except Exception:
            record("initialize", self.event_id, self.session_id, False)
            raise

    async def send_notification(self, *args: Any, **kwargs: Any):
        try:
            value = await self.delegate.send_notification(*args, **kwargs)
            record("notifications/initialized", self.event_id, self.session_id, True)
            return value
        except Exception:
            record("notifications/initialized", self.event_id, self.session_id, False)
            raise

    async def list_tools(self, *args: Any, **kwargs: Any):
        try:
            value = await self.delegate.list_tools(*args, **kwargs)
            record("tools/list", self.event_id, self.session_id, True,
                   tool_names=[tool.name for tool in value.tools])
            return value
        except Exception:
            record("tools/list", self.event_id, self.session_id, False)
            raise

    async def call_tool(self, *args: Any, **kwargs: Any):
        tool_name = str(args[0]) if args else str(kwargs.get("name", ""))
        try:
            value = await self.delegate.call_tool(*args, **kwargs)
            record("tools/call", self.event_id, self.session_id, not value.isError,
                   tool_name)
            return value
        except Exception:
            record("tools/call", self.event_id, self.session_id, False, tool_name)
            raise


def record(method: str, event_id: str, session_id: str, success: bool,
           tool_name: str = "", tool_names: list[str] | None = None,
           kind: str = "outcome", status: int | None = None) -> None:
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    with trace_path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({
            "method": method,
            "eventId": event_id,
            "sessionId": session_id,
            "success": success,
            "toolName": tool_name,
            "toolNames": tool_names or [],
            "kind": kind,
            "status": status,
        }) + "\n")


class TracedHttpxClient(original_httpx_client):
    async def send(self, request: httpx.Request, *, stream: bool = False,
                   auth: Any = httpx.USE_CLIENT_DEFAULT,
                   follow_redirects: Any = httpx.USE_CLIENT_DEFAULT):
        if request.url.path not in (
            "/internal/assistant/context", "/internal/assistant/mcp"
        ) or request.method != "POST":
            return await super().send(request, stream=stream, auth=auth,
                                      follow_redirects=follow_redirects)
        try:
            payload = json.loads(await request.aread())
            method = ("employee-context" if request.url.path.endswith("/context")
                      else str(payload.get("method", "unknown")))
            params = payload.get("params") or {}
            tool_name = str(params.get("name", "")) if method == "tools/call" else ""
        except (json.JSONDecodeError, AttributeError, TypeError):
            method = "invalid-json-rpc"
            tool_name = ""
        try:
            response = await super().send(request, stream=stream, auth=auth,
                                          follow_redirects=follow_redirects)
        except Exception:
            record(method, request.headers.get("x-approva-event-ref", ""),
                   request.headers.get("x-approva-session", ""), False,
                   tool_name, kind="transport")
            raise
        record(method, request.headers.get("x-approva-event-ref", ""),
               request.headers.get("x-approva-session", ""), response.is_success,
               tool_name, kind="transport", status=response.status_code)
        return response


async def gated_java_context(delivery: Any) -> dict[str, Any]:
    fault_gate = gate_directory / "identity-outage-enabled"
    if fault_gate.exists():
        marker = gate_directory / f"context-pending-{delivery.eventId}.json"
        marker.write_text(json.dumps({
            "eventId": delivery.eventId,
            "sessionId": delivery.sessionId,
        }), encoding="utf-8")
        release = gate_directory / f"release-context-{delivery.eventId}"
        while not release.exists():
            await asyncio.sleep(0.05)
        try:
            context = await original_java_context(delivery)
        except Exception:
            (gate_directory / f"context-denied-{delivery.eventId}").write_text(
                "denied", encoding="utf-8"
            )
            raise
        return context
    context = await original_java_context(delivery)
    marker = gate_directory / f"authorized-{delivery.eventId}.json"
    marker.write_text(json.dumps({
        "eventId": delivery.eventId,
        "sessionId": delivery.sessionId,
    }), encoding="utf-8")
    release = gate_directory / f"release-authorized-{delivery.eventId}"
    while not release.exists():
        await asyncio.sleep(0.05)
    return context


@asynccontextmanager
async def gated_connected(event_id: str, session_id: str):
    event_token = active_event.set(event_id)
    session_token = active_session.set(session_id)
    try:
        async with original_connected(event_id, session_id) as (session, allowed):
            marker = gate_directory / f"discovered-{event_id}.json"
            marker.write_text(json.dumps({"eventId": event_id, "sessionId": session_id}),
                              encoding="utf-8")
            release = gate_directory / f"release-{event_id}"
            while not release.exists():
                await asyncio.sleep(0.05)
            yield session, allowed
    finally:
        active_session.reset(session_token)
        active_event.reset(event_token)


client_module.ClientSession = TracedClientSession
httpx.AsyncClient = TracedHttpxClient
server.client.connected = gated_connected
server.java_context = gated_java_context

if __name__ == "__main__":
    uvicorn.run(server.app, host="127.0.0.1",
                port=int(os.environ.get("ASSISTANT_SERVER_PORT", "18444")),
                ssl_certfile=server.settings.tls_certfile,
                ssl_keyfile=server.settings.tls_keyfile,
                access_log=False)
