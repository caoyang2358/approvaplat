"""Real T2 service with test-only pause points outside the production modules."""

import asyncio
import json
import os
from pathlib import Path
import uvicorn

from assistant import server
from assistant.context import ModelDataDenied

gate = Path(os.environ["ASSISTANT_T2_GATE_DIR"]) if os.environ.get("ASSISTANT_T2_GATE_DIR") else None
approved_deployments = set(os.environ.get("ASSISTANT_MODEL_DEPLOYMENTS", "").split(","))
original = server.ModelAdapter.ask
original_invoke = server.client.invoke
original_post = server.private_post
original_advance = server.advance


async def observed_advance(app, saver, session, run, content, closed_run, admit):
    (gate / ("thread-access-" + run.event)).touch()
    # T2 fixtures and their data-use approval cover the read-only process catalog.
    discover = run.discover

    async def t2_catalog():
        return [item for item in await discover() if item.name == "list_startable_processes"]

    run.discover = t2_catalog
    await original_advance(app, saver, session, run, content, closed_run, admit)


async def observed_post(delivery, path, **fields):
    result = await original_post(delivery, path, **fields)
    if path == "result":
        (gate / ("java-received-" + delivery.eventId)).touch()
        while (gate / "pause-after-result").exists():
            await asyncio.sleep(0.05)
    return result


async def tool(session, entry, args):
    result = await original_invoke(session, entry, args)
    if entry.name == "list_startable_processes":
        if any(row["deploymentId"] not in approved_deployments for row in result.get("items", [])):
            raise ModelDataDenied
    if gate and entry.name == "list_startable_processes":
        with (gate / "reads.jsonl").open("a", encoding="utf-8") as log:
            log.write(
                json.dumps(
                    {
                        "args": args,
                        "pairs": [[r["definitionId"], r["deploymentId"]] for r in result.get("items", [])],
                        "error": result.get("error", {}).get("code"),
                    }
                )
                + "\n"
            )
    return result


async def observed(self, body, timeout, message_id, previous_ids):
    event = message_id.split("/")[0]
    with (gate / ("requests-" + event)).open("a", encoding="utf-8") as log:
        log.write(message_id + "\n")
    with (gate / ("projection-" + event)).open("a", encoding="utf-8") as log:
        messages = body["messages"]
        log.write(
            json.dumps(
                {
                    "id": message_id,
                    "roles": [m["role"] for m in messages],
                    "callIds": [c["id"] for m in messages for c in m.get("tool_calls", [])],
                    "resultIds": [m["tool_call_id"] for m in messages if m["role"] == "tool"],
                    "toolNames": [t["function"]["name"] for t in body.get("tools", [])],
                }
            )
            + "\n"
        )
    answer = await original(self, body, timeout, message_id, previous_ids)
    marker = gate / "pause-after-model"
    if marker.exists():
        if not marker.read_text():
            marker.write_text(event)
        if marker.read_text() == event:
            (gate / ("model-returned-" + event)).touch()
            while marker.exists():
                await asyncio.sleep(0.05)
    return answer


server.client.invoke = tool
if gate:
    server.ModelAdapter.ask = observed
    server.private_post = observed_post
    server.advance = observed_advance
if __name__ == "__main__":
    uvicorn.run(
        server.app,
        host="127.0.0.1",
        port=int(os.environ["ASSISTANT_SERVER_PORT"]),
        ssl_certfile=server.settings.tls_certfile,
        ssl_keyfile=server.settings.tls_keyfile,
        access_log=False,
    )
