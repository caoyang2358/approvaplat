"""Join the dedicated local T3 browser log to the closed fixture Thread and MySQL receipts.
Run after the Playwright test, before restarting the local Python listener (which rotates logs).
"""

import asyncio
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

from assistant.checkpoint import checkpoint_file, thread_config
from assistant.graph import main_graph


def sql(query):
    command = [
        "docker",
        "compose",
        "exec",
        "-T",
        "mysql",
        "sh",
        "-lc",
        'MYSQL_PWD="$MYSQL_PASSWORD" mysql --batch -r --skip-column-names --default-character-set=utf8mb4 -u"$MYSQL_USER" "$MYSQL_DATABASE"',
    ]
    out = subprocess.run(command, input=query, capture_output=True, text=True, encoding="utf8", check=True)
    return [json.loads(row) for row in out.stdout.splitlines()]


def hash_of(s):
    return hashlib.sha256(s.encode()).hexdigest()


async def main():
    assert os.environ["WORKFLOW_DEVELOPMENT_TEST_OPT_IN"].startswith("approvaplat:")
    raw = Path(".local/t3-browser.log").read_text(encoding="utf-8-sig").splitlines()
    fixture = next(row for row in raw if row.startswith("fixture ")).split()
    user = int(fixture[2])
    assert re.fullmatch("t2_[a-f0-9]{14}", fixture[1])
    replies = [json.loads(row) for row in raw if row.startswith('{"content"')]
    info = next(json.loads(row) for row in raw if row.startswith('{"sessionId"'))
    sid = info["sessionId"]
    cfg = thread_config(sid)
    assert sql("select json_array(@@server_uuid,database())") == [
        ["1e14f985-e282-11f1-8c03-ee176c713462", "approvaplat"]
    ]
    assert sql(f"select count(*) from sys_user where user_id={user} and user_name='{fixture[1]}a'") == [1]
    auth = sql(
        f"select json_object('key',lower(hex(key_hash)),'hash',lower(hex(request_hash)),'event',event_id,'tool',tool,'result',result_json) from wf_assistant_write_receipt where owner_id={user} and session_id='{sid}'"
    )
    drafts = sql(
        f"select json_object('draftId',draft_id,'status',draft_status,'revisionAfterCleanup',revision_no,'lastValues',cast(form_values as json)) from wf_process_draft where owner_user_id={user}"
    )
    assert len(drafts) == 3 and all(d["status"] == "DELETED" for d in drafts)
    java = Path(".local/logs/backend.out.log").read_text(encoding="utf-8", errors="replace")
    py = Path(".local/logs/assistant.err.log").read_text(encoding="utf-8", errors="replace")
    async with checkpoint_file(Path(".local/assistant/checkpoints.sqlite")) as saver:
        graph = main_graph(saver)
        head = await graph.aget_state(cfg)
        assert not head.next and head.values["schemaVersion"] == 2
        traces = {}
        async for snap in graph.aget_state_history(cfg):
            if snap.next != ("X",):
                continue
            record = await saver.aget_tuple(snap.config)
            arg = record.checkpoint["channel_values"]["__pregel_tasks"][0].arg
            if "proof" in arg:
                continue
            for m in snap.values["messages"]:
                for c in m.get("toolCalls", []):
                    if c["id"] == arg["call"] and "writeBinding" in c:
                        traces[c["id"]] = (
                            c["writeBinding"],
                            snap.config["configurable"]["checkpoint_id"],
                            arg["attempt"],
                            arg["tools"],
                        )
    msgs = head.values["messages"]
    results = {r["toolCallId"]: r["result"] for r in msgs if r["role"] == "tool"}
    turns = []
    for m in msgs:
        if m["role"] == "user":
            e = m["id"]
            actual = re.findall(f"event={e} session={sid} employee={user} method=dispatch/(\\w+)", java)
            turn = {
                "event": e,
                "input": m["content"],
                "modelRequests": py.count(f"model dispatch message={e}/"),
                "javaCalls": actual,
                "proposals": [],
            }
            turns.append(turn)
        elif m["role"] == "assistant" and "toolCalls" in m:
            for c in m["toolCalls"]:
                cid = c["id"]
                item = {"callId": cid, "tool": c["name"]}
                turn["proposals"].append(item)
                if "writeBinding" in c:
                    binding, checkpoint, attempt, tools = traces[cid]
                    assert binding == c["writeBinding"] and binding["inputEventId"] == e
                    req = binding["request"]
                    key = hash_of(req["requestKey"])
                    assert {**c["args"], "requestKey": req["requestKey"]} == req
                    digest = hash_of(
                        json.dumps(req, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                    )
                    db = next(x for x in auth if x["key"] == key)
                    assert (db["hash"], db["event"], db["tool"], db["result"]) == (
                        digest,
                        e,
                        c["name"],
                        results[cid],
                    )
                    item.update(
                        args=c["args"],
                        requestKeySha256=key,
                        requestSha256=digest,
                        preX=checkpoint,
                        attempt=attempt,
                        logicalTools=tools,
                        confirmed=results[cid],
                    )
                elif c["name"] == "describe_start_form" and cid in results:
                    item["keys"] = [x["key"] for x in results[cid].get("fields", [])]
        elif m["role"] == "assistant":
            assert replies[len(turns) - 1] == {"content": turn["input"], "reply": m["content"]}
            assert "requestKey" not in m["content"]
            turn["reply"] = m["content"]
    assert sum(len([i for i in turn["proposals"] if "confirmed" in i]) for turn in turns) == len(auth)
    out = {
        "model": "deepseek-flash",
        "jarSHA256": hashlib.sha256(Path("ruoyi-admin/target/ruoyi-admin.jar").read_bytes()).hexdigest(),
        "sessionId": sid,
        "fixture": fixture[1],
        "schemaVersion": 2,
        "turns": turns,
        "postCleanup": drafts,
    }
    Path(".local/t3-joined.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )
    print(
        "joined",
        len(turns),
        sum(t["modelRequests"] for t in turns),
        sum(len(t["javaCalls"]) for t in turns),
        len(auth),
    )


if __name__ == "__main__":
    asyncio.run(main())
