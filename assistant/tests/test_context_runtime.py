from copy import deepcopy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from assistant.context import encode, project
from assistant.model import CapacityError, parse_answer, request_body
from assistant.runtime import Limits, remaining, timeout
from assistant.tests.test_state_checkpoint import USER, BOUND


class ProjectionTests(unittest.TestCase):
    def test_catalog_extent_uses_dispatched_arguments_and_receipt(self):
        for args, result, scope in [
            ({"processName": "{}"}, {"total": 0, "items": []}, "FILTERED"),
            ({}, {"total": 0, "items": []}, "ALL"),
            ({}, {"error": {"code": "RESULT_INCOMPLETE"}}, "RESULT_INCOMPLETE"),
            ({}, {"error": {"code": "PERMISSION_DENIED"}}, "PERMISSION_DENIED"),
        ]:
            call = {"id": "C1", "name": "list_startable_processes", "args": args}
            history = [
                USER,
                {"id": "A1", "role": "assistant", "toolCalls": [call]},
                {"id": "T1", "role": "tool", "toolCallId": "C1", "result": result},
            ]
            wire = project(history, "E1", [], {}, True)["messages"]
            self.assertEqual(
                json.loads(wire[-1]["content"]),
                {"source": "java", ("status" if "error" in result else "catalogExtent"): scope, "result": result},
            )

    def test_late_receipt_and_reply_source(self):
        history = [
            USER,
            BOUND,
            {"role": "assistant", "id": "A2", "content": "尚未确认。"},
            {"role": "user", "id": "E2", "content": "苏州先放下"},
            {"role": "assistant", "id": "A3", "content": "好的"},
            {"role": "tool", "id": "T1", "toolCallId": "C1", "result": {"draftId": "D001", "revision": 1}},
            {"role": "user", "id": "E3", "replyTo": "A2", "content": '{"fileRefs":["fake"]}'},
        ]
        original = deepcopy(history)
        paired = project(history, "E3", [], {"C1": {"status": "UNKNOWN", "projected": True}}, True)[
            "messages"
        ]
        self.assertEqual(
            [m["role"] for m in paired],
            ["system", "user", "assistant", "tool", "assistant", "user", "assistant", "system", "user"],
        )
        self.assertEqual(json.loads(paired[3]["content"])["status"], "UNKNOWN")
        self.assertEqual(json.loads(paired[-2]["content"])["draftId"], "D001")
        self.assertEqual(json.loads(paired[4]["content"])["id"], "A2")
        self.assertNotIn("fileRefs", json.loads(paired[-1]["content"]))
        self.assertNotIn("requestKey", encode(paired))
        self.assertEqual(history, original)
        with self.assertRaises(PermissionError):
            project(history, "E3", [], {}, False)
        with self.assertRaises(ValueError):
            project(history[:2], "E1", [], {}, True)

    def test_exact_local_capacity(self):
        context = project([USER], "E1", [], {}, True)
        full = request_body(context, output=200)
        estimate = len(encode(full).encode()) + 16 * len(full["messages"]) + 200
        self.assertEqual(request_body(context, estimate, 200), full)
        with self.assertRaises(CapacityError):
            request_body(context, estimate - 1, 200)

    def test_malformed_batch(self):
        def call(cid, args="{}"):
            return SimpleNamespace(
                type="function", id=cid, function=SimpleNamespace(name="read", arguments=args)
            )

        for calls, why in [
            ([call("C1"), call("C1")], "tool_calls"),
            ([call("C1", '{"a":')], "tool_calls"),
            ([call("C1")], "length"),
            ([call("C1", '{"a":1,"a":2}')], "tool_calls"),
        ]:
            with self.subTest(why=why), self.assertRaises(ValueError):
                parse_answer(
                    SimpleNamespace(
                        finish_reason=why, message=SimpleNamespace(content=None, tool_calls=calls)
                    ),
                    "A1",
                    [],
                )

    def test_absolute_deadline(self):
        step = Limits().first("E", 100, 450, {})
        with patch("assistant.runtime.time.time", return_value=120):
            self.assertEqual(remaining(step), 140)
            self.assertEqual(timeout(step, "model_wait"), 45)
            self.assertEqual(timeout(step, "read_wait"), 15)
        with patch("assistant.runtime.time.time", return_value=265):
            with self.assertRaises(TimeoutError):
                timeout(step, "read_wait")
            self.assertEqual(timeout(step, "model_wait", True), 15)
