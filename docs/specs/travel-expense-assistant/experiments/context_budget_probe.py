"""Reproduce a small-window design experiment. No SDK, network, or platform access."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory


def wire(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def message(mid, role, text, **extra):
    return {"id": mid, "role": role, "content": text, **extra}


def exchange(ident, specs):
    calls = [{"id": f"{ident}-{i}", "name": name, "args": args}
             for i, (name, args, _) in enumerate(specs)]
    return [{"id": ident, "role": "assistant", "toolCalls": calls}] + [
        {"id": f"R-{c['id']}", "role": "tool", "toolCallId": c["id"], "result": result}
        for c, (_, _, result) in zip(calls, specs)
    ]


def draft(did, city, project):
    return ("read_my_draft", {"draftId": did},
            {"draftId": did, "revision": 7, "values": {"city": city, "project": project}})


def fixture():
    hz_a = draft("D101", "杭州", "甲客户")
    hz_b = draft("D102", "杭州", "乙客户")
    sz = draft("D203", "苏州", "培训")
    recurring = draft("D404", "南京", "往次活动")
    recurring[2]["values"]["lines"] = [f"明细 {i} 火车票" for i in range(22)]
    flow = {"definitionId": "P2", "deploymentId": "V2", "processKey": "travel",
            "processName": "差旅报销", "category": None, "version": 2}
    messages = [message("U0", "user", "给我看看流程，再对照几笔历史草稿。")]
    messages += exchange("LOOKUP", [("list_startable_processes", {}, {"items": [flow], "total": 1})])
    messages += [message("A0", "assistant", "新申请可以选差旅报销。"),
                 message("U1", "user", "下次新办就用刚推荐的差旅报销，到时我再给材料。")]
    messages += exchange("PAIR", [hz_a, sz])
    for n in range(3):
        messages.append(message(f"U-N{n}", "user", "看一下南京那份上次的明细。"))
        messages += exchange(f"N{n}", [recurring])
    messages += [message("U2", "user", "另外还要查乙客户那笔。")]
    messages += exchange("B", [hz_b])
    messages += [message("Q3", "assistant", "苏州的行程单到了可以发来。"),
                 message("U3", "user", "行程单先收着，先把苏州金额改成 860。", replyTo="Q3", fileRefs=["F17"])]
    args = {"draftId": "D203", "changes": {"amount": 860}}
    request = {**args, "expectedRevision": 7, "requestKey": "K17"}
    binding = {"inputEventId": "U3", "request": request}
    messages += [{"id": "A3", "role": "assistant", "toolCalls": [
        {"id": "C17", "name": "patch_draft", "args": args, "writeBinding": binding}]},
        message("A4", "assistant", "苏州的修改还没有确定回执。"),
        message("U4", "user", "杭州那笔要补票。苏州刚刚改成功了吗？")]
    return {"schemaVersion": 2, "messages": messages}


def project(state):
    # One block contains a whole assistant call batch and all of its responses.
    items = iter(state["messages"])
    blocks = []
    for msg in items:
        calls = msg.get("toolCalls", [])
        if not calls:
            visible = {"role": msg["role"], "content": msg["content"]}
            if "fileRefs" in msg or "replyTo" in msg:
                visible["content"] = wire({k: msg[k] for k in ("content", "fileRefs", "replyTo") if k in msg})
            blocks.append((msg["id"], [visible], None))
            continue
        batch = [{"role": "assistant", "tool_calls": [
            {"id": c["id"], "type": "function",
             "function": {"name": c["name"], "arguments": wire(c["args"])}} for c in calls]}]
        if msg.get("content"):
            batch[0]["content"] = msg["content"]
        for c in calls:
            if c["id"] == "C17":
                # The fixture stipulates that the executor exhausted its safe retries.
                result = {"source": "harness", "status": "UNKNOWN"}
            else:
                receipt = next(items)
                assert receipt["toolCallId"] == c["id"]
                result = receipt["result"]
            batch.append({"role": "tool", "tool_call_id": c["id"], "content": wire(result)})
        # Only exact repeats of a successful, stand-alone, read-only lookup are eligible.
        repeat_key = None
        if (not msg.get("content") and len(calls) == 1
                and calls[0]["name"] == "read_my_draft" and "draftId" in result):
            repeat_key = wire([calls[0]["name"], calls[0]["args"], result])
        blocks.append((msg["id"], batch, repeat_key))
    return blocks


NOTICE = {"role": "system", "content": "部分重复的历史只读调用已省略。不要推断历史次数或唯一目标。"}
PROMPT = {"role": "system", "content": "识别草稿时有歧义就澄清。"}
TOOLS = [{"type": "function", "function": {"name": "read_my_draft", "parameters": {
    "type": "object", "properties": {"draftId": {"type": "string"}}, "required": ["draftId"]}}}]


def envelope(blocks, omitted):
    messages = [PROMPT] + ([NOTICE] if omitted else [])
    for _, block, _ in blocks:
        messages.extend(block)
    return {"messages": messages, "tools": TOOLS}


def cost(req):
    # Synthetic budget unit; includes request overhead plus a fixed output/margin reserve.
    return len(wire(req).encode("utf-8")) + 256


def pack(blocks, budget, referenced):
    kept = list(blocks)
    removed = []
    for name, group, key in blocks:
        req = envelope(kept, removed)
        if cost(req) <= budget:
            return req, removed
        block_ids = {name}
        for msg in group:
            for call in msg.get("tool_calls", []):
                block_ids.add(call["id"])
                block_ids.add(f"R-{call['id']}")  # Receipt ID convention of this fixture only.
        if key is not None and block_ids.isdisjoint(referenced) and sum(b[2] == key for b in kept) > 1:
            kept = [b for b in kept if b[0] != name]
            removed.append(name)
    req = envelope(kept, removed)
    return (req if cost(req) <= budget else None), removed


def paired(messages):
    pending = set()
    seen = set()
    for msg in messages:
        if msg["role"] == "tool":
            cid = msg["tool_call_id"]
            if cid not in pending:
                return False
            pending.remove(cid)
        else:
            if pending:
                return False
            for call in msg.get("tool_calls", []):
                if call["id"] in seen:
                    return False
                seen.add(call["id"])
                pending.add(call["id"])
    return not pending


def hangzhou(messages):
    drafts = set()
    for msg in messages:
        if msg["role"] == "tool":
            result = json.loads(msg["content"])
            if result.get("values", {}).get("city") == "杭州":
                drafts.add(result["draftId"])
    return sorted(drafts)


def run():
    state = fixture()
    blocks = project(state)
    full = envelope(blocks, False)
    baseline = wire(state)
    # Latest groups only: keep B onwards, losing D101. Removing a single message can also split B.
    tail = full["messages"]
    b = next(i for i, m in enumerate(tail) if any(c["id"] == "B-0" for c in m.get("tool_calls", [])))
    assert not paired(tail[b + 1:]) and paired(tail[b:]) and hangzhou(tail[b:]) == ["D102"]
    print("latest messages: orphan result; latest complete groups: Hangzhou =", hangzhou(tail[b:]))
    # Every explicit reference in this fixture must survive, including the source of a pending write.
    referenced = {m["replyTo"] for m in state["messages"] if "replyTo" in m}
    referenced.update(c["writeBinding"]["inputEventId"] for m in state["messages"]
                      for c in m.get("toolCalls", []) if "writeBinding" in c)
    current = max(i for i, m in enumerate(state["messages"]) if m["role"] == "user")
    referenced.update(m["id"] for m in state["messages"][current:])
    medium = cost(envelope([block for block in blocks if block[0] != "N0"], True))
    smallest = cost(envelope([block for block in blocks if block[0] not in {"N0", "N1"}], True))
    with TemporaryDirectory() as tmp:
        checkpoint = Path(tmp) / "checkpoint.json"
        checkpoint.write_text(baseline, encoding="utf-8")
        for budget in (cost(full), medium, smallest, smallest - 1):
            req, omitted = pack(blocks, budget, referenced)
            if req is None:
                assert budget == smallest - 1
            else:
                assert paired(req["messages"]) and hangzhou(req["messages"]) == ["D101", "D102"]
                assert req["messages"].count(tail[-1]) == 1
                for fact in ("P2", "V2", "下次新办就用", "F17", "Q3", "C17", "UNKNOWN"):
                    assert fact in wire(req)
                evidence = [(i, m["content"]) for i, m in enumerate(req["messages"]) if m.get("content")]
                indices = [next(i for i, text in evidence if fact in text)
                           for fact in ("P2", "新申请可以选差旅报销", "下次新办就用", "行程单到了", "F17", "UNKNOWN")]
                assert indices == sorted(indices)
                assert "K17" not in wire(req) and "writeBinding" not in wire(req)
                if budget == cost(full):
                    assert req == full and not omitted
            saved = json.loads(checkpoint.read_text(encoding="utf-8"))
            binding = next(c["writeBinding"] for m in saved["messages"]
                           for c in m.get("toolCalls", []) if c["id"] == "C17")
            assert wire(state) == wire(saved) == baseline
            assert binding["request"] == {"draftId":"D203","changes":{"amount":860},
                                         "expectedRevision":7,"requestKey":"K17"}
            print("budget", budget, "request", cost(req) if req else "WITHHELD", "omitted", omitted)
    req, omitted = pack(blocks, smallest, referenced | {"R-N0-0"})
    assert req is not None and omitted == ["N1", "N2"]
    different = json.loads(baseline)
    for msg in different["messages"]:
        if msg.get("toolCallId") == "N1-0":
            msg["result"]["revision"] = 8
    req, omitted = pack(project(different), smallest, referenced)
    assert req is None and "N1" not in omitted
    narrated = json.loads(baseline)
    next(m for m in narrated["messages"] if m["id"] == "N0")["content"] = "请核对这次乘车日期。"
    _, group, repeat_key = next(b for b in project(narrated) if b[0] == "N0")
    assert repeat_key is None and group[0]["content"] == "请核对这次乘车日期。"
    print("referenced receipt and differing revision protected; frozen request unchanged")


if __name__ == "__main__":
    run()
