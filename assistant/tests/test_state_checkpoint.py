"""State contract and separate-process tests, using synthetic inputs only."""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from jsonschema import ValidationError
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send

from assistant.checkpoint import checkpoint_file, thread_config
from assistant.state import STATE, ApplicationState, StateConflict, merge_messages

USER = {"id": "E1", "role": "user", "content": "合成车票"}
PROPOSAL = {"id": "A1", "role": "assistant", "toolCalls": [{"id": "C1", "name": "test_write", "args": {}}]}
BOUND = deepcopy(PROPOSAL)
BOUND["toolCalls"][0]["writeBinding"] = {"inputEventId": "E1", "request": {"requestKey": "K1", "revision": 4}}
RECEIPT = {"id": "T1", "role": "tool", "toolCallId": "C1", "result": {"revision": 5}}


async def worker(path, session, mode):
    config = thread_config(session)
    async with checkpoint_file(Path(path)) as saver:
        graph = StateGraph(ApplicationState)
        graph.add_node(
            "P",
            lambda _: Command(
                update={"messages": [PROPOSAL, BOUND]}, goto=Send("X", {"attempt": 1, "used": 2})
            ),
        )

        async def execute(step):
            head = await app.aget_state(config)
            assert head.next == ("X",) and len(head.tasks) == 1
            assert head.values == {"schemaVersion": 2, "messages": [USER, BOUND]}
            assert step == {"attempt": 1, "used": 2}
            print(json.dumps([head.config["configurable"]["checkpoint_id"], head.tasks[0].id]), flush=True)
            if mode == "crash":
                os._exit(71)
            return {"messages": [RECEIPT]}

        graph.add_node("X", execute)
        graph.add_edge(START, "P")
        graph.add_edge("X", END)
        app = graph.compile(checkpointer=saver)
        state = await app.ainvoke(
            {"schemaVersion": 2, "messages": [USER]} if mode == "crash" else None, config, durability="sync"
        )
        assert state["messages"] == [USER, BOUND, RECEIPT]
        assert not (await app.aget_state(config)).next
        assert not (await app.aget_state(thread_config(str(uuid4())))).values.get("messages")


class StateTests(unittest.TestCase):
    def test_evidence_and_conflicts(self):
        STATE.validate({"schemaVersion": 2, "messages": []})
        state = merge_messages([], [USER, USER, PROPOSAL, BOUND, RECEIPT, dict(RECEIPT, id="duplicate")])
        self.assertEqual(state, [USER, BOUND, RECEIPT])
        self.assertEqual(merge_messages(state, [PROPOSAL]), state)
        tampered = deepcopy(BOUND)
        tampered["toolCalls"][0]["writeBinding"]["request"]["revision"] = 9
        for delta in [
            [dict(USER, content="changed")],
            [tampered],
            [dict(PROPOSAL, id="A2")],
            [dict(RECEIPT, result={"revision": 9})],
            [dict(USER, id="E2", replyTo="missing")],
        ]:
            with self.subTest(delta=delta), self.assertRaises(StateConflict):
                merge_messages(state, delta)
        reply = {"id": "E2", "role": "user", "content": "继续", "replyTo": "A1"}
        selected = {
            "id": "E3",
            "role": "user",
            "uiEvent": {"type": "process_selected", "definitionId": "d1", "deploymentId": "p1"},
        }
        self.assertEqual(merge_messages(state, [reply, selected])[-2:], [reply, selected])
        for root in [
            {"schemaVersion": 2, "messages": [dict(reply, fileRefs=["F1"])]},
            {"schemaVersion": 2, "messages": [], "case": {}},
            {"schemaVersion": 2, "messages": [dict(selected, uiEvent={"type": "submit"})]},
        ]:
            with self.assertRaises(ValidationError):
                STATE.validate(root)

    def test_hard_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            prefix = [
                sys.executable,
                "-m",
                "assistant.tests.test_state_checkpoint",
                str(Path(directory) / "head.sqlite"),
                str(uuid4()),
            ]
            first = subprocess.run([*prefix, "crash"], capture_output=True, timeout=40)
            self.assertEqual(first.returncode, 71, first.stderr)
            second = subprocess.run([*prefix, "recover"], capture_output=True, timeout=40)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertEqual(json.loads(first.stdout), json.loads(second.stdout))

    def test_single_owner(self):
        async def contend(path):
            async with checkpoint_file(path):
                with self.assertRaises(OSError):
                    async with checkpoint_file(path):
                        self.fail("two active savers")

        with tempfile.TemporaryDirectory() as directory:
            asyncio.run(contend(Path(directory) / "session.sqlite"))


if __name__ == "__main__":
    asyncio.run(worker(*sys.argv[1:]))
