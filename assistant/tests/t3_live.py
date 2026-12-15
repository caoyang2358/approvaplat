"""Registered development test only. Runs with the local Python listener stopped."""

import asyncio
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import httpx

from assistant.checkpoint import thread_config


def setup():
    assert os.environ["WORKFLOW_DEVELOPMENT_TEST_OPT_IN"].startswith("approvaplat:")
    tls = Path(".local/assistant/tls").resolve()
    secrets = json.loads((tls / "secrets.json").read_text(encoding="utf-8-sig"))
    os.environ.update(
        ASSISTANT_JAVA_URL="https://127.0.0.1:18080",
        ASSISTANT_JAVA_SERVICE_KEY=secrets["javaServiceKey"],
        ASSISTANT_DELIVERY_SERVICE_KEY=secrets["deliveryServiceKey"],
        ASSISTANT_JAVA_CA_FILE=str(tls / "ca.pem"),
        ASSISTANT_TLS_CERTFILE=str(tls / "assistant-cert.pem"),
        ASSISTANT_TLS_KEYFILE=str(tls / "assistant-key.pem"),
    )
    from assistant import server

    return server


server = setup()


def login(user):
    assert user["userName"].startswith("t2_")
    http = httpx.Client(base_url="http://127.0.0.1:1024/prod-api/", trust_env=False, timeout=10)
    reply = http.post("login", json={"username": user["userName"], "password": user["password"]}).json()
    http.headers["Authorization"] = "Bearer " + reply["token"]
    return http


async def event(http, session=None):
    if session is None:
        session = http.post("assistant/sessions").json()["sessionId"]
    data = http.post(
        f"assistant/sessions/{session}/messages",
        json={"inputId": str(uuid4()), "content": "合成写入恢复验证"},
    ).json()
    d = server.Delivery.model_validate(data)
    for _ in range(20):
        await asyncio.sleep(0.4)
        try:
            await server.java_context(d)
            return d
        except httpx.HTTPStatusError as error:
            if error.response.status_code != 403:
                raise
    raise AssertionError("unavailable delivery")


async def call(d, name, **args):
    async with server.client.connected(d.eventId, d.sessionId) as (session, entries):
        item = next(item for item in entries if item.name == name)
        return await server.client.invoke(session, item, args)


async def close(d):
    await server.private_post(d, "result", resultRef=d.eventId + "/reply", content="测试终止")


async def business(aa, bb, deployments):
    deployment = deployments[1]["deploymentId"]
    d, other = await asyncio.gather(event(aa), event(bb))
    try:
        manual = deployments[3]
        selected = aa.get("workflow/process/list", params={"processKey": manual["key"]}).json()["rows"]
        pair = next(
            {k: r[k] for k in ("definitionId", "deploymentId")}
            for r in selected
            if r["deploymentId"] == manual["deploymentId"]
        )
        for name, params in [
            ("describe_start_form", pair),
            ("create_draft", {**pair, "fields": {"requestTitle": "范围外"}, "requestKey": str(uuid4())}),
        ]:
            result = await call(d, name, **params)
            assert result["error"]["code"] == "STARTER_SELECTION_REQUIRED", result
        listing = await call(d, "list_startable_processes", processName="合成差旅报销")
        row = next(r for r in listing["items"] if r["deploymentId"] == deployment)
        target = {k: row[k] for k in ("definitionId", "deploymentId")}
        form = await call(d, "describe_start_form", **target)
        assert [f["key"] for f in form["fields"]] == ["requestTitle", "purpose"], form
        create = dict(**target, fields={"requestTitle": "测试一"}, requestKey=str(uuid4()))
        x, y = await asyncio.gather(*(call(d, "create_draft", **create) for _ in range(2)))
        assert x == y and x.get("revision") == 1, (x, y)
        draft = x["draftId"]
        summary = await call(d, "list_my_drafts")
        assert summary["total"] == 1
        stamp = summary["items"][0]["updatedAt"]
        assert await call(d, "list_my_drafts", updatedAfter=stamp, updatedBefore=stamp) == summary
        for pattern in ("%", "_", "\\"):
            assert (await call(d, "list_my_drafts", processName=pattern))["total"] == 0
        for date in ("2026-02-29T12:30:00Z", "2026-06-01T00:00:00.1234Z"):
            assert (await call(d, "list_my_drafts", updatedAfter=date))["error"]["code"] == "INVALID_FILTER"
        rejected = await call(d, "describe_start_form", **{**target, "deploymentId": str(uuid4())})
        assert rejected["error"]["code"] == "PROCESS_DEFINITION_RELATION_CONFLICT", rejected
        assert (await call(other, "describe_start_form", **target))["error"]["code"] == "PERMISSION_DENIED"
        different = {**create, "fields": {"requestTitle": "测试二"}}
        assert (await call(d, "create_draft", **different))["error"]["code"] == "REQUEST_KEY_CONFLICT"
        assert (await call(other, "read_my_draft", draftId=draft))["error"]["code"] == "DRAFT_NOT_FOUND"
        patch = {
            "draftId": draft,
            "expectedRevision": 1,
            "changes": {"fields": {"purpose": "补充"}},
            "requestKey": str(uuid4()),
        }
        assert (await call(other, "patch_draft", **patch))["error"]["code"] == "DRAFT_NOT_FOUND"
        saved = await call(d, "patch_draft", **patch)
        assert saved["revision"] == 2, saved
        assert (await call(d, "patch_draft", **patch)) == saved
        stale = await call(d, "patch_draft", **{**patch, "requestKey": str(uuid4())})
        assert stale["error"]["code"] == "DRAFT_VERSION_CONFLICT", stale
        same = {**patch, "requestKey": str(uuid4()), "expectedRevision": 2}
        assert await call(d, "patch_draft", **same) == saved
        r = await call(d, "read_my_draft", draftId=draft)
        assert r["values"] == {"requestTitle": "测试一", "purpose": "补充"}, r
        bad = {
            **same,
            "requestKey": str(uuid4()),
            "changes": {"fields": {"purpose": "错", "unknown": "越权"}},
        }
        assert (await call(d, "patch_draft", **bad))["error"]["code"] == "FIELD_INVALID"
        assert (await call(d, "read_my_draft", draftId=draft)) == r
        url = "workflow/process/draft/" + draft
        page = aa.put(
            url,
            json={
                "expectedVersion": 2,
                "variables": {"requestTitle": "平台改动", "purpose": "补充"},
                "multiInstanceUserIds": {},
            },
        ).json()["data"]
        assert page["revisionNo"] == 3
        assert (await call(d, "patch_draft", **{**same, "requestKey": str(uuid4())}))["error"][
            "code"
        ] == "DRAFT_VERSION_CONFLICT"
        assert await call(d, "patch_draft", **same) == saved
        assert (await call(d, "read_my_draft", draftId=draft))["values"] == page["variables"]
        print("PASS business", d.eventId, draft, flush=True)
    finally:
        await close(d)
        await close(other)
    current = await event(aa, d.sessionId)
    foreign = await event(bb)
    separate = await event(aa)
    try:

        async def proof(actor, args):
            return await server.private_post(
                actor, "write-receipt", inputEventId=d.eventId, tool="patch_draft", request=args
            )

        assert await proof(current, patch) == saved
        assert await proof(current, {**patch, "requestKey": str(uuid4())}) == {}
        assert await proof(current, {**patch, "expectedRevision": 9}) == {}
        assert await proof(foreign, patch) == {}
        assert await proof(separate, patch) == {}
        bb.post("logout")
        try:
            await proof(foreign, patch)
        except httpx.HTTPStatusError as rejected:
            assert rejected.response.status_code in (401, 403)
        else:
            raise AssertionError("Logged out access")
        print("PASS read-only", current.eventId, foreign.eventId, separate.eventId, flush=True)
    finally:
        for actor in (current, foreign, separate):
            await close(actor)
    return target, draft


async def worker(data):
    d = server.Delivery.model_validate(data["delivery"])
    mode = data["mode"]
    turn = data["turn"]

    class Model:
        async def ask(self, body, timeout, message, ids):
            assert "requestKey" not in json.dumps(body)
            if "C6" not in ids and mode == "patch":
                calls = [("C6", "read_my_draft", {"draftId": data["draft"]})]
            elif "C6" not in ids:
                calls = [("C6", "list_startable_processes", {"processName": "合成差旅报销"})]
            elif "C7" not in ids:
                calls = [
                    ("C7", "create_draft", dict(**data["target"], fields={"requestTitle": mode})),
                    ("C8", "list_my_drafts", {}),
                ]
                if mode == "patch":
                    calls[0] = (
                        "C7",
                        "patch_draft",
                        {
                            "draftId": data["draft"],
                            "expectedRevision": 3,
                            "changes": {"fields": {"purpose": "重启恢复"}},
                        },
                    )
            else:
                return {"id": message, "role": "assistant", "content": "已核对恢复状态"}
            return {
                "id": message,
                "role": "assistant",
                "toolCalls": [{"id": cid, "name": name, "args": args} for cid, name, args in calls],
            }

    invoke = server.client.invoke

    async def cut(session, entry, arguments):
        if entry.name in ("create_draft", "patch_draft"):
            app = server.app.state
            head = await app.graph.aget_state(thread_config(d.sessionId))
            checkpoint = await app.saver.aget_tuple(head.config)
            step = checkpoint.checkpoint["channel_values"]["__pregel_tasks"][0].arg
            binding = head.values["messages"][-1]["toolCalls"][0]["writeBinding"]
            assert binding["request"] == arguments and binding["inputEventId"] == d.eventId
            assert step["call"] == "C7" and step["attempt"] == turn + 1 and step["tools"] == 2
            digest = hashlib.sha256(arguments["requestKey"].encode()).hexdigest()[:12]
            print(mode, "saved", step["attempt"], digest, flush=True)
            if mode == "before" or (mode in ("retry", "patch") and turn == 0):
                os._exit(42)
            result = await invoke(session, entry, arguments)
            print(mode, "java", result, flush=True)
            assert result["revision"] == (4 if mode == "patch" else 1)
            os._exit(42)
        return await invoke(session, entry, arguments)

    server.client.invoke = cut
    async with server.lifespan(server.app):
        server.app.state.model = Model()
        await server.process_text(d)
        graph = server.app.state.graph
        head = await graph.aget_state(thread_config(d.sessionId))
        assert not head.next
        results = {m["toolCallId"]: m["result"] for m in head.values["messages"] if m["role"] == "tool"}
        from assistant.session import last_observations

        obs = await last_observations(server.app.state.saver, head)
        assert "C8" in results, obs
        if mode == "before":
            assert "C7" not in results and obs["C7"]["status"] == "UNKNOWN"
        else:
            assert results["C7"]["revision"] == (4 if mode == "patch" else 1)
        print(
            mode,
            "final",
            d.eventId,
            results.get("C7", obs.get("C7")),
            "C8",
            results["C8"]["total"],
            flush=True,
        )
        server.app.state.model = None


async def main(data):
    os.environ.pop("DEEPSEEK_API_KEY", None)
    with closing(login(data["a"])) as aa, closing(login(data["b"])) as bb:
        target, draft = await business(aa, bb, data["deployments"])
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["ASSISTANT_CHECKPOINT_FILE"] = str(Path(tmp) / "test.sqlite")
            for mode in ("commit", "retry", "before", "patch"):
                d = await event(aa)
                count = 1 if mode == "commit" else 2
                try:
                    for i in range(count + 1):
                        params = {
                            "delivery": d.model_dump(),
                            "target": target,
                            "draft": draft,
                            "mode": mode,
                            "turn": i,
                        }
                        result = await asyncio.to_thread(
                            subprocess.run,
                            [sys.executable, "-m", "assistant.tests.t3_live", "worker"],
                            check=False,
                            input=json.dumps(params),
                            text=True,
                            timeout=60,
                        )
                        assert result.returncode == (42 if i < count else 0), result.returncode
                    assert (
                        aa.get(f"assistant/sessions/{d.sessionId}/messages").json()[0]["reply"]
                        == "已核对恢复状态"
                    )
                except Exception:
                    if not (await server.private_post(d, "receipt"))["received"]:
                        await close(d)
                    raise
        final = aa.get("workflow/process/draft/" + draft).json()["data"]
        assert final["revisionNo"] == 4 and final["variables"] == {
            "requestTitle": "平台改动",
            "purpose": "重启恢复",
        }
        aa.post("logout")


if __name__ == "__main__":
    asyncio.run((worker if len(sys.argv) > 1 else main)(json.load(sys.stdin)))
