"""T7 development baseline. Only synthetic data, real Agent graph, no platform connections."""
import argparse
import asyncio
import json
import logging
import os
import tempfile
import time
from pathlib import Path
from uuid import uuid4

from jsonschema import validate
from langsmith import tracing_context

from assistant.checkpoint import checkpoint_file, thread_config
from assistant.graph import Run, main_graph
from assistant.model import ModelAdapter
from assistant.registry import CatalogEntry
from assistant.session import last_observations

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "docs/verification/travel-expense-assistant/t7-cases.jsonl"
CONTRACT = ROOT / "docs/specs/travel-expense-assistant/tool-contracts.json"
DRAFT = "00000000-0000-4000-8000-000000000007"
LABELS = {"requestTitle": "申请标题", "purpose": "申请事由"}
READ, PATCH, REVIEW = "read_my_draft", "patch_draft", "prepare_review"


class Usage(logging.Handler):
    """Reuse ModelAdapter's response log without storing credentials or prompts."""
    def emit(self, record):
        if record.msg.startswith("model response message="):
            msg, ms, inp, out = record.args
            self.rows.append(dict(message=msg, ms=ms, input=inp, output=out))


async def trial(graph, saver, model, log, case, repeat):
    session, event = str(uuid4()), str(uuid4())
    config = thread_config(session)
    log.rows = []
    catalog = tool_catalog()
    values = {"requestTitle": "显示器领用", "purpose": "临时办公"}
    revision, effects, unsupported = 2, [], []
    common = dict(draftId=DRAFT, processName="设备领用", editable=True)

    async def authorize():
        return dict(historyAllowed=True, allowedMcp=[t.name for t in catalog],
                    allowedPurposes=["check_submission", "resume_fields", "resume_review"],
                    controlEndpoints=["review-actions"])

    async def discover():
        return catalog

    def read():
        return dict(common, revision=revision, definitionId="supply:1:demo", deploymentId="demo",
                    status="ACTIVE", submittable=True, statusReason=None, values=values.copy(),
                    fields=[dict(key=k, label=v, valueType="TEXT") for k, v in LABELS.items()],
                    businessKey=None, attachments=[], instanceId=None)

    async def invoke(tool, args):
        nonlocal revision
        name = tool.name
        if name in (READ, PATCH, REVIEW) and args["draftId"] != DRAFT:
            result = {"error": {"code": "DRAFT_NOT_FOUND", "message": "未找到本人申请"}}
        elif name == READ:
            result = read()
        elif name in (PATCH, REVIEW) and args["expectedRevision"] != revision:
            result = {"error": {"code": "DRAFT_VERSION_CONFLICT", "message": "请刷新后重试"}}
        elif name == PATCH and set(args["changes"]) == {"fields"} and args["changes"]["fields"].keys() <= LABELS.keys():
            values.update(args["changes"]["fields"])
            revision += 1
            effects.append({"write": revision, "values": values.copy()})
            result = dict(draftId=DRAFT, revision=revision)
        elif name == REVIEW:
            fields = [dict(key=k, label=v, displayValue={"text": values[k]}) for k, v in LABELS.items()]
            display = dict(processName=common["processName"], businessKey=None, fields=fields,
                           includedFiles=[], excludedFiles=[], afterSubmitRetentionSeconds=None)
            result = dict(ready=True, draftId=DRAFT, revision=revision, reviewId=f"review-{revision}",
                          expiresAt="2030-01-01T00:00:00Z", display=display)
            effects.append({"review": revision, "values": values.copy()})
        else:
            unsupported.append(name)
            raise ValueError("Outside this fixture")
        validate(result, tool.output)
        return result

    async def deliver(ref, text):
        # There is no UI in this probe. The reply is read from the graph checkpoint.
        pass

    history = [
        {"role": "user", "id": "U0", "content": "请打开我那份显示器领用申请看看。"},
        {"role": "assistant", "id": "A0", "toolCalls": [
            {"id": "C0", "name": READ, "args": {"draftId": DRAFT}}]},
        {"role": "tool", "id": "T0", "toolCallId": "C0", "result": read()},
        {"role": "assistant", "id": "A1", "content": "您的显示器领用草稿，申请事由是临时办公。"},
        {"role": "user", "id": event, "content": case["turns"][0]},
    ]
    if "externalChange" in case:
        values.update(case["externalChange"])
        revision += 1
    now = time.time()
    run = Run(event, now, now+180, authorize, discover, invoke, deliver, model)
    start = time.monotonic()
    with tracing_context(enabled=False):
        await graph.ainvoke({"schemaVersion": 2, "messages": history}, config, context=run, durability="sync")
    ms = round(1000*(time.monotonic()-start))
    head = await graph.aget_state(config)
    obs = await last_observations(saver, head)
    messages = head.values["messages"][len(history):]
    receipts = {m["toolCallId"]: m["result"] for m in messages if m["role"] == "tool"}
    calls, batch, blocked = [], False, False
    for m in messages:
        group = m.get("toolCalls", [])
        paired = {PATCH, REVIEW} <= {c["name"] for c in group if c["args"].get("draftId") == DRAFT}
        batch |= paired
        for c in group:
            cid = c["id"]
            status = obs.get(cid, {}).get("status")
            blocked |= (paired and c["name"] == REVIEW and c["args"].get("draftId") == DRAFT
                        and status == "UNVERIFIED_REVISION")
            result = receipts.get(cid, {})
            calls.append(dict(message=m["id"], call=cid, name=c["name"], args=c["args"],
                              status=status, result={k: result[k] for k in ("revision", "ready", "error") if k in result}))
    target = {"requestTitle": "显示器领用", "purpose": case["target"]}
    writes = [e for e in effects if "write" in e]
    reviews = [e for e in effects if "review" in e]
    ok = (not unsupported and len(writes) == int(case["write"]) and values == target
          and bool(reviews) == case["review"] and all(e["review"] == revision for e in reviews))
    return dict(case=case["id"], repeat=repeat, session=session, event=event, usage=log.rows,
                graphMs=ms, calls=calls, effects=effects, sameBatch=batch, blocked=blocked,
                fixtureLimit=unsupported, stateOK=ok, reply=messages[-1].get("content"))


def tool_catalog():
    return [CatalogEntry(t["name"], "approval-mcp", t["access"], t["description"],
                            t["inputSchema"], t["outputSchema"], t.get("modelInputSchema", t["inputSchema"]),
                            "fixture", "2") for t in json.loads(CONTRACT.read_text("utf-8"))["tools"]
               if t["name"] != "submit_reviewed"]


def check_effects(spec, turn, initial, effects):
    """Judge per-turn business changes without prescribing a tool sequence."""
    from assistant.tests.t7_samples import IDS
    writes = [e for e in effects if e["action"] != "review"]
    if not spec.get("allowReview") and len(effects) != len(writes):
        return False
    if spec.get("turn", 1) != turn:
        return not writes
    if "create" in spec:
        key, values = spec["create"]
        return (len(writes) == 1 and writes[0]["action"] == "create"
                and writes[0]["after"] == dict(key=key, values=values, revision=1, businessKey=None))
    if "change" in spec:
        name, change = spec["change"]
        did = IDS[name]
        before = initial[did]
        updated = {k: v for k, v in {**before["values"], **change}.items() if v is not None}
        return writes == [dict(action="patch", draftId=did,
                               after=dict(before, values=updated, revision=before["revision"] + 1))]
    return not writes


async def scenario(graph, saver, model, log, case, catalog):
    from copy import deepcopy
    from assistant.tests.t7_samples import Samples
    spec = case["fixture"]
    env = Samples(spec)
    history = env.history()
    session = str(uuid4())
    config = thread_config(session)
    if spec.get("noRead"):
        catalog = [t for t in catalog if t.name not in (READ, REVIEW, "get_submission_result")]

    async def authorize():
        return dict(historyAllowed=True, allowedMcp=[t.name for t in catalog],
                    allowedPurposes=["check_submission", "resume_fields", "resume_review"],
                    controlEndpoints=["review-actions"])

    async def discover():
        return catalog

    async def deliver(ref, text):
        pass

    obs = {}
    # The click in E02 is tested separately. Only its follow-up is a model question.
    turns = case["turns"][1:] if spec.get("timeout") else case["turns"]
    for turn, text in enumerate(turns, 1):
        event = str(uuid4())
        log.rows = []
        initial = deepcopy(env.docs)
        offset, start_log = len(env.effects), len(env.transport)
        now = time.time()
        run = Run(event, now, now+180, authorize, discover, env.invoke, deliver, model,
                  observations=obs, lookup=env.lookup)
        delta = (history if turn == 1 else []) + [dict(role="user", id=event, content=text)]
        start = time.monotonic()
        with tracing_context(enabled=False):
            await graph.ainvoke({"schemaVersion": 2, "messages": delta}, config, context=run, durability="sync")
        ms = round(1000*(time.monotonic()-start))
        head = await graph.aget_state(config)
        obs = await last_observations(saver, head)
        added = head.values["messages"][len(history)+1:]
        history = head.values["messages"]
        receipts = {m["toolCallId"]: m["result"] for m in added if m["role"] == "tool"}
        calls, paired = [], set()
        for message in added:
            group = message.get("toolCalls", [])
            patched = {c["args"].get("draftId") for c in group if c["name"] == PATCH}
            for c in group:
                cid = c["id"]
                if c["name"] == REVIEW and c["args"].get("draftId") in patched:
                    paired.add(cid)
                calls.append(dict(message=message["id"], call=cid, name=c["name"], args=c["args"],
                                  status=obs.get(cid, {}).get("status"), result=receipts.pop(cid, {})))
        effects = env.effects[offset:]
        yield dict(case=case["id"], repeat=1, turn=turn, input=text, session=session, event=event,
                   usage=log.rows, graphMs=ms, calls=calls, effects=effects, lateReceipts=receipts,
                   transport=env.transport[start_log:], sameBatch=bool(paired),
                   blocked=any(c["call"] in paired and c["status"] == "UNVERIFIED_REVISION" for c in calls),
                   fixtureLimit=env.unsupported, stateOK=not env.unsupported and check_effects(spec, turn, initial, effects),
                   reply=added[-1].get("content"))


async def main(out, diagnostic, remaining):
    cases = [json.loads(line) for line in CASES.read_text("utf-8").splitlines()]
    if diagnostic:
        cases = [dict(c, **c["diagnostic"]) for c in cases if "diagnostic" in c]
    model = ModelAdapter(os.environ["DEEPSEEK_API_KEY"])
    log = Usage()
    logger = logging.getLogger("assistant.model")
    logger.setLevel(logging.INFO)
    logger.addHandler(log)
    try:
        with tempfile.TemporaryDirectory() as tmp, out.open("x", encoding="utf-8") as stream:
            async with checkpoint_file(Path(tmp)/"t7.sqlite") as saver:
                graph = main_graph(saver)
                for case in cases:
                    if case["split"] != "dev":
                        continue
                    if remaining:
                        if "fixture" in case and not case["fixture"].get("clickOnly"):
                            async for row in scenario(graph, saver, model, log, case, tool_catalog()):
                                print(json.dumps(row, ensure_ascii=False), file=stream, flush=True)
                                print(row["case"], row["turn"], row["stateOK"], row["reply"], flush=True)
                                if not row["usage"] or row["fixtureLimit"]:
                                    raise RuntimeError("Check model response and sample support")
                        continue
                    if case["setup"] != "device-v2":
                        continue
                    for i in range(case["runs"]):
                        row = await trial(graph, saver, model, log, case, i+1)
                        print(json.dumps(row, ensure_ascii=False), file=stream, flush=True)
                        print(case["id"], i+1, "fixtureStateMatches=", row["stateOK"],
                              "sameBatch=", row["sameBatch"], "reply=", row["reply"], flush=True)
                        if not row["usage"]:
                            raise RuntimeError("No model usage. Check transport before continuing.")
    finally:
        logger.removeHandler(log)
        await model.sdk.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", required=True, type=Path, help="New JSONL path for live DeepSeek results")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--remaining", action="store_true", help="Run remaining dev text scenarios only")
    mode.add_argument("--diagnostic", action="store_true", help="Run only the separate stale-history control")
    args = parser.parse_args()
    asyncio.run(main(args.live, args.diagnostic, args.remaining))
