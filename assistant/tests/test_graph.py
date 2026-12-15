import asyncio
import json
import tempfile
import time
import unittest
from unittest.mock import patch
from pathlib import Path
from dataclasses import replace
from contextvars import ContextVar
from functools import wraps
from uuid import uuid4

from assistant.checkpoint import checkpoint_file, thread_config
from assistant.graph import Run, main_graph
from assistant.registry import CatalogEntry
from assistant.runtime import Limits
from assistant.session import advance, last_observations


class Fixture:
    def __init__(self):
        self.requests = []
        self.accesses = []
        self.answers = []
        self.entry = CatalogEntry(
            "read", "fixture", "agent", "合成工具", {"type": "object"}, {}, {}, "digest", "1"
        )
        self.discoveries = 0
        self.allowed = True
        self.lose_ack = False

    async def authorize(self):
        return {"historyAllowed": self.allowed, "allowedMcp": ["read"]}

    async def discover(self):
        self.discoveries += 1
        return [self.entry]

    async def invoke(self, entry, args):
        self.accesses.append(args)
        return {"amount": 960}

    async def deliver(self, ref, body):
        self.answers.append((ref, body))
        if self.lose_ack:
            raise ConnectionError("synthetic lost acknowledgement")

    async def ask(self, body, timeout, message_id, previous_ids):
        self.requests.append(body)
        if len(self.requests) == 1:
            return {
                "role": "assistant",
                "id": message_id,
                "toolCalls": [
                    {"id": "C1", "name": "read", "args": {}},
                    {"id": "C2", "name": "absent", "args": {}},
                ],
            }
        return {"role": "assistant", "id": message_id, "content": "此前读到 960。"}

    def run(self, event):
        now = time.time()
        return Run(event, now, now + 180, self.authorize, self.discover, self.invoke, self.deliver, self)


class GraphTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.saver = await self.enterAsyncContext(checkpoint_file(Path(directory.name) / "graph.sqlite"))
        self.app = main_graph(self.saver)
        self.config = thread_config(str(uuid4()))
        self.site = Fixture()

    async def start(self, run):
        state = {"schemaVersion": 2, "messages": [{"role": "user", "id": run.event, "content": "合成问题"}]}
        return await self.app.ainvoke(state, self.config, context=run, durability="sync")

    async def test_serial_batch_and_delivery_replay(self):
        self.site.lose_ack = True
        run = self.site.run("E1")
        with self.assertRaises(ConnectionError):
            await self.start(run)
        head = await self.app.aget_state(self.config)
        self.assertEqual(head.next, ("F",))
        self.assertEqual(len(self.site.requests), 2)
        self.assertEqual(self.site.accesses, [{}])
        self.assertEqual(self.site.discoveries, 1)
        self.assertEqual(
            [m["tool_call_id"] for m in self.site.requests[1]["messages"] if m["role"] == "tool"],
            ["C1", "C2"],
        )
        self.site.lose_ack = False
        await self.app.ainvoke(None, self.config, context=self.site.run("E1"), durability="sync")
        self.assertEqual(self.site.answers, [("E1/reply", "此前读到 960。")] * 2)
        self.assertEqual(len(self.site.requests), 2)
        self.assertEqual(self.site.accesses, [{}])
        self.assertFalse((await self.app.aget_state(self.config)).next)

    async def test_policy_and_budget(self):
        self.site.allowed = False
        await self.start(self.site.run("E1"))
        self.assertFalse(self.site.requests)
        self.site.allowed = True
        run = self.site.run("E2")
        run.limits = Limits(models=1)
        await self.start(run)
        self.assertEqual(len(self.site.requests), 1)
        self.assertNotIn("tools", self.site.requests[0])
        self.assertFalse(self.site.accesses)

    async def test_model_node_never_rereads_checkpoint_or_prefetches_business(self):
        from assistant import graph as nodes

        in_model = ContextVar("test_in_model", default=False)
        calls = {"checkpoint": 0, "business": 0, "model": 0}
        original_node, original_get, original_read = nodes.model, self.saver.aget_tuple, self.site.invoke

        @wraps(original_node)
        async def measured(*args, **kwargs):
            token = in_model.set(True)
            calls["model"] += 1
            try:
                return await original_node(*args, **kwargs)
            finally:
                in_model.reset(token)

        async def get(config):
            calls["checkpoint"] += int(in_model.get())
            return await original_get(config)

        async def invoke(*args):
            calls["business"] += int(in_model.get())
            return await original_read(*args)

        with patch.object(nodes, "model", measured), patch.object(self.saver, "aget_tuple", get):
            self.app = main_graph(self.saver)
            run = self.site.run("E1")
            run.invoke = invoke
            await self.start(run)
        self.assertEqual(calls, {"checkpoint": 0, "business": 0, "model": 2})
        self.assertEqual(self.site.discoveries, 1)

    async def test_duplicate_and_new_input_with_original_observations(self):
        async def unexpected(_):
            self.fail("unrelated previous event")

        session = self.config["configurable"]["thread_id"]
        for event in ["E1", "E1", "E2"]:
            await advance(self.app, self.saver, session, self.site.run(event), "合成问题", unexpected)
        head = await self.app.aget_state(self.config)
        self.assertEqual([m["id"] for m in head.values["messages"] if m["role"] == "user"], ["E1", "E2"])
        self.assertEqual(len(self.site.requests), 3)
        wire = self.site.requests[-1]["messages"]
        self.assertEqual([m["tool_call_id"] for m in wire if m["role"] == "tool"], ["C1", "C2"])

    async def test_full_budget_with_legal_identical_reads(self):
        batch_sizes = iter([3, 3, 2, 2, 2])
        calls = []

        async def repeat(body, timeout, message_id, previous_ids):
            self.site.requests.append(body)
            if "tools" not in body:
                return {"role": "assistant", "id": message_id, "content": "已核实。"}
            batch = []
            for _ in range(next(batch_sizes)):
                cid = f"C{len(calls) + 1}"
                calls.append(cid)
                batch.append({"id": cid, "name": "read", "args": {}})
            return {"role": "assistant", "id": message_id, "toolCalls": batch}

        self.site.ask = repeat
        await self.start(self.site.run("E1"))
        self.assertEqual(len(self.site.requests), 6)
        self.assertEqual(self.site.accesses, [{}] * 12)
        self.assertEqual(
            [m["tool_call_id"] for m in self.site.requests[-1]["messages"] if m["role"] == "tool"], calls
        )
        self.assertEqual(self.site.discoveries, 1)

    async def test_work_timeout_and_step_limit(self):
        run = self.site.run("E1")
        run.expires = 0
        await self.start(run)
        self.assertFalse(self.site.requests)
        run = self.site.run("E2")
        run.limits = Limits(graph_steps=4)
        await self.start(run)
        self.assertFalse(self.site.accesses)
        self.assertIn("步数", self.site.answers[-1][1])

    async def test_unverified_read(self):
        async def slow(entry, args):
            self.site.accesses.append(args)
            await asyncio.sleep(1)

        run = self.site.run("E1")
        run.invoke = slow
        run.limits = Limits(read_wait=0.05)
        await self.start(run)
        result = next(m for m in self.site.requests[-1]["messages"] if m.get("tool_call_id") == "C1")
        self.assertIn("UNVERIFIED", result["content"])
        self.assertEqual(self.site.accesses, [{}])

    async def test_blocked_result_stops_without_another_model_request_and_pairs_batch(self):
        from assistant.context import ModelDataDenied, POLICY_NOTICE

        async def denied(entry, args):
            raise ModelDataDenied

        run = self.site.run("E1")
        run.invoke = denied
        await self.start(run)
        self.assertEqual(len(self.site.requests), 1)
        self.assertEqual(self.site.answers, [("E1/reply", POLICY_NOTICE)])
        head = await self.app.aget_state(self.config)
        observations = await last_observations(self.saver, head)
        self.assertEqual(observations, {k: {"status": "MODEL_DATA_DENIED"} for k in ("C1", "C2")})

    async def test_project_policy_off_never_calls_model_or_tool(self):
        self.site.allowed = False
        await self.start(self.site.run("E1"))
        self.assertEqual(self.site.requests, [])
        self.assertEqual(self.site.accesses, [])
        self.assertIn("数据使用政策", self.site.answers[0][1])

    async def test_commit_failure_prevents_x(self):
        save = self.saver.aput

        async def fail_for_prepared_x(config, checkpoint, metadata, versions):
            sends = checkpoint["channel_values"].get("__pregel_tasks", [])
            if any(s.node == "X" for s in sends):
                raise OSError("synthetic persistent media failure at P commit")
            return await save(config, checkpoint, metadata, versions)

        with patch.object(self.saver, "aput", fail_for_prepared_x), self.assertRaises(OSError):
            await self.start(self.site.run("E1"))
        self.assertFalse(self.site.accesses)
        self.assertFalse(self.site.answers)

    async def test_barrier_before_second_read(self):
        started, release = asyncio.Event(), asyncio.Event()
        original = self.site.ask

        async def propose(body, timeout, message_id, ids):
            reply = await original(body, timeout, message_id, ids)
            if "toolCalls" in reply:
                reply["toolCalls"].append({"id": "C3", "name": "read", "args": {}})
            return reply

        async def read(entry, args):
            self.site.accesses.append(args)
            if len(self.site.accesses) == 1:
                started.set()
                await release.wait()
                return {"error": {"code": "QUERY_UNAVAILABLE"}}
            return {"items": [], "total": 0}

        self.site.ask = propose
        run = self.site.run("E1")
        run.invoke = read
        task = asyncio.create_task(self.start(run))
        try:
            await asyncio.wait_for(started.wait(), 10)
            self.assertEqual(len(self.site.accesses), 1)
            self.assertEqual(len(self.site.requests), 1)
        finally:
            release.set()
            await task
        self.assertEqual(len(self.site.accesses), 2)
        self.assertEqual(
            [m["tool_call_id"] for m in self.site.requests[-1]["messages"] if m["role"] == "tool"],
            ["C1", "C2", "C3"],
        )

    async def test_model_timeout_keeps_only_complete_evidence(self):
        async def slow(body, timeout, message_id, ids):
            self.site.requests.append(body)
            await asyncio.sleep(1)

        self.site.ask = slow
        run = self.site.run("E1")
        run.limits = Limits(model_wait=0.05)
        value = await self.start(run)
        self.assertEqual(len(self.site.requests), 1)
        self.assertEqual(self.site.accesses, [])
        self.assertFalse(any(m.get("toolCalls") for m in value["messages"]))

    async def test_current_permission_cannot_expand_original_projection(self):
        from dataclasses import replace

        hidden = replace(self.site.entry, name="absent")

        async def discover():
            return [self.site.entry, hidden]

        async def policy():
            return {"historyAllowed": True, "allowedMcp": ["read"] if not self.site.requests else ["absent"]}

        run = self.site.run("E1")
        run.authorize, run.discover = policy, discover
        await self.start(run)
        self.assertEqual(self.site.accesses, [])
        second = self.site.requests[-1]["messages"]
        self.assertEqual([m["tool_call_id"] for m in second if m["role"] == "tool"], ["C1", "C2"])

    async def test_missing_admitted_checkpoint_cannot_get_new_budget(self):
        async def already_admitted(previous):
            self.assertIsNone(previous)
            return False

        with self.assertRaisesRegex(RuntimeError, "admission"):
            await advance(
                self.app,
                self.saver,
                self.config["configurable"]["thread_id"],
                self.site.run("E1"),
                "合成原文",
                None,
                already_admitted,
            )
        self.assertEqual(self.site.requests, [])
        self.assertEqual(self.site.accesses, [])

    async def test_tool_limit_before_model_limit_seals_remaining_batch(self):
        async def repeated(body, wait, message_id, ids):
            self.site.requests.append(body)
            return {
                "role": "assistant",
                "id": message_id,
                "toolCalls": [{"id": f"{message_id}-{i}", "name": "read", "args": {}} for i in range(2)],
            }

        self.site.ask = repeated
        run = self.site.run("E1")
        run.limits = Limits(tools=1)
        await self.start(run)
        self.assertEqual(len(self.site.requests), 2)
        self.assertNotIn("tools", self.site.requests[1])
        observations = [
            json.loads(m["content"]) for m in self.site.requests[1]["messages"] if m["role"] == "tool"
        ]
        self.assertEqual(observations, [{"amount": 960}, {"source": "harness", "status": "LIMIT"}])
        self.assertEqual(self.site.accesses, [{}])
        self.assertIn("收尾", self.site.answers[-1][1])

    async def test_capacity_failure_after_bound_write_preserves_all_evidence(self):
        from assistant import model

        self.site.entry = replace(self.site.entry, access="guarded", java_input={"type": "object"})

        def bounded(context):
            window = 1 if any(m["role"] == "tool" for m in context["messages"]) else 1_000_000
            return model.request_body(context, window=window)

        with patch("assistant.graph.request_body", bounded):
            state = await self.start(self.site.run("E1"))
        self.assertEqual(len(self.site.requests), 1)
        self.assertEqual(len(self.site.accesses), 1)
        proposal = next(m for m in state["messages"] if m.get("toolCalls"))
        self.assertEqual(proposal["toolCalls"][0]["writeBinding"]["request"], self.site.accesses[0])
        self.assertEqual([m["role"] for m in state["messages"]], ["user", "assistant", "tool", "assistant"])
        self.assertIn("容量", self.site.answers[-1][1])

    async def test_incomplete_saved_x_has_no_dispatch(self):
        from assistant import graph as nodes

        original = nodes.go

        def incomplete(node, step, updates=()):
            if node == "X":
                step = dict(step)
                del step["tools"]
            return original(node, step, updates)

        with patch.object(nodes, "go", incomplete), self.assertRaises(KeyError):
            await self.start(self.site.run("E1"))
        head = await self.app.aget_state(self.config)
        self.assertEqual(head.next, ("X",))
        record = await self.saver.aget_tuple(head.config)
        saved = record.checkpoint["channel_values"]["__pregel_tasks"][0]
        self.assertNotIn("tools", saved.arg)
        self.assertFalse(self.site.accesses)

    async def test_missing_upstream_value_skips_only_dependent_call(self):
        self.site.entry = replace(
            self.site.entry,
            model_input={
                "type": "object",
                "properties": {"draftId": {"type": "string"}},
                "required": ["draftId"],
            },
        )
        original = self.site.ask

        async def propose(body, wait, message_id, ids):
            answer = await original(body, wait, message_id, ids)
            if "toolCalls" in answer:
                answer["toolCalls"][1].update(name="read", args={"draftId": "independent"})
            return answer

        self.site.ask = propose
        await self.start(self.site.run("E1"))
        self.assertEqual(self.site.accesses, [{"draftId": "independent"}])
        results = [m for m in self.site.requests[1]["messages"] if m["role"] == "tool"]
        self.assertEqual([m["tool_call_id"] for m in results], ["C1", "C2"])
        self.assertEqual(json.loads(results[0]["content"])["status"], "INVALID_ARGUMENTS")

    async def test_timed_out_write_later_confirmed_once(self):
        self.site.entry = replace(self.site.entry, access="guarded", java_input={"type": "object"})
        run = self.site.run("E1")
        run.limits = Limits(read_wait=0.08)
        effect, release = {}, asyncio.Event()

        async def receiver(args):
            await release.wait()
            effect.setdefault(args["requestKey"], {"draftId": "D001", "revision": 1})
            return effect[args["requestKey"]]

        tasks = []

        async def send(entry, args):
            self.site.accesses.append(args)
            tasks.append(asyncio.create_task(receiver(args)))
            return await asyncio.shield(tasks[-1])

        run.invoke, run.retry_safe = send, True
        try:
            await self.start(run)
            head = await self.app.aget_state(self.config)
            observed = await last_observations(self.saver, head)
            self.assertEqual(observed["C1"], {"status": "UNKNOWN", "projected": True})
            self.assertEqual(len(self.site.accesses), 2)
            self.assertEqual(self.site.accesses[0], self.site.accesses[1])
            self.assertEqual(effect, {})
        finally:
            release.set()
            receipts = await asyncio.gather(*tasks)
        self.assertEqual(len(effect), 1)
        follow = self.site.run("E2")
        follow.observations = observed
        late = {"id": "T1", "role": "tool", "toolCallId": "C1", "result": receipts[0]}
        # The synthetic receiver delivers the same confirmed receipt twice.
        await self.app.ainvoke(
            {"messages": [late, late, {"id": "E2", "role": "user", "content": "后来确认了吗？"}]},
            self.config,
            context=follow,
            durability="sync",
        )
        wire = self.site.requests[-1]["messages"]
        self.assertEqual(len([m for m in wire if m.get("tool_call_id") == "C1"]), 1)
        facts = [
            json.loads(m["content"]) for m in wire if m["role"] == "system" and m["content"].startswith("{")
        ]
        self.assertEqual(
            facts,
            [
                {
                    "source": "java",
                    "relatedToolCallId": "C1",
                    "previousObservation": "UNKNOWN",
                    "status": "CONFIRMED",
                    "draftId": "D001",
                    "revision": 1,
                }
            ],
        )
