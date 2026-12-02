from __future__ import annotations

import logging
import secrets
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from .client import ApprovalClient
from .config import Settings
from .registry import ToolRegistry

settings = Settings.from_env()
registry = ToolRegistry(settings.contract_path)
client = ApprovalClient(settings.java_base_url, settings.java_service_key,
                        settings.java_ca_file, registry)
app = FastAPI()
logger = logging.getLogger(__name__)


class Delivery(BaseModel):
    eventId: str = Field(pattern=r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
    sessionId: str = Field(pattern=r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
    eventKind: str = Field(pattern=r"^list_startable_processes$")


async def java_context(delivery: Delivery) -> dict[str, Any]:
    headers = {
        "X-Approva-Service-Key": settings.java_service_key,
        "X-Approva-Event-Ref": delivery.eventId,
        "X-Approva-Session": delivery.sessionId,
    }
    async with httpx.AsyncClient(headers=headers, timeout=15.0,
                                 follow_redirects=False, verify=settings.java_ca_file,
                                 trust_env=False) as http:
        response = await http.post(
            settings.java_base_url + "/internal/assistant/context",
            json={"eventId": delivery.eventId, "sessionId": delivery.sessionId},
        )
    if response.status_code != 200:
        raise HTTPException(status_code=403, detail="event authorization failed")
    return response.json()


async def finish(delivery: Delivery) -> None:
    headers = {
        "X-Approva-Service-Key": settings.java_service_key,
        "X-Approva-Event-Ref": delivery.eventId,
        "X-Approva-Session": delivery.sessionId,
    }
    async with httpx.AsyncClient(headers=headers, timeout=15.0,
                                 follow_redirects=False, verify=settings.java_ca_file,
                                 trust_env=False) as http:
        response = await http.post(
            settings.java_base_url + "/internal/assistant/finish",
            json={"eventId": delivery.eventId, "sessionId": delivery.sessionId},
        )
    response.raise_for_status()


@app.post("/internal/assistant/events")
async def receive_event(
    delivery: Delivery,
    request: Request,
) -> dict[str, Any]:
    service_keys = request.headers.getlist("x-approva-service-key")
    if (len(service_keys) != 1 or not secrets.compare_digest(
            service_keys[0], settings.delivery_service_key
    ) or request.headers.getlist("origin") or request.headers.getlist("authorization")
            or request.headers.getlist("x-approva-event-ref")
            or request.headers.getlist("x-approva-session")):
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
    try:
        context = await java_context(delivery)
        allowed = "list_startable_processes" in context.get("allowedMcp", [])
        return await client.list_startable(delivery.eventId, delivery.sessionId, {}, allowed)
    except PermissionError:
        return {"error": {"code": "PERMISSION_DENIED",
                           "message": "当前无权查询可发起流程"}}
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
