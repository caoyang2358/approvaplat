"""Manual live transport check. All employee text and the tool result are synthetic."""

import asyncio
import json
import os
from pathlib import Path
from jsonschema import validate

from assistant.context import project
from assistant.model import ModelAdapter, request_body
from assistant.registry import CatalogEntry
from assistant.state import merge_messages


async def main():
    contract = json.loads(Path("docs/specs/travel-expense-assistant/tool-contracts.json").read_text("utf-8"))
    tool = contract["tools"][0]
    entry = CatalogEntry(
        tool["name"],
        "fixture",
        "agent",
        tool["description"],
        tool["inputSchema"],
        tool["outputSchema"],
        tool["inputSchema"],
        "fixture",
        "fixture",
    )
    history = [
        {
            "id": "E1",
            "role": "user",
            "content": "请按名称查找我可以发起的合成报销流程，名称包含“合成报销”。只汇报这个筛选结果。",
        }
    ]
    model = ModelAdapter(os.environ["DEEPSEEK_API_KEY"])
    try:
        first = await model.ask(request_body(project(history, "E1", [entry], {}, True)), 45, "A1", [])
        calls = first.get("toolCalls", [])
        assert len(calls) == 1 and calls[0]["name"] == entry.name, first
        validate(calls[0]["args"], entry.model_input)
        assert calls[0]["args"] == {"processName": "合成报销"}, first
        result = {"items": [], "total": 0}
        history = merge_messages(
            history, [first, {"id": "T1", "role": "tool", "toolCallId": calls[0]["id"], "result": result}]
        )
        second = await model.ask(
            request_body(project(history, "E1", [entry], {}, True)), 45, "A2", [calls[0]["id"]]
        )
        assert "content" in second and "toolCalls" not in second, second
        print(
            json.dumps(
                {
                    "model": "deepseek-flash",
                    "requests": 2,
                    "tool": entry.name,
                    "args": calls[0]["args"],
                    "resultSource": "synthetic",
                    "reply": second["content"],
                },
                ensure_ascii=False,
            )
        )
    finally:
        await model.sdk.close()


if __name__ == "__main__":
    asyncio.run(main())
