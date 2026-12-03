"""Semantic acceptance with a real model and a wholly synthetic scope, including unfiltered results."""

import asyncio
import json
import os
import tempfile
import time
from pathlib import Path
from uuid import uuid4

from assistant.graph import Run, main_graph
from assistant.checkpoint import checkpoint_file
from assistant.registry import CatalogEntry
from assistant.model import ModelAdapter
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
    try:
        with tempfile.TemporaryDirectory() as directory:
            async with checkpoint_file(Path(directory) / "head.sqlite") as saver:
                app = main_graph(saver)
                for scenario in ["available", "empty", "incomplete"]:
                    calls, answers = [], []

                    async def auth():
                        return {"historyAllowed": True, "allowedMcp": [entry.name]}

                    async def catalog():
                        return [entry]

                    async def invoke(t, args):
                        calls.append(args)
                        if args:
                            return {"items": [], "total": 0}
                        if scenario == "incomplete":
                            return {"error": {"code": "RESULT_INCOMPLETE", "message": "未能取得完整部署集合"}}
                        items = (
                            []
                            if scenario == "empty"
                            else [
                                {
                                    "definitionId": "T:1:9",
                                    "deploymentId": "S9",
                                    "processName": "合成费用报销",
                                    "processKey": "test",
                                    "category": "SYNTHETIC",
                                    "version": 1,
                                }
                            ]
                        )
                        return {"items": items, "total": len(items)}

                    async def deliver(ref, content):
                        answers.append(content)

                    now = time.time()
                    run = Run("E1", now, now + 180, auth, catalog, invoke, deliver, model)
                    await advance(
                        app,
                        saver,
                        str(uuid4()),
                        run,
                        "我已经回来要报车票。请先按名称“合成车票报销”查，没找到就取消全部筛选查看本人可办的流程，告诉我实际结果。",
                        None,
                    )
                    print(
                        json.dumps(
                            {"scenario": scenario, "dispatches": calls, "answer": answers[-1]},
                            ensure_ascii=False,
                        )
                    )
                    assert calls and calls[0].get("processName") and {} in calls
                    if scenario == "available":
                        assert "合成费用报销" in answers[-1]
                    if scenario == "incomplete":
                        assert any(x in answers[-1] for x in ["未能", "完整", "无法", "不能", "失败"])
    finally:
        await model.sdk.close()


if __name__ == "__main__":
    asyncio.run(main())
