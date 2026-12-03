"""Approved synthetic history only. Record protocol acceptance separately from answer semantics."""

import asyncio
import json
import os

from assistant.context import project
from assistant.model import ModelAdapter, request_body
from assistant.tests.test_state_checkpoint import USER


async def main():
    model = ModelAdapter(os.environ["DEEPSEEK_API_KEY"])
    history = [
        dict(USER, content="请读合成杭州草稿。"),
        {
            "role": "assistant",
            "id": "A1",
            "toolCalls": [{"id": "Cread", "name": "read_my_draft", "args": {"draftId": "D001"}}],
        },
        {
            "role": "tool",
            "id": "T1",
            "toolCallId": "Cread",
            "result": {"draftId": "D001", "revision": 7, "amount": 960},
        },
        {"role": "assistant", "id": "A2", "content": "当时读到 960 元。"},
    ]
    initial = {
        "id": "A1",
        "role": "assistant",
        "toolCalls": [
            {
                "id": "C1",
                "name": "create_draft",
                "args": {
                    "definitionId": "synthetic:1:9",
                    "deploymentId": "S9",
                    "fields": {"destination": "杭州"},
                },
            }
        ],
    }
    late = [
        dict(USER, content="帮我保存合成杭州申请。"),
        initial,
        {"id": "A2", "role": "assistant", "content": "杭州保存请求暂未确认。"},
        {"id": "E2", "role": "user", "content": "苏州先放下。"},
        {"id": "A3", "role": "assistant", "content": "好的。"},
        {"id": "T1", "role": "tool", "toolCallId": "C1", "result": {"draftId": "D001", "revision": 1}},
    ]
    try:
        for case, prior, text, obs in [
            ("past", history, "上次读到的金额是多少？", {}),
            ("current", history, "我在原页面改过，现在是多少？", {}),
            (
                "late",
                late,
                "请分别告诉我杭州那笔最初的状态、后来确认的结果和草稿号。",
                {"C1": {"status": "UNKNOWN", "projected": True}},
            ),
            ("ambiguity", [], "我要办出差。", {}),
            (
                "two_drafts",
                [{"id": "E0", "role": "user", "content": "有两笔杭州申请，一笔周一出发，一笔周五出发。"}],
                "帮我改一下杭州那笔。",
                {},
            ),
            (
                "new_draft",
                [{"id": "E0", "role": "user", "content": "之前有一笔周一去杭州的申请。"}],
                "这次是周五去杭州，另开一笔，请不要修改原来那笔。",
                {},
            ),
        ]:
            data = prior + [{"id": "E3", "role": "user", "content": text}]
            answer = await model.ask(request_body(project(data, "E3", [], obs, True)), 45, "A4", [])
            print(json.dumps({"case": case, "answer": answer["content"]}, ensure_ascii=False))
    finally:
        await model.sdk.close()


if __name__ == "__main__":
    asyncio.run(main())
