from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

import httpx
import jsonschema
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from .registry import CatalogEntry, ToolRegistry


class ApprovalClient:
    def __init__(self, base_url: str, service_key: str, ca_file: str,
                 registry: ToolRegistry):
        self.base_url = base_url.rstrip("/") + "/internal/assistant/mcp"
        self.service_key = service_key
        self.ca_file = ca_file
        self.registry = registry

    @asynccontextmanager
    async def transport(self, event_id: str, session_id: str) -> AsyncIterator[ClientSession]:
        headers = {
            "X-Approva-Service-Key": self.service_key,
            "X-Approva-Event-Ref": event_id,
            "X-Approva-Session": session_id,
            "Accept": "application/json, text/event-stream",
        }
        async with httpx.AsyncClient(headers=headers, timeout=20.0,
                                     follow_redirects=False, verify=self.ca_file,
                                     trust_env=False) as http:
            async with streamable_http_client(self.base_url, http_client=http) as (
                read, write, _
            ):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    yield session

    @asynccontextmanager
    async def connected(self, event_id: str, session_id: str):
        async with self.transport(event_id, session_id) as session:
            remote = await session.list_tools()
            tools = [tool.model_dump(mode="json", by_alias=True) for tool in remote.tools]
            revision = (remote.meta or {}).get("com.approvaplat/catalogRevision")
            if not isinstance(revision, str) or not revision:
                raise RuntimeError("MCP returned no signed catalog revision")
            yield session, self.registry.discover(tools, revision, event_id)

    async def invoke(self, session, entry, arguments):
        jsonschema.validate(arguments, entry.java_input)
        result = await session.call_tool(entry.name, arguments, meta={
            "com.approvaplat/contractVersion": self.registry.signed_version,
            "com.approvaplat/schemaDigest": entry.digest,
        })
        if not isinstance(result.structuredContent, dict):
            raise RuntimeError("MCP returned no verified result")
        jsonschema.validate(result.structuredContent, entry.output)
        if result.isError != ("error" in result.structuredContent):
            raise RuntimeError("MCP status disagrees with its structured result")
        return result.structuredContent

    async def list_startable(self, event_id: str, session_id: str,
                             arguments: dict[str, Any], can_call: bool) -> dict[str, Any]:
        async with self.connected(event_id, session_id) as (session, allowed):
            entry = next((item for item in allowed
                          if item.name == "list_startable_processes"), None)
            if not can_call:
                raise PermissionError("No startable catalog permission")
            if entry is None:
                raise RuntimeError("Signed startable-process tool is unavailable")
            value = await self.invoke(session, entry, arguments)
            if "error" in value:
                raise RuntimeError("MCP read failed")
            return value
