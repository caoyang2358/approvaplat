import json
import tempfile
import time
import unittest
from pathlib import Path
from uuid import uuid4

from assistant import executor
from assistant.checkpoint import checkpoint_file, thread_config
from assistant.graph import Run, main_graph
from assistant.registry import CatalogEntry
from assistant.session import advance

DRAFT = str(uuid4())
PATCH = {"draftId": DRAFT, "expectedRevision": 8, "changes": {"fields": {"amount": 0, "urgent": False}}}


def entry(name, access="agent"):
    return CatalogEntry(name, "approval-mcp", access, "合成工具", {}, {}, {}, "digest", "1")


class DraftTests(unittest.IsolatedAsyncioTestCase):
    def test_only_paired_observations_preceding_the_proposal_count(self):
        old = {"id": "old", "role": "assistant", "toolCalls": [{"id": "R", "name": "read_my_draft"}]}
        result = {
            "id": "receipt",
            "role": "tool",
            "toolCallId": "R",
            "result": {"draftId": DRAFT, "revision": 8},
        }
        proposed = {
            "id": "P",
            "role": "assistant",
            "toolCalls": [{"name": "patch_draft", "id": "W", "args": PATCH}],
        }
        write = proposed["toolCalls"][0]
        prepare = lambda messages: executor.prepare(
            write, proposed, entry("patch_draft", "guarded"), "E", messages
        )
        self.assertEqual(prepare([old, proposed, result])[1], "UNVERIFIED_REVISION")
        self.assertEqual(
            prepare([old, {**result, "result": {"draftId": str(uuid4()), "revision": 8}}])[1],
            "UNVERIFIED_REVISION",
        )
        frozen, reason = prepare([old, result, proposed])
        self.assertIsNone(reason)
        binding = frozen["toolCalls"][0]["writeBinding"]
        self.assertEqual(binding["request"], {**PATCH, "requestKey": binding["request"]["requestKey"]})
        self.assertNotIn("writeBinding", write)

    async def test_unknown_then_read_only_proof_never_reopens_write_budget(self):
        catalog = [entry("read_my_draft"), entry("patch_draft", "guarded")]
        outbound, proofs, wire = [], [], []

        async def authorize():
            return {"historyAllowed": True, "allowedMcp": [t.name for t in catalog]}

        async def discover():
            return catalog

        async def invoke(tool, args):
            if tool.name == "read_my_draft":
                return {"draftId": DRAFT, "revision": 8}
            outbound.append(args)
            raise TimeoutError

        async def lookup(call, tool):
            proofs.append(call["writeBinding"])
            if len(proofs) == 3:
                return {"draftId": DRAFT, "revision": 9}

        async def deliver(*args):
            pass

        class Model:
            async def ask(self, body, timeout, mid, ids):
                wire.append(body)
                assert "requestKey" not in json.dumps(body)
                if mid.endswith("/1"):
                    calls = [{"id": mid[1] + "R", "name": "read_my_draft", "args": {"draftId": DRAFT}}]
                elif mid == "E1/model/2":
                    calls = [{"id": c, "name": "patch_draft", "args": PATCH} for c in ("W", "blocked")]
                else:
                    return {"id": mid, "role": "assistant", "content": "核对"}
                return {"id": mid, "role": "assistant", "toolCalls": calls}

        with tempfile.TemporaryDirectory() as tmp:
            async with checkpoint_file(Path(tmp) / "db") as saver:
                graph = main_graph(saver)
                session = str(uuid4())
                for event in ("E1", "E2"):
                    run = Run(
                        event,
                        time.time(),
                        time.time() + 180,
                        authorize,
                        discover,
                        invoke,
                        deliver,
                        Model(),
                        lookup=lookup,
                    )
                    await advance(graph, saver, session, run, "已保存吗", None)
                head = await graph.aget_state(thread_config(session))
                self.assertEqual(len(outbound), 2)
                self.assertEqual(outbound[0], outbound[1])
                self.assertEqual(proofs, [{"inputEventId": "E1", "request": outbound[0]}] * 3)
                receipts = [m for m in head.values["messages"] if m.get("toolCallId") == "W"]
                self.assertEqual(len(receipts), 1)
                final = json.dumps(wire[-1])
                for status in ("UNKNOWN", "PENDING_WRITE", "CONFIRMED"):
                    self.assertIn(status, final)
