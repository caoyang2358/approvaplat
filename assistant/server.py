from __future__ import annotations

import logging
import secrets
import asyncio
import os
from pathlib import Path
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from .client import ApprovalClient
from .config import Settings
from .registry import ToolRegistry
from .checkpoint import checkpoint_file
from .graph import Run, main_graph
from .model import ModelAdapter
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
    eventKind: str = Field(pattern=r"^(list_startable_processes|employee_text)$")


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


async def process_text(d):
    async def authorize():
        return await java_context(d)

    async def discover():
        async with client.connected(d.eventId, d.sessionId) as (_, entries):
            return [e for e in entries if e.name == "list_startable_processes" and e.access == "agent"]

    async def invoke(entry, args):
        async with client.transport(d.eventId, d.sessionId) as session:
            value = await client.invoke(session, entry, args)
        # Local synthetic-only runs must not send results from other deployments.
        approved = set(os.environ.get("ASSISTANT_MODEL_DEPLOYMENTS", "").split(","))
        synthetic_only = os.environ.get("ASSISTANT_SYNTHETIC_ONLY", "true").lower() != "false"
        if synthetic_only and any(row["deploymentId"] not in approved for row in value.get("items", [])):
            raise PermissionError("Catalog includes data outside approved model scope")
        return value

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
        )

        async def admit(previous):
            return (await private_post(d, "admit", previousEvent=previous))["first"]

        await advance(app.state.graph, app.state.saver, d.sessionId, run, info["content"], closed_run, admit)
    except Exception as failure:
        logger.warning("assistant text event paused event=%s cause=%s", d.eventId, type(failure).__name__)
    finally:
        active.pop(d.sessionId, None)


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
