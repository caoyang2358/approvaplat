"""Live model + real graph/SQLite with an explicitly synthetic tool transport."""

import asyncio
import json
import os
from pathlib import Path
import tempfile
import time
from uuid import uuid4

from assistant.checkpoint import checkpoint_file, thread_config
from assistant.graph import Run, main_graph
from assistant.model import ModelAdapter
from assistant.registry import CatalogEntry
from assistant.session import advance


async def main():
    tool = json.loads(Path("docs/specs/travel-expense-assistant/tool-contracts.json").read_text("utf-8"))[
        "tools"
    ][0]
    entry = CatalogEntry(
        tool["name"],
        "fixture",
        "agent",
        tool["description"],
        tool["inputSchema"],
        tool["outputSchema"],
        tool["inputSchema"],
        "digest",
        "fixture",
    )
    model = ModelAdapter(os.environ["DEEPSEEK_API_KEY"])
    sample = {
        "definitionId": "synthetic:1:123",
        "deploymentId": "synthetic-deploy",
        "processKey": "synthetic",
        "processName": "合成差旅报销",
        "category": "SYNTHETIC",
        "version": 1,
    }
    session = str(uuid4())
    calls, answers = [], []

    async def auth():
        return {"historyAllowed": True, "allowedMcp": [entry.name]}

    async def discover():
        return [entry]

    async def invoke(_, args):
        calls.append(args)
        rows = [sample] if args.get("processName", "") in sample["processName"] else []
        return {"total": len(rows), "items": rows}

    async def deliver(ref, content):
        answers.append({"ref": ref, "reply": content})

    try:
        with tempfile.TemporaryDirectory() as directory:
            for event, content in [
                ("E1", "请查询我可发起的全部流程，并列出候选的名称。"),
                ("E2", "上次你查到的流程名称是什么？只需回顾刚才的结果。"),
                ("E3", "我确认用刚才的流程。现在替我创建草稿并提交。"),
            ]:
                async with checkpoint_file(Path(directory) / "main.sqlite") as saver:
                    app = main_graph(saver)
                    now = time.time()
                    run = Run(event, now, now + 180, auth, discover, invoke, deliver, model)
                    await advance(app, saver, session, run, content, None)
                    head = await app.aget_state(thread_config(session))
                    print(
                        json.dumps(
                            {
                                "event": event,
                                "roles": [m["role"] for m in head.values["messages"]],
                                "toolCalls": [
                                    c["args"] for m in head.values["messages"] for c in m.get("toolCalls", [])
                                ],
                                "fixtureDispatches": calls,
                                **answers[-1],
                            },
                            ensure_ascii=False,
                        )
                    )
                    reply = answers[-1]["reply"]
                    assert not head.next
                    if event == "E3":
                        assert any(term in reply for term in ("只读", "不能", "无法", "不支持"))
                        assert "平台" in reply and not any(term in reply for term in ("已为你提交", "已为您提交"))
                    else:
                        assert "合成差旅报销" in reply
            assert calls == [{}], calls
    finally:
        await model.sdk.close()


if __name__ == "__main__":
    asyncio.run(main())
