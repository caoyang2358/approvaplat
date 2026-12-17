from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import jsonschema
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from .registry import ToolRegistry


class ApprovalClient:
    def __init__(self, base_url: str, service_key: str, ca_file: str, registry: ToolRegistry):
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
        async def trace(request):
            if request.method == "POST":
                body = json.loads(await request.aread())
                if body.get("method") == "tools/call":
                    name = body["params"]["name"]
                    if name in ("submit_reviewed", "get_submission_result"):
                        logging.getLogger(__name__).info("MCP HTTP POST event=%s tool=%s", event_id, name)

        async with (
            httpx.AsyncClient(
                headers=headers, event_hooks={"request": [trace]}, timeout=20.0, follow_redirects=False, verify=self.ca_file, trust_env=False
            ) as http,
            streamable_http_client(self.base_url, http_client=http) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            yield session

    @asynccontextmanager
    async def connected(self, event_id: str, session_id: str, *, internal=False):
        async with self.transport(event_id, session_id) as session:
            remote = await session.list_tools()
            if remote.nextCursor:
                raise RuntimeError("Incomplete assistant catalog")
            tools = [tool.model_dump(mode="json", by_alias=True) for tool in remote.tools]
            revision = (remote.meta or {}).get("com.approvaplat/catalogRevision")
            if not isinstance(revision, str) or not revision:
                raise RuntimeError("MCP returned no signed catalog revision")
            yield session, self.registry.discover(tools, revision, event_id, internal=internal)

    async def invoke(self, session, entry, arguments):
        result = await session.call_tool(
            entry.name,
            arguments,
            meta={
                "com.approvaplat/contractVersion": self.registry.signed_version,
                "com.approvaplat/schemaDigest": entry.digest,
            },
        )
        if not isinstance(result.structuredContent, dict):
            raise TypeError("MCP returned no verified result")
        self.check_result(entry, arguments, result.structuredContent)
        if result.isError != ("error" in result.structuredContent):
            raise RuntimeError("MCP status disagrees with its structured result")
        return result.structuredContent

    @staticmethod
    def check_result(entry, args, result):
        jsonschema.validate(result, entry.output, format_checker=jsonschema.FormatChecker())
        if "error" in result:
            return
        if entry.access == 'internal' and result['operationId'] != args['operationId']:
            raise ValueError('Mismatched operation')
        if entry.name == "describe_start_form" and any(
            args[k] != result[k] for k in ("definitionId", "deploymentId")
        ):
            raise ValueError("Mismatched deployment")
        if entry.name == "read_my_draft":
            keys = [field["key"] for field in result["fields"]]
            saved = set(result["values"]) | {a["field"] for a in result["attachments"] if a["field"]}
            if len(keys) != len(saved) or set(keys) != saved:
                raise ValueError("Draft field descriptions do not match saved values")
        if entry.name == "prepare_review" and result["revision"] != args["expectedRevision"]:
            raise ValueError("Mismatched review revision")
        if entry.name in ("read_my_draft", "patch_draft", "prepare_review") and result["draftId"] != args["draftId"]:
            raise ValueError("Mismatched draft")
        if entry.name == "patch_draft" and result["revision"] not in (
            args["expectedRevision"],
            args["expectedRevision"] + 1,
        ):
            raise ValueError("Mismatched revision")
        if entry.name == "list_my_drafts":
            from datetime import datetime

            rows = result["items"]
            order = [(datetime.fromisoformat(r["updatedAt"]), r["draftId"]) for r in rows]
            if (
                len(rows) != result["total"]
                or len({i for _, i in order}) != len(rows)
                or order != sorted(order, reverse=True)
            ):
                raise ValueError("Incomplete draft list")

    async def list_startable(
        self, event_id: str, session_id: str, arguments: dict[str, Any], can_call: bool
    ) -> dict[str, Any]:
        async with self.connected(event_id, session_id) as (session, allowed):
            entry = next((item for item in allowed if item.name == "list_startable_processes"), None)
            if not can_call:
                raise PermissionError("No startable catalog permission")
            if entry is None:
                raise RuntimeError("Signed startable-process tool is unavailable")
            value = await self.invoke(session, entry, arguments)
            if "error" in value:
                raise RuntimeError("MCP read failed")
            return value
