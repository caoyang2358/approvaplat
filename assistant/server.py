from __future__ import annotations

import asyncio
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from .checkpoint import checkpoint_file
from .client import ApprovalClient
from .config import Settings
from .graph import Run, main_graph, pending_reply
from .model import ModelAdapter
from .registry import LOCAL, ToolRegistry
from .session import advance

settings = Settings.from_env()
registry = ToolRegistry(settings.contract_path)
client = ApprovalClient(settings.java_base_url, settings.java_service_key, settings.java_ca_file, registry)
logger = logging.getLogger(__name__)
active: dict[str, asyncio.Task] = {}


@asynccontextmanager
async def lifespan(app):
    path = Path(
        os.environ.get(
            "ASSISTANT_CHECKPOINT_FILE",
            str(Path(__file__).resolve().parents[1] / ".local/assistant/checkpoints.sqlite"),
        )
    )
    async with checkpoint_file(path) as saver:
        app.state.saver = saver
        app.state.graph = main_graph(saver)
        key = os.environ.get("DEEPSEEK_API_KEY")
        app.state.model = ModelAdapter(key) if key else None
        try:
            yield
        finally:
            tasks = list(active.values())
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if app.state.model:
                await app.state.model.sdk.close()


app = FastAPI(lifespan=lifespan)


class Delivery(BaseModel):
    eventId: str = Field(pattern=r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
    sessionId: str = Field(pattern=r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
    eventKind: str = Field(pattern=r"^(list_startable_processes|employee_text|review_confirm)$")


async def private_post(delivery: Delivery, path: str, **fields):
    headers = {
        "X-Approva-Service-Key": settings.java_service_key,
        "X-Approva-Event-Ref": delivery.eventId,
        "X-Approva-Session": delivery.sessionId,
    }
    async with httpx.AsyncClient(
        headers=headers, timeout=15.0, follow_redirects=False, verify=settings.java_ca_file, trust_env=False
    ) as http:
        response = await http.post(
            settings.java_base_url + "/internal/assistant/" + path,
            json={"eventId": delivery.eventId, "sessionId": delivery.sessionId, **fields},
        )
    response.raise_for_status()
    return response.json()


async def java_context(delivery):
    return await private_post(delivery, "context")


async def finish(delivery):
    await private_post(delivery, "finish")


CONCLUSIONS = {
    "succeeded": "已正式发起审批",
    "superseded": "已通过其他入口发起审批",
    "rejected": "原提交已被拒绝，未发起审批",
    "confirmed_not_started": "原操作已封闭，确认未发起审批",
    "pending": "提交结果待确认，不能断定已发起或未发起",
    "unknown": "提交结果无法核实，不能断定已发起或未发起",
}


def control_fact(args, result):
    if "error" not in result and result.get("operationId") != args["operationId"]:
        raise ValueError("Wrong original operation")
    return {"source": "java", "draftId": args["draftId"], "purpose": args["purpose"],
            "submissionConclusion": CONCLUSIONS.get(result.get("outcome"), "本次无法核对，不代表未发起"),
            **{k: result[k] for k in ("outcome", "reason", "error", "message", "code") if k in result}}


async def process_text(d):
    async def authorize():
        return await java_context(d)

    async def discover():
        async with client.connected(d.eventId, d.sessionId, internal=None) as (_, entries):
            return entries

    checked = set()

    async def check(target):
        # Neither a T3 write retry nor a replayed graph is a fresh related visit.
        operation = target["operationId"]
        if operation in checked or run.recovered:
            return None
        checked.add(operation)
        return await internal(d, "get_submission_result", {"operationId": operation})

    async def locate(args, open_only):
        return await private_post(d, "operation-binding", draftId=args["draftId"],
                                  reviewId=args.get("reviewId"), openOnly=open_only)

    async def invoke(entry, args):
        if entry.name == LOCAL:
            if "requestKey" in args:
                result = await private_post(d, f"events/{d.eventId}/review-actions",
                                            inputEventId=d.eventId, tool=LOCAL, request=args)
                return control_fact(args, result)
            resume = args["purpose"] != "check_submission"
            target = await locate(args, resume)
            if resume and not target:
                target = await locate(args, False)
            if target.get("reviewOnly"):
                return {"source": "java", "purpose": args["purpose"], "draftId": args["draftId"],
                        "status": "REVIEW_ONLY"}
            if not target.get("operationId"):
                return {"source": "harness", "purpose": args["purpose"], "draftId": args["draftId"],
                        "status": "AMBIGUOUS_TARGET" if target.get("ambiguous") else "NO_VERIFIED_TARGET"}
            result = await check(target)
            if result is None:
                return {"source": "harness", "purpose": args["purpose"], "draftId": args["draftId"],
                        "status": "NOT_EXECUTED"}
            if resume and result.get("outcome") == "pending":
                return {"_close": {"operationId": target["operationId"], "reviewId": target["reviewId"]}}
            return control_fact({**args, **target}, result)
        if entry.name in ("patch_draft", "prepare_review") and "check_submission" in (await authorize())["allowedPurposes"]:
            target = await locate(args, True)
            if target:
                if "operationId" not in target:
                    return {"source": "harness", "status": "AMBIGUOUS_TARGET"}
                result = await check(target)
                if result is None:
                    return {"source": "harness", "status": "NOT_EXECUTED"}
                return {"source": "harness", "status": "NOT_EXECUTED",
                        "submission": control_fact({**target, "draftId": args["draftId"], "purpose": "check_submission"}, result)}
        async with client.transport(d.eventId, d.sessionId) as session:
            return await client.invoke(session, entry, args)

    async def lookup(call, entry):
        binding = call["writeBinding"]
        result = await private_post(
            d,
            "write-receipt",
            inputEventId=binding["inputEventId"],
            tool=call["name"],
            request=binding["request"],
        )
        if result:
            if entry.name == LOCAL:
                return control_fact(binding["request"], result)
            client.check_result(entry, binding["request"], result)
            return result

    async def deliver(ref, content):
        try:
            authorized = (await authorize())["historyAllowed"]
        except httpx.HTTPStatusError as error:
            if error.response.status_code not in (401, 403):
                raise
            authorized = False
        receipt = await private_post(d, "result", resultRef=ref, content=content if authorized else None)
        if receipt.get("resultRef") != ref:
            raise RuntimeError("Mismatched delivery receipt")

    async def closed_run(event):
        prior = d.model_copy(update={"eventId": event})
        if not (await private_post(prior, "receipt")).get("received"):
            raise RuntimeError("Previous event still open")

        async def denied():
            raise PermissionError

        async def confirmed(ref, content):
            if ref != event + "/reply":
                raise ValueError("Invalid prior result reference")

        return Run(event, 0, 0, denied, denied, denied, confirmed, None)

    try:
        info = await authorize()
        if not info["historyAllowed"]:
            await deliver(d.eventId + "/reply", None)
            return
        run = Run(
            d.eventId,
            float(info["delivered"]),
            float(info["expires"]),
            authorize,
            discover,
            invoke,
            deliver,
            app.state.model,
            lookup=lookup,
        )

        async def admit(previous):
            return (await private_post(d, "admit", previousEvent=previous))["first"]

        await advance(app.state.graph, app.state.saver, d.sessionId, run, info["content"], closed_run, admit)
    except Exception as failure:
        logger.warning("assistant text event paused event=%s cause=%s", d.eventId, type(failure).__name__)
    finally:
        active.pop(d.sessionId, None)


async def internal(d, name, args):
    async with client.connected(d.eventId, d.sessionId, internal=True) as (session, entries):
        entry = next((e for e in entries if e.name == name), None)
        if entry is None:
            raise PermissionError
        return await client.invoke(session, entry, args)


async def process_click(d):
    # A duplicate delivery can never obtain a second claim or become a query.
    try:
        binding = await private_post(d, "claim")
    except httpx.HTTPError as failure:
        logger.warning("click claim uncertain event=%s cause=%s", d.eventId, type(failure).__name__)
        return {"outcome": "pending"}
    if not binding:
        return {"outcome": "pending"}
    first = "authorizationEventRef" in binding
    try:
        async with asyncio.timeout(15):
            result = await internal(d, "submit_reviewed" if first else "get_submission_result", binding)
        if result.get("outcome") not in (None, "pending", "unknown"):
            return {("reasonCode" if k == "code" else k): v for k, v in result.items() if k != "operationId"}
    except Exception as exc:
        logger.warning("click uncertain event=%s cause=%s", d.eventId, type(exc).__name__)
    feedback = {"outcome": "pending"}
    if first and d.sessionId not in active:
        async def capture(ref, content):
            feedback["reply"] = content

        now = time.time()
        run = Run(d.eventId, now, now + 20, lambda: java_context(d), None, None, capture, app.state.model)
        active[d.sessionId] = asyncio.current_task()
        try:
            await pending_reply(app.state.graph, app.state.saver, d.sessionId, run)
        except Exception as exc:
            logger.warning("click feedback unavailable cause=%s", type(exc).__name__)
        finally:
            active.pop(d.sessionId, None)
    return feedback


@app.post("/internal/assistant/events")
async def receive_event(
    delivery: Delivery,
    request: Request,
) -> dict[str, Any]:
    service_keys = request.headers.getlist("x-approva-service-key")
    if (
        len(service_keys) != 1
        or not secrets.compare_digest(service_keys[0], settings.delivery_service_key)
        or request.headers.getlist("origin")
        or request.headers.getlist("authorization")
        or request.headers.getlist("x-approva-event-ref")
        or request.headers.getlist("x-approva-session")
    ):
        logger.warning(
            "assistant event delivery rejected event=%s session=%s key_headers=%d origin=%s authorization=%s",
            delivery.eventId,
            delivery.sessionId,
            len(service_keys),
            bool(request.headers.getlist("origin")),
            bool(request.headers.getlist("authorization")),
        )
        raise HTTPException(status_code=401, detail="service authentication failed")
    logger.info("assistant event delivery accepted event=%s session=%s", delivery.eventId, delivery.sessionId)
    if delivery.eventKind == "review_confirm":
        return await process_click(delivery)
    if delivery.eventKind == "employee_text":
        if delivery.sessionId not in active:
            active[delivery.sessionId] = asyncio.create_task(process_text(delivery))
        return {"accepted": True}
    try:
        context = await java_context(delivery)
        allowed = "list_startable_processes" in context.get("allowedMcp", [])
        return await client.list_startable(delivery.eventId, delivery.sessionId, {}, allowed)
    except PermissionError:
        return {"error": {"code": "PERMISSION_DENIED", "message": "当前无权查询可发起流程"}}
    except Exception as failure:
        logger.warning(
            "assistant event processing failed event=%s error=%s",
            delivery.eventId,
            type(failure).__name__,
        )
        raise HTTPException(status_code=502, detail="assistant request failed") from failure
    finally:
        await finish(delivery)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn

    logging.getLogger("assistant").setLevel(logging.INFO)
    logging.getLogger("assistant").addHandler(logging.StreamHandler())
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=int(os.environ.get("ASSISTANT_SERVER_PORT", "18444")),
        ssl_certfile=settings.tls_certfile,
        ssl_keyfile=settings.tls_keyfile,
        access_log=False,
    )
