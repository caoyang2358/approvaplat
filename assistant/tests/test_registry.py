from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
