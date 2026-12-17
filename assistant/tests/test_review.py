"""Synthetic trusted events only. Exercise the real State reducer, graph and checkpointer."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from assistant.checkpoint import checkpoint_file, thread_config
from assistant.graph import Run, main_graph
from assistant.registry import LOCAL, local_control
from assistant.session import advance
from assistant.tests.test_draft import entry, PATCH, DRAFT


class ReviewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.saver = await self.enterAsyncContext(checkpoint_file(Path(directory.name) / "graph.sqlite"))
        self.graph = main_graph(self.saver)
        self.session = str(uuid4())
        self.now = time.time()

    async def test_timeout_only_replies_and_redelivery_gets_no_new_opportunity(self):
        with patch("assistant.config.Settings.from_env", return_value=SimpleNamespace(
                contract_path="docs/specs/travel-expense-assistant/tool-contracts.json",
                java_base_url="https://localhost", java_service_key="fixture", java_ca_file="unused")):
            from assistant import server
        auth = AsyncMock(return_value={"historyAllowed": True, "allowedMcp": []})
        model = SimpleNamespace(ask=AsyncMock(side_effect=[
            {"content": "草稿待审阅"}, {"content": "请稍后核对"}, {"content": "另一笔"}]))
        config = thread_config(self.session)
        def run(event):
            return Run(event, self.now, self.now+180, auth, None, None, AsyncMock(), model)
        await advance(self.graph,self.saver,self.session,run("E1"),"审阅",None)
        d = server.Delivery(eventId=str(uuid4()),sessionId=self.session,eventKind="review_confirm")
        target = {"operationId": "private", "authorizationEventRef": d.eventId, "reviewId": "R"}
        claim = AsyncMock(side_effect=[target, {}])
        dispatch = AsyncMock(side_effect=TimeoutError)
        with (patch.object(server.app,"state",SimpleNamespace(model=model,graph=self.graph,saver=self.saver)),
              patch.object(server,"java_context",auth),patch.object(server,"private_post",claim),
              patch.object(server,"internal",dispatch)):
            feedback = await server.process_click(d)
            self.assertEqual(feedback,{"outcome":"pending","reply":"请稍后核对"})
            self.assertEqual(await server.process_click(d),{"outcome":"pending"})
        dispatch.assert_awaited_once_with(d,"submit_reviewed",target)
        self.assertEqual(model.ask.await_count,2)
        body = model.ask.await_args.args[0]
        self.assertNotIn("tools",body)
        self.assertNotIn("private",json.dumps(body))
        head = await self.graph.aget_state(config)
        self.assertEqual(head.next,())
        self.assertEqual(head.values["messages"][-1]["content"],"请稍后核对")
        await advance(self.graph,self.saver,self.session,run("E2"),"另一个申请",None)
        self.assertEqual(model.ask.await_count,3)

    async def test_frozen_close_precedes_dependent_patch_but_read_never_closes(self):
        tools = [entry("get_submission_result","internal"),entry("read_my_draft"),entry("patch_draft","guarded")]
        policy = {"allowedMcp":[t.name for t in tools],"historyAllowed":True,
                  "allowedPurposes":["resume_fields","check_submission","resume_files"],"controlEndpoints":["review-actions"]}
        self.assertIsNone(local_control(policy,{}))
        for purpose in ("resume_fields","check_submission"):
            order,wire=[],[]
            async def invoke(tool,args):
                if tool.name=="read_my_draft":
                    return {"draftId":DRAFT,"revision":8}
                if tool.name==LOCAL:
                    if "requestKey" in args:
                        order.append("close")
                        self.assertEqual(args["operationId"],"private")
                        self.assertEqual(args["callId"],"C")
                        return {"outcome":"confirmed_not_started"}
                    order.append("check")
                    if purpose=="resume_fields":
                        return {"_close":{"operationId":"private","reviewId":"R"}}
                    return {"outcome":"pending"}
                order.append("patch")
                return {"revision":9,"draftId":DRAFT}

            async def ask(body,timeout,mid,ids):
                wire.append(body)
                if len(wire)==1:
                    calls=[{"id":"R","name":"read_my_draft","args":{"draftId":DRAFT}}]
                elif len(wire)==2:
                    calls=[{"id":"W","name":"patch_draft","args":PATCH},
                           {"id":"C","name":LOCAL,"args":{"purpose":purpose,"draftId":DRAFT}}]
                else:
                    return {"role":"assistant","id":mid,"content":"结束"}
                return {"role":"assistant","id":mid,"toolCalls":calls}

            session=str(uuid4())
            run=Run("E",self.now,self.now+180,AsyncMock(return_value=policy),AsyncMock(return_value=tools),
                    invoke,AsyncMock(),SimpleNamespace(ask=ask))
            await advance(self.graph,self.saver,session,run,"本人明确要求办理",None)
            self.assertEqual(order,["check","close","patch"] if purpose=="resume_fields" else ["check"])
            for key in ("private","operationId","requestKey","authorizationEventRef","resume_files","get_submission_result","submit_reviewed"):
                self.assertNotIn(key,json.dumps(wire))
            paired=[m["tool_call_id"] for m in wire[-1]["messages"] if m["role"]=="tool"]
            self.assertEqual(paired,["R","W","C"])
