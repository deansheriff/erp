"""Chatwoot's webhook (ADR 0038): `POST /webhooks/chatwoot`, public and protected by its
signature. It keeps the message, answers 200 at once, and queues the reply for a worker.
The raw body is read before any JSON parsing, because the signature covers its bytes."""

import json
import logging
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.authz.declarations import public
from app.core.db import session_scope
from app.modules.chatbot import pipeline

router = APIRouter(include_in_schema=False)
log = logging.getLogger(__name__)
MAX_BODY_BYTES = 1_000_000


async def raw_body(request: Request) -> bytes:
    if int(request.headers.get("content-length") or 0) > MAX_BODY_BYTES:
        return b""
    return await request.body()


RawBody = Annotated[bytes, Depends(raw_body)]


def _queue(action: str, payload: dict[str, Any], conversation_id: int | None) -> None:
    from app.modules.chatbot import tasks  # noqa: PLC0415  (Celery only when it's needed)

    if action == "process":
        tasks.process_message.apply_async((payload,), retry=False)
    elif action == "summarize" and conversation_id:
        tasks.summarise.apply_async((conversation_id,), retry=False)


# Tests run the work inline instead of through the broker.
dispatch: Callable[[str, dict[str, Any], int | None], None] = _queue


@router.post("/webhooks/chatwoot")
@public
def chatwoot_webhook(request: Request, body: RawBody) -> JSONResponse:
    if not body or len(body) > MAX_BODY_BYTES:
        return JSONResponse({"ok": False}, status_code=413 if body else 400)
    with session_scope() as db:
        result = pipeline.verify(
            db,
            request.headers.get("x-chatwoot-timestamp"),
            body,
            request.headers.get("x-chatwoot-signature"),
        )
        if result != "ok":
            log.warning("chatbot.webhook_rejected", extra={"reason": result})
            pipeline.reject(db, result)
            return JSONResponse({"ok": False}, status_code=401)
    try:
        payload = json.loads(body)
        if not isinstance(payload, dict):
            raise ValueError
    except ValueError:
        with session_scope() as db:
            pipeline.reject(db, "bad_json")
        return JSONResponse({"ok": False}, status_code=400)
    with session_scope() as db:
        action, conversation_id = pipeline.ingest(db, payload)
    try:
        dispatch(action, payload, conversation_id)
    except Exception:  # a missing broker mustn't fail Chatwoot's delivery
        log.exception("chatbot.queue_failed", extra={"conversation_id": conversation_id})
    return JSONResponse({"ok": True})
