from __future__ import annotations

import copy
import json
import os
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from assistant.registry import CatalogError, ToolRegistry


ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / "docs/specs/travel-expense-assistant/tool-contracts.json"


class ToolRegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = ToolRegistry(str(CONTRACT))
        with CONTRACT.open(encoding="utf-8") as stream:
            self.contract = json.load(stream)

    def test_signed_inventory_accepts_implicit_2020_and_explicit_draft7(self) -> None:
        self.assertEqual(len(self.registry._contract), 11)
        draft7 = self.registry._contract["describe_start_form"]["outputSchema"]
        self.assertEqual(draft7["$schema"], "http://json-schema.org/draft-07/schema#")

    def test_discovery_matches_the_signed_schema_digest_and_hides_internal_tools(self) -> None:
        signed = self.registry._contract["list_startable_processes"]
        input_digest = self.registry._fingerprint(signed["inputSchema"])
        output_digest = self.registry._fingerprint(signed["outputSchema"])
        tool = {
            "name": signed["name"],
            "description": "remote description is not trusted",
            "inputSchema": signed["inputSchema"],
            "outputSchema": signed["outputSchema"],
            "_meta": {
                "com.approvaplat/contractVersion": 1,
                "com.approvaplat/schemaDigest": f"{input_digest}.{output_digest}",
            },
        }
        remote = [tool, {
            "name": "submit_reviewed",
            "inputSchema": {},
            "outputSchema": {},
            "_meta": {"com.approvaplat/contractVersion": 1},
        }]
        entries = self.registry.discover(remote, "catalog-1", "employee-session-event")
        self.assertEqual([entry.name for entry in entries], ["list_startable_processes"])
        self.assertEqual(entries[0].description, signed["description"])

        tampered = copy.deepcopy(tool)
        tampered["_meta"]["com.approvaplat/schemaDigest"] = "0" * 64 + "." + "0" * 64
        self.assertEqual(self.registry.discover([tampered], "catalog-2", "another-event"), [])

    def test_external_schema_references_are_rejected(self) -> None:
        with self.assertRaises(CatalogError):
            self.registry._validate_schema({
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "$ref": "https://example.invalid/schema.json",
            })

    def test_duplicate_json_object_keys_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "contract.json"
            path.write_text('{"contractVersion":1,"contractVersion":1,"tools":[]}', encoding="utf-8")
            with self.assertRaises(CatalogError):
                ToolRegistry(str(path))


class ProductionCatalogTests(unittest.IsolatedAsyncioTestCase):
    async def test_employee_event_passes_every_java_pair_and_preserves_filter(self):
        # Use the production event handler. Substitute only the graph driver and its remote endpoints.
        settings = SimpleNamespace(contract_path=str(CONTRACT), java_base_url="https://localhost",
                                   java_service_key="fixture", java_ca_file="unused")
        with patch("assistant.config.Settings.from_env", return_value=settings):
            from assistant import server

        event = server.Delivery(eventId="11111111-1111-1111-1111-111111111111",
                                sessionId="22222222-2222-2222-2222-222222222222", eventKind="employee_text")
        pairs = [("first:1:1", "one"), ("second:3:2", "two")]
        rows = [{"definitionId": definition, "deploymentId": deployment} for definition, deployment in pairs]

        @asynccontextmanager
        async def transport(event_id, session_id):
            self.assertEqual((event_id, session_id), (event.eventId, event.sessionId))
            yield "scoped MCP"

        async def query(session, entry, args):
            self.assertEqual(session, "scoped MCP")
            subset = rows if args == {} else rows[1:]
            return {"total": len(subset), "items": subset}

        returned = []
        async def drive(graph, saver, session_id, run, content, closed_run, admit):
            for args in ({}, {"processName": "second"}):
                result = await run.invoke(SimpleNamespace(name="list_startable_processes"), args)
                returned.append([(row["definitionId"], row["deploymentId"]) for row in result["items"]])

        auth = {"historyAllowed": True, "content": "合成查询", "delivered": 0, "expires": 10}
        with (patch.dict(os.environ, ASSISTANT_MODEL_DEPLOYMENTS="one", ASSISTANT_SYNTHETIC_ONLY="true"),
              patch.object(server.app, "state", SimpleNamespace(model=None, graph=None, saver=None)),
              patch.object(server, "java_context", AsyncMock(return_value=auth)),
              patch.object(server.client, "transport", transport),
              patch.object(server.client, "invoke", AsyncMock(side_effect=query)) as invoke,
              patch.object(server, "advance", drive)):
            await server.process_text(event)
        self.assertEqual(returned, [pairs, pairs[1:]])
        self.assertEqual([c.args[2] for c in invoke.await_args_list], [{}, {"processName": "second"}])


if __name__ == "__main__":
    unittest.main()
